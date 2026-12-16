"""Полная карточка тендера для интерфейса (раздел 5.6 ТЗ) и заполнение пробелов в данных.

Карточка забирается с сайта источника при первом открытии тендера и сохраняется: страница
ЕИС отвечает секунды, а открывают тендер многократно. Обновляется по явному запросу
пользователя — извещение живёт своей жизнью (редакции, протоколы, договоры), и кнопка
«обновить» нужна, но дёргать сайт при каждом открытии карточки незачем.

Попутно карточка закрывает пробелы в самом тендере. Главный из них — регион: он есть на
странице ЕИС всегда (в адресе заказчика и в его ИНН), но до сих пор заполнялся только
ИИ-анализом документации, которого на большинстве закупок никто не запускал. Заодно из
карточки берутся заказчик, способ закупки и ОКПД2, если их не было в строке реестра.

С 15.12.2026 (раздел 196) карточка ЕИС собирается из открытых данных ЕИС (XML извещений,
протоколов и договоров через Госплан, `eis_open_data`): страницы zakupki.gov.ru закрыты
«Проверкой браузера». Подписи полей и таблицы — как на странице, поэтому читатели карточки
(сроки, этап, заказчик, отслеживание, Bitrix24) работают с ней без правок; источник записан в
`payload["source"]`.

Автозаполнение пишется в историю тендера с указанием источника значения: подставленное
системой значение должно быть отличимо от введённого человеком и проверяемо.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from datetime import datetime, timezone

import httpx
from loguru import logger
from sqlalchemy.orm import Session

from app.adapters.eis_card import BASE_URL as EIS_BASE_URL
from app.adapters.eis_card import fetch_card
from app.adapters.eis_documents import eis_number_of, normalize_eis_number
from app.adapters.http_utils import DEFAULT_USER_AGENT, resolve_verify
from app.models.log import LogLevel
from app.models.tender import Tender
from app.models.tender_card import TenderCard
from app.models.tender_history import HistoryKind, TenderHistoryEntry
from app.models.user import User
from app.services import eis_card_dates, region_resolver
from app.services.audit import log_action
from app.services.customer_identity_service import customer_inn_from_card

# Названия полей карточки, из которых берутся значения для самого тендера. Список нарочно
# небольшой: карточка показывается пользователю целиком, а в поля тендера попадает только то,
# по чему потом фильтруют и считают.
_CUSTOMER_NAME_LABELS = ("наименование организации", "наименование заказчика")
_ADDRESS_LABELS = ("почтовый адрес", "место нахождения", "адрес")
_INN_LABELS = ("инн",)
_OKPD2_LABELS = ("окпд2", "код по окпд2", "классификация по окпд2")
_METHOD_LABELS = ("способ осуществления закупки", "способ определения поставщика", "способ закупки")

# Код ОКПД2 в значении столбца: «71.12.40.120 Услуги в области метрологии».
_OKPD2_VALUE_RE = re.compile(r"\b\d{2}(?:\.\d{1,2}){1,3}(?:\.\d{3})?\b")


def _okpd2_from_lots(payload: dict) -> str | None:
    """Код ОКПД2 из таблицы лотов карточки ЕИС.

    Это авторитетный источник: площадка публикует классификацию закупки отдельным столбцом
    («Классификация по ОКПД2»), а не прячет её в тексте документации. Раньше сюда не
    заглядывали, и код приходилось выуживать регулярным выражением из документов — где он
    путался с датами (у тендера на метрологические услуги «Дата подведения итогов:
    23.12.2026» превращалась в ОКПД2 23.12, то есть «стекло обработанное»).

    Берётся первый лот: у закупки с несколькими лотами коды могут отличаться, и выбор одного
    для карточки всё равно условен — детали лотов видны в карточке закупки целиком.
    """

    lots = (payload.get("tables") or {}).get("lots") or {}
    headers = [str(header).lower() for header in lots.get("headers") or []]
    index = next((i for i, header in enumerate(headers) if "окпд2" in header), None)
    if index is None:
        return None
    for row in lots.get("rows") or []:
        if len(row) <= index:
            continue
        match = _OKPD2_VALUE_RE.search(str(row[index]))
        if match:
            return match.group(0)
    return None


def _client() -> httpx.Client:
    return httpx.Client(
        base_url=EIS_BASE_URL,
        headers={"User-Agent": DEFAULT_USER_AGENT},
        timeout=40.0,
        verify=resolve_verify(EIS_BASE_URL),
        follow_redirects=True,
    )


def _card_url(tender: Tender, number: str | None = None) -> str | None:
    """Адрес карточки закупки в ЕИС.

    Для тендеров самой ЕИС это их `source_url`. Для закупок с коммерческих площадок —
    собранный по реестровому номеру адрес: страница ЕИС есть у любой закупки 44-ФЗ и 223-ФЗ
    независимо от площадки проведения, и данных на ней больше, чем в карточке площадки.
    """

    if tender.source_url and "zakupki.gov.ru" in tender.source_url:
        return tender.source_url

    # Реестровый номер — запасной путь (01.12.2026): у закупки с площадки номер свой
    # (Lot-online RAD…), а номер ЕИС мог прийти от двойника или из карточки площадки.
    number = number or normalize_eis_number(tender.external_id) or normalize_eis_number(tender.registry_number)
    if number is None:
        return None

    # 44-ФЗ — 19 цифр, 223-ФЗ — 11: у них разные разделы сайта.
    if len(number) == 19:
        return f"{EIS_BASE_URL}/epz/order/notice/ea20/view/common-info.html?regNumber={number}"
    return (
        f"{EIS_BASE_URL}/223/purchase/public/purchase/info/common-info.html?regNumber={number}"
    )


def has_card_source(tender: Tender) -> bool:
    """Можно ли вообще получить карточку: есть адрес ЕИС или карточка Сбербанк-АСТ.

    Закупкам без того и другого (Lot-online с внутренним номером RAD…) ждать карточки
    бессмысленно — ИНН заказчика ищется без неё (раздел 146)."""

    from app.adapters.sberbank_ast import is_platform_card

    return _card_url(tender) is not None or is_platform_card(tender.source_url)


def _find_field(payload: dict, section_markers: tuple[str, ...], field_markers: tuple[str, ...]) -> str | None:
    """Значение поля по нечёткому совпадению названий раздела и поля.

    Метки перебираются в заданном порядке, а не в порядке полей на странице: у заказчика есть
    и «Место нахождения», и «Почтовый адрес», и первый по странице — не всегда лучший. В
    почтовом адресе регион пишется словами («Саратовская обл»), в месте нахождения его может
    не быть вовсе — только город.
    """

    for marker in field_markers:
        for section in payload.get("sections", []):
            title = (section.get("title") or "").lower()
            if section_markers and not any(m in title for m in section_markers):
                continue
            for name, value in section.get("fields", []):
                if marker in name.lower():
                    return value
    return None


def _all_text(payload: dict) -> str:
    parts: list[str] = []
    for section in payload.get("sections", []):
        for name, value in section.get("fields", []):
            parts.append(f"{name}: {value}")
    for table in payload.get("tables", {}).values():
        for row in table.get("rows", []):
            parts.append(" ".join(row))
    return "\n".join(parts)


def fill_gaps_from_card(
    db: Session,
    tender: Tender,
    payload: dict,
    *,
    actor: User | None = None,
    fresh_card: bool = False,
) -> list[str]:
    """Заполняет пустые поля тендера данными карточки. Возвращает описания того, что заполнено.

    Заполняются только пустые поля: значение, введённое или исправленное человеком, всегда
    имеет приоритет над автоматикой (тот же принцип, что в справочнике продукции и в анализе
    требований).
    """

    filled: list[str] = []

    if not tender.customer_name:
        customer = _find_field(payload, ("заказчик",), _CUSTOMER_NAME_LABELS)
        if customer:
            tender.customer_name = customer[:500]
            filled.append(f"заказчик — {customer[:80]}")

    if not tender.procurement_method:
        method = _find_field(payload, (), _METHOD_LABELS)
        if method:
            tender.procurement_method = method[:255]
            filled.append(f"способ закупки — {method[:60]}")

    # ОКПД2 из карточки перезаписывает значение, найденное в тексте документации, а не
    # уступает ему: площадка публикует классификацию закупки явным полем, а разбор текста —
    # догадка по регулярному выражению. Пока приоритет был обратным («заполняем, только если
    # пусто»), достоверный код проигрывал случайному совпадению из документа.
    okpd2 = _okpd2_from_lots(payload)
    if okpd2 is None:
        field_value = _find_field(payload, (), _OKPD2_LABELS)
        match = _OKPD2_VALUE_RE.search(field_value) if field_value else None
        okpd2 = match.group(0) if match else None
    if okpd2 and okpd2 != tender.okpd2_code:
        was = tender.okpd2_code
        tender.okpd2_code = okpd2
        filled.append(f"ОКПД2 — {okpd2}" + (f" (было {was})" if was else ""))

    # Сроки подачи — тоже поверх имеющихся: выдача ЕИС даёт окончание только датой, Госплан —
    # местным временем заказчика без пояса, а в карточке время точное и с поясом (20.10.2026,
    # 32616389457: 12:00 МСК в списке при «09:00 (МСК+4)» в извещении).
    filled += eis_card_dates.refine_deadlines(db, tender, payload, fresh=fresh_card)

    inn = customer_inn_from_card(payload)
    if inn and not tender.customer_inn:
        tender.customer_inn = inn
        filled.append(f"ИНН заказчика — {inn}")

    if not tender.region_organizer_code:
        address = _find_field(payload, ("заказчик",), _ADDRESS_LABELS)
        region_inn = inn or _find_field(payload, ("заказчик",), _INN_LABELS)
        region, explanation = region_resolver.resolve_region(
            db, address=address, inn=region_inn, extra_text=_all_text(payload)[:4000]
        )
        if region is not None:
            tender.region_organizer_code = region.code
            tender.federal_district_code = region.federal_district_code
            filled.append(f"регион заказчика — {region.name} ({explanation})")

    for description in filled:
        db.add(
            TenderHistoryEntry(
                tender_id=tender.id,
                kind=HistoryKind.FIELD_CHANGE.value,
                field_name="card_autofill",
                new_value=description,
                comment="Заполнено из карточки закупки на сайте источника",
                user_id=actor.id if actor else None,
            )
        )

    return filled


def _platform_card(tender: Tender):
    """Карточка процедуры на Сбербанк-АСТ и её номер в ЕИС (замечание 22.10.2026).

    Журнал событий площадки — запросы разъяснений и ответы на них — есть только там: у
    коммерческих процедур (SBR003-…) карточки ЕИС нет вовсе, и вкладка «Журнал событий»
    была пустой. Номер ЕИС из карточки площадки позволяет взять и карточку ЕИС."""

    from app.adapters.sberbank_ast import card_from_xml, eis_number, fetch_purchase_xml, is_platform_card

    if not is_platform_card(tender.source_url):
        return None, None
    try:
        root = fetch_purchase_xml(tender.source_url)
    except Exception as exc:  # noqa: BLE001 - площадка не ответила: остаётся ЕИС
        logger.warning(f"Карточка {tender.external_id} на Сбербанк-АСТ не получена: {exc}")
        return None, None
    if root is None:
        return None, None
    return card_from_xml(root, tender.source_url), eis_number(root)


def _merge_platform_card(card, platform):
    """Карточка ЕИС полнее (лоты, договоры), но журнал событий берётся с площадки: в нём
    запросы разъяснений, которых в журнале ЕИС нет. Прочие вкладки площадки — только если у
    ЕИС их нет."""

    if platform is None:
        return card
    if card is None:
        return platform
    for key, table in platform.tables.items():
        if key == "events" or key not in card.tables:
            card.tables[key] = table
            card.tab_urls[key] = platform.tab_urls.get(key, "")
    return card


def get_card(db: Session, tender: Tender) -> TenderCard | None:
    return db.get(TenderCard, tender.id)


_SOURCE_LABELS = {
    "eis": "сайт ЕИС",
    "gosplan": "открытые данные ЕИС (Госплан)",
    "sberbank_ast": "карточка Сбербанк-АСТ",
}


def card_source_of(payload: dict | None) -> str | None:
    """Источник карточки: `payload["source"]`; у карточек до 15.12.2026 его нет — это сайт ЕИС."""

    payload = payload or {}
    if payload.get("source"):
        return str(payload["source"])
    return "eis" if payload.get("sections") or payload.get("tables") else None


class CardUnavailableError(RuntimeError):
    """Карточку не получил ни один источник (`sync_card(strict=True)`, для отслеживания)."""


def open_data_card(number: str):
    """Карточка из открытых данных ЕИС через Госплан (раздел 196); `None` — Госплан закупку
    ещё не знает. Отдельной функцией — чтобы тесты подменяли сеть одним местом."""

    from app.adapters.gosplan import GosplanAdapter

    return GosplanAdapter.with_stored_key().eis_card(number)


# Что кладут в карточку другие сервисы (разделы ИИ — `tender_insights`). Они относятся к снимку
# карточки и вместе с ним устаревают — но только если снимок действительно изменился: при
# отслеживании карточка перечитывается каждые полчаса и раньше стирала их каждый раз.
_GENERATED_KEYS = ("extra_sections", "insights")


def _keep_generated(existing: TenderCard | None, payload: dict) -> None:
    previous = (existing.payload or {}) if existing is not None else {}
    if not any(key in previous for key in _GENERATED_KEYS):
        return
    # Сравнение после круга через JSON: в базе кортежи полей уже списки.
    def plain(value):
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))

    if all(plain(previous.get(key)) == plain(payload.get(key)) for key in ("sections", "tables")):
        for key in _GENERATED_KEYS:
            if key in previous:
                payload[key] = previous[key]


def sync_card(
    db: Session,
    tender: Tender,
    *,
    actor: User | None = None,
    force: bool = False,
    strict: bool = False,
) -> TenderCard | None:
    """Забирает карточку и сохраняет её.

    Повторный вызов без `force` возвращает сохранённую: источник отвечает секунды, а карточку
    тендера открывают многократно. Не получилось — остаётся прежняя карточка; с `strict`
    (отслеживание) — ещё и `CardUnavailableError`, чтобы сбой был виден в ошибке наблюдения,
    а не выглядел обновлением.
    """

    existing = get_card(db, tender)
    if existing is not None and not force:
        return existing

    platform_card, platform_number = _platform_card(tender)
    if platform_number and not tender.registry_number:
        # 09.11.2026: номер ЕИС процедуры Сбербанк-АСТ (SBR003-…) виден только в карточке —
        # без него в канале «Все» запись лежала рядом со своей же строкой из ЕИС/ГПБ.
        from app.services import tender_twins

        tender.registry_number = platform_number
        db.add(tender)
        db.flush()
        primary = tender_twins.link(db, tender)
        if primary.id != tender.id:
            tender_twins.share_fields(db, primary)
    url = _card_url(tender, platform_number)
    number = platform_number or eis_number_of(tender.external_id, tender.registry_number, tender.source_url)
    if url is None and platform_card is None and number is None:
        return existing

    # С 15.12.2026 (раздел 196) первый источник — открытые данные ЕИС через Госплан: страницы
    # zakupki.gov.ru закрыты «Проверкой браузера» (раздел 195). Сайт — запасной: закупку, которую
    # Госплан ещё не выкачал, он покажет, если проверку снимут. Не наоборот: карточка, которая
    # то и дело меняет источник, заставляла бы отслеживание раз за разом снимать слепок заново.
    card = None
    problems: list[str] = []
    if number is not None:
        try:
            card = open_data_card(number)
        except Exception as exc:  # noqa: BLE001 - недоступность источника не должна ронять карточку
            problems.append(f"Госплан (открытые данные ЕИС): {exc}")
    if card is None and url is not None:
        try:
            with _client() as client:
                card = fetch_card(client, url)
        except Exception as exc:  # noqa: BLE001 - недоступность источника не должна ронять карточку
            problems.append(f"сайт ЕИС: {exc}")
    if card is None:
        if problems:
            reason = "; ".join(problems)
            logger.warning(f"Карточка закупки {tender.external_id} не получена: {reason}")
            log_action(
                db,
                component="tender_card",
                action=f"sync_card:{tender.external_id}",
                result="error",
                level=LogLevel.WARNING,
                details=reason,
                user_id=actor.id if actor else None,
            )
            db.commit()
        # Сбой источников ЕИС не подменяет уже полученную карточку ЕИС карточкой площадки: та
        # беднее, а смена источника туда и обратно заставляла бы отслеживание снимать слепок заново
        # при каждом сбое (раздел 196). Карточка площадки — только если карточки ЕИС ещё нет.
        keep_existing = bool(problems) and existing is not None and card_source_of(existing.payload) in ("eis", "gosplan")
        if platform_card is None or keep_existing:
            if strict:
                raise CardUnavailableError(
                    "; ".join(problems) or f"закупки {number or tender.external_id} нет ни в открытых данных ЕИС, ни на сайте"
                )
            return existing
    card = _merge_platform_card(card, platform_card)

    payload = {
        "sections": [asdict(section) for section in card.sections],
        "tables": {key: asdict(table) for key, table in card.tables.items()},
        "tab_urls": card.tab_urls,
        "source": card.source,
    }
    if card.files:
        # Файлы протоколов (раздел 199) — для отслеживания, в интерфейсе не показываются.
        payload["files"] = card.files
    _keep_generated(existing, payload)

    record = existing or TenderCard(tender_id=tender.id)
    record.payload = payload
    record.fetched_at = datetime.now(timezone.utc)
    db.add(record)

    filled = fill_gaps_from_card(db, tender, payload, actor=actor, fresh_card=True)

    log_action(
        db,
        component="tender_card",
        action=f"sync_card:{tender.external_id}",
        result="success",
        level=LogLevel.INFO,
        details=(
            f"Источник: {_SOURCE_LABELS.get(card.source, card.source)}; "
            f"разделов: {len(card.sections)}, вкладок: {len(card.tables)}"
            + (f"; заполнено полей: {'; '.join(filled)}" if filled else "")
        ),
        user_id=actor.id if actor else None,
    )
    db.commit()
    db.refresh(record)
    return record
