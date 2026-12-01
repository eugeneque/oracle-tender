"""ИНН заказчика с rusprofile.ru, когда площадка и карточка ЕИС его не дают (01.12.2026, раздел 143).

Зачем. В карточке закупки 44-ФЗ на ЕИС поля «ИНН» нет — только наименование, адрес и контакты.
Поэтому у всех закупок 44-ФЗ (в снимке базы — 0 из 671 с карточкой) ИНН оставался пустым даже
после разбора, а для Bitrix24 он — ключ компании. У коммерческих площадок без карточки — то же.

Почему не «первый найденный». Одноимённых заказчиков много: МБОУ «СОШ № 1» есть в каждом
районе, у учреждений бывают филиалы с тем же наименованием (поэтому в разделе 138 автоподбора
по названию сознательно не было). ИНН ставится, только если:

1. наименование совпало с найденной организацией — полностью или по схеме «форма + название
   в кавычках» («МУНИЦИПАЛЬНОЕ БЮДЖЕТНОЕ ОБЩЕОБРАЗОВАТЕЛЬНОЕ УЧРЕЖДЕНИЕ "СОШ № 1"» = «МБОУ
   "СОШ № 1"»: аббревиатура формы — первые буквы её слов);
2. место подтверждено: почтовый индекс из карточки (если закупку размещает сам заказчик —
   у уполномоченного органа адрес чужой) или регион заказчика;
3. после этого остался ровно один действующий кандидат.

Филиал (01.12.2026, раздел 146). Своего ИНН у филиала нет — он у головной организации
(«Филиал ПАО "Россети Центр" - "Костромаэнерго"» → ПАО «Россети Центр», 6901067107). Поиск
идёт по наименованию головной организации, а место не проверяется: она зарегистрирована не там,
где её филиал проводит закупку. Взамен — головная организация должна быть единственной
действующей с таким наименованием в выдаче (регион закупки — только чтобы выбрать из нескольких).

Иначе — «не найдено» или «неоднозначно», поле остаётся пустым и доступно для ручного ввода.
Итог хранится по заказчику (`customer_inn_lookups`), повторная попытка — через 30 дней для
ненайденного и через сутки после сбоя сайта. Найденный ИНН записывается в историю закупки с
источником; ручное значение никогда не перезаписывается.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.adapters import rusprofile
from app.models.customer_inn_lookup import CustomerInnLookup
from app.models.region import Region
from app.models.tender import Tender, TenderStatus
from app.models.tender_card import TenderCard
from app.models.tender_history import HistoryKind, TenderHistoryEntry

FOUND, NOT_FOUND, AMBIGUOUS, ERROR = "found", "not_found", "ambiguous", "error"

# Когда повторять поиск, если в прошлый раз не вышло: заказчик мог появиться в поиске (новое
# учреждение) или сайт мог быть недоступен.
RETRY_AFTER = {NOT_FOUND: timedelta(days=30), AMBIGUOUS: timedelta(days=30), ERROR: timedelta(days=1)}

# Пауза между запросами к rusprofile в фоновом проходе: чужой сайт, при частых запросах
# отвечает проверкой на робота.
LOOKUP_DELAY_SECONDS = 2.0

_MARKERS_RE = re.compile(r"!~~|~~!")
_QUOTES_RE = re.compile(r"[«»“”„\"']")
_NON_WORD_RE = re.compile(r"[^0-9A-ZА-Я]+")
_INDEX_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
# Служебные слова формы, которых нет в аббревиатуре: «Общество с ограниченной ответственностью» → ООО.
_SKIP_IN_ABBR = {"С", "И", "ПО", "НА", "В"}


def _upper(text: str | None) -> str:
    return _MARKERS_RE.sub("", text or "").upper().replace("Ё", "Е")


def _plain(text: str) -> str:
    return _NON_WORD_RE.sub(" ", text).strip()


def _abbr(prefix: str) -> str:
    """Форма организации в виде аббревиатуры: длинные слова — первой буквой, короткие
    прописные сокращения («МП», «ЗР») — целиком."""

    letters = []
    for word in _plain(prefix).split():
        if word in _SKIP_IN_ABBR:
            continue
        letters.append(word if len(word) <= 5 else word[0])
    return "".join(letters)


def name_keys(name: str | None) -> set[str]:
    """Ключи сравнения наименования: полный текст без знаков и «форма + название в кавычках»."""

    text = _upper(name)
    if not text.strip():
        return set()
    keys = {"full:" + _plain(_QUOTES_RE.sub(" ", text))}
    parts = _QUOTES_RE.split(text)
    if len(parts) >= 3:
        core = _plain(" ".join(parts[1:-1]))
        if core:
            keys.add(f"core:{_abbr(parts[0])}|{core}")
    return keys


_QUOTED_RE = re.compile(r"[«\"“„]([^«»\"“”„]+)[»\"”“]")
_BRANCH_RE = re.compile(r"\b(?:ФИЛИАЛ|ОБОСОБЛЕННО\w*\s+ПОДРАЗДЕЛЕНИ)")
# Слова «филиал» и «обособленное подразделение» с прилагательным перед ними («Костромской
# филиал») — не часть формы головной организации. Только прилагательное прямо перед словом:
# общий шаблон окончаний съел бы и «ПУБЛИЧНОГО АКЦИОНЕРНОГО» из длинной формы.
_BRANCH_NOISE_RE = re.compile(
    r"(?:\b[А-Я]+(?:СКИЙ|СКОЙ|ЦКИЙ|ЦКОЙ)\s+)?\b(?:ФИЛИАЛ\w*|ОБОСОБЛЕНН\w*\s+ПОДРАЗДЕЛЕНИ\w*)\b(?:\s*№\s*\d+)?"
)


def _branch_parent(name: str | None) -> tuple[str, str] | None:
    """Головная организация филиала: (ключ для поиска прописными, название для показа).

    Головная — первое «форма + название в кавычках», у которого перед кавычками есть форма
    (ПАО, АО, «публичного акционерного общества»). Название без формы — имя самого филиала:
    «Филиал ПАО "Россети Центр" - "Костромаэнерго"», «Филиал "Костромаэнерго" ПАО "Россети
    Центр"» и «ПАО "Россети Центр" - филиал "Костромаэнерго"» дают одно: ПАО "Россети Центр".
    Разбор — по тексту прописными той же длины, название для показа вырезается из исходного."""

    original = _MARKERS_RE.sub("", name or "")
    text = original.upper().replace("Ё", "Е")
    if not _BRANCH_RE.search(text):
        return None
    start = 0
    for match in _QUOTED_RE.finditer(text):
        form = _plain(_BRANCH_NOISE_RE.sub(" ", text[start : match.start()]))
        start = match.end()
        core = _plain(match.group(1))
        if form and core:
            shown = " ".join(original[match.start(1) : match.end(1)].split())
            return f'{form} "{core}"', f"{form} «{shown}»"
    return None


def parent_of_branch(name: str | None) -> str | None:
    """Наименование головной организации для поиска, если заказчик — её филиал, иначе `None`."""

    found = _branch_parent(name)
    return found[0] if found else None


def parent_display(name: str | None) -> str | None:
    """Головная организация филиала для показа в карточке («ПАО «Россети Центр»»)."""

    found = _branch_parent(name)
    return found[1] if found else None


def _card_fields(payload: dict | None) -> list[tuple[str, str, str]]:
    out = []
    for section in (payload or {}).get("sections", []) or []:
        title = str(section.get("title") or "").lower()
        for field in section.get("fields", []) or []:
            if isinstance(field, (list, tuple)) and len(field) >= 2:
                out.append((title, str(field[0]).strip().lower(), str(field[1] or "").strip()))
    return out


def customer_postal_index(payload: dict | None) -> str | None:
    """Индекс адреса заказчика из карточки — только если закупку размещает сам заказчик.

    У 44-ФЗ «Контактная информация» — это сведения о том, кто размещает: при уполномоченном
    органе там его адрес, а не заказчика."""

    fields = _card_fields(payload)
    placer = next((value for _, label, value in fields if label == "размещение осуществляет"), "")
    if placer and not placer.lower().startswith("заказчик"):
        return None
    for wanted in ("почтовый адрес", "место нахождения"):
        for title, label, value in fields:
            if label == wanted and ("контакт" in title or "заказчик" in title):
                match = _INDEX_RE.search(value)
                if match:
                    return match.group(1)
    return None


def _region_words(name: str | None) -> set[str]:
    """Значимые слова названия региона: «Ямало-Ненецкий автономный округ» → {ЯМАЛО, НЕНЕЦКИЙ}."""

    stop = {"ОБЛАСТЬ", "ОБЛ", "КРАЙ", "РЕСПУБЛИКА", "РЕСП", "АВТОНОМНЫЙ", "ОКРУГ", "АО", "Г", "ГОРОД", "ЮГРА"}
    return {w for w in _plain(_upper(name)).split() if len(w) >= 4 and w not in stop}


@dataclass
class LookupResult:
    status: str
    inn: str | None = None
    card_id: str | None = None
    candidates: int = 0
    note: str | None = None


def match_hits(
    customer_name: str,
    hits: list[rusprofile.SearchHit],
    *,
    postal_index: str | None,
    region_name: str | None,
    parent: bool = False,
) -> LookupResult:
    """Выбор организации из выдачи поиска. Чистая функция: без сети и базы.

    `parent` — ищется головная организация филиала: место не обязательно (она зарегистрирована
    в другом регионе), но одноимённая действующая должна быть одна."""

    wanted = name_keys(customer_name)
    named = [
        hit
        for hit in hits
        if not hit.inactive and hit.inn and wanted & (name_keys(hit.name) | name_keys(hit.full_name))
    ]
    if not named:
        return LookupResult(NOT_FOUND, note="Организация с таким наименованием не найдена.")
    by_inn = {hit.inn: hit for hit in named}
    if parent:
        if len(by_inn) == 1:
            hit = next(iter(by_inn.values()))
            return LookupResult(FOUND, inn=hit.inn, card_id=hit.card_id, candidates=1, note="головная организация филиала")
        region_words = _region_words(region_name)
        located = [
            hit for hit in by_inn.values() if region_words & _region_words(f"{hit.region or ''} {hit.address or ''}")
        ]
        if len(located) == 1:
            hit = located[0]
            return LookupResult(
                FOUND, inn=hit.inn, card_id=hit.card_id, candidates=len(by_inn),
                note=f"головная организация филиала, регион «{region_name}»",
            )
        return LookupResult(
            AMBIGUOUS, candidates=len(by_inn), note=f"{len(by_inn)} одноимённых головных организаций у филиала."
        )
    if postal_index:
        located = [hit for hit in by_inn.values() if postal_index in (hit.address or "")]
        evidence = f"индекс {postal_index}"
    elif region_words := _region_words(region_name):
        located = [
            hit for hit in by_inn.values() if region_words & _region_words(f"{hit.region or ''} {hit.address or ''}")
        ]
        evidence = f"регион «{region_name}»"
    else:
        return LookupResult(
            AMBIGUOUS, candidates=len(by_inn), note="Нет адреса и региона заказчика — совпадение не подтвердить."
        )
    if len(located) == 1:
        hit = located[0]
        return LookupResult(FOUND, inn=hit.inn, card_id=hit.card_id, candidates=len(by_inn), note=evidence)
    if not located:
        return LookupResult(NOT_FOUND, candidates=len(by_inn), note=f"Одноимённые организации есть, но не {evidence}.")
    return LookupResult(AMBIGUOUS, candidates=len(located), note=f"{len(located)} одноимённых организаций, {evidence}.")


def search_customer(
    customer_name: str,
    *,
    postal_index: str | None,
    region_name: str | None,
    search=rusprofile.search,
    parent: bool = False,
) -> LookupResult:
    """Поиск по полному наименованию, при неудаче — по названию в кавычках (поиск сайта
    полнотекстовый, длинная форма «Федеральное государственное…» может ему мешать)."""

    queries = [customer_name.strip()]
    parts = _QUOTES_RE.split(customer_name)
    if len(parts) >= 3 and (core := " ".join(p.strip() for p in parts[1:-1]).strip()) and core not in queries:
        queries.append(core)
    result = LookupResult(NOT_FOUND, note="Организация с таким наименованием не найдена.")
    for query in queries:
        result = match_hits(
            customer_name, search(query), postal_index=postal_index, region_name=region_name, parent=parent
        )
        if result.status in (FOUND, AMBIGUOUS):
            return result
    return result


def _lookup_key(customer_name: str, postal_index: str | None, region_code: str | None) -> str:
    full = next((k for k in name_keys(customer_name) if k.startswith("full:")), customer_name)
    return f"{full[5:600]}|{postal_index or ('r' + region_code if region_code else '')}"


def _due(entry: CustomerInnLookup | None, now: datetime) -> bool:
    if entry is None:
        return True
    retry = RETRY_AFTER.get(entry.status)
    return retry is not None and entry.checked_at <= now - retry


def lookup_for_tender(db: Session, tender: Tender, *, search=rusprofile.search) -> str | None:
    """Ищет и проставляет ИНН заказчика. Возвращает ИНН, если он теперь известен.

    Сбой сайта не исключение для вызывающего: фон и разбор не должны падать из-за rusprofile."""

    if tender.customer_inn or not (tender.customer_name or "").strip():
        return tender.customer_inn
    card = db.get(TenderCard, tender.id)
    region = db.get(Region, tender.region_organizer_code) if tender.region_organizer_code else None
    parent = parent_of_branch(tender.customer_name)
    if parent:
        # Индекс в карточке — адрес филиала, головной организации он не подтверждает; ключ —
        # по головной: все её филиалы получают ИНН одним запросом.
        name, postal_index, key = parent, None, _lookup_key(parent, None, None) + "|parent"
    else:
        name = tender.customer_name
        postal_index = customer_postal_index(card.payload if card else None)
        key = _lookup_key(name, postal_index, tender.region_organizer_code)
    entry = db.scalar(select(CustomerInnLookup).where(CustomerInnLookup.lookup_key == key))
    now = datetime.now(timezone.utc)
    if _due(entry, now):
        try:
            result = search_customer(
                name,
                postal_index=postal_index,
                region_name=region.name if region else None,
                search=search,
                parent=bool(parent),
            )
        except Exception as exc:  # noqa: BLE001 - недоступность сайта: повторим через сутки
            logger.warning(f"ИНН заказчика «{tender.customer_name[:80]}» на rusprofile не найден: {exc}")
            result = LookupResult(ERROR, note=str(exc)[:500])
        if entry is None:
            entry = CustomerInnLookup(lookup_key=key, customer_name=name[:2000], status=result.status)
            db.add(entry)
        entry.status, entry.inn, entry.card_id = result.status, result.inn, result.card_id
        entry.candidates, entry.note, entry.checked_at = result.candidates, result.note, now
        db.flush()
    if entry.status != FOUND or not entry.inn:
        return None
    tender.customer_inn = entry.inn
    db.add(
        TenderHistoryEntry(
            tender_id=tender.id,
            kind=HistoryKind.FIELD_CHANGE.value,
            field_name="customer_inn",
            new_value=entry.inn,
            comment=(
                (f"ИНН головной организации {parent} (заказчик — её филиал) найден на rusprofile.ru" if parent
                 else f"ИНН заказчика найден на rusprofile.ru по наименованию ({entry.note or 'место подтверждено'})")
                + (f": {rusprofile.BASE_URL}/id/{entry.card_id}" if entry.card_id else "")
            ),
        )
    )
    # Записям-двойникам — только пустое: `share_fields` перезаписал бы и ручную правку двойника.
    from app.services import tender_twins

    primary = tender_twins.subject(db, tender)
    for record in (primary, *tender_twins.twins(db, primary)):
        if not record.customer_inn:
            record.customer_inn = entry.inn
    db.flush()
    return entry.inn


def _candidates(db: Session, limit: int) -> list[Tender]:
    """Открытые релевантные закупки без ИНН, но с наименованием заказчика — свежие первыми.

    Те, у кого карточки ещё нет, ждут `tender_gaps_service.fetch_missing_cards`: в карточке
    223-ФЗ ИНН есть, и сайт для них не нужен; без адреса из карточки совпадение подтверждается
    только регионом. Исключение (01.12.2026, раздел 146) — закупки, у которых карточки нет и не
    будет: номер площадки не реестровый (Lot-online RAD…), ЕИС-номер неизвестен. Раньше они
    сюда не попадали вовсе, и ИНН у них оставался пустым. Повторно найденные по ключу заказчика
    сайт не нагружают."""

    from app.services.tender_card_service import has_card_source

    rows = db.execute(
        select(Tender, TenderCard.tender_id)
        .outerjoin(TenderCard, TenderCard.tender_id == Tender.id)
        .where(
                Tender.customer_inn.is_(None),
                Tender.customer_name.is_not(None),
                or_(Tender.passed_relevance_filter.is_(None), Tender.passed_relevance_filter.is_(True)),
                or_(Tender.application_end.is_(None), Tender.application_end >= func.now()),
                or_(
                    Tender.status.is_(None),
                    Tender.status.notin_([TenderStatus.COMPLETED.value, TenderStatus.CANCELLED.value]),
                ),
            )
        .order_by(Tender.created_at.desc())
        .limit(limit * 3)
    ).all()
    return [tender for tender, card_id in rows if card_id is not None or not has_card_source(tender)][:limit]


def fill_missing(db: Session, *, limit: int = 40, delay: float = LOOKUP_DELAY_SECONDS) -> dict[str, int]:
    """Фоновый проход после дозаполнения карточек (`tender_gaps_service.run`)."""

    seen = found = requests = 0
    for tender in _candidates(db, limit * 3):
        if requests >= limit:
            break
        seen += 1
        def counted_search(query: str) -> list[rusprofile.SearchHit]:
            nonlocal requests
            if requests and delay:
                time.sleep(delay)
            requests += 1
            return rusprofile.search(query)

        try:
            if lookup_for_tender(db, tender, search=counted_search):
                found += 1
            db.commit()
        except Exception as exc:  # noqa: BLE001 - одна закупка не останавливает проход
            db.rollback()
            logger.warning(f"Поиск ИНН заказчика {tender.external_id} не выполнен: {exc}")
    return {"seen": seen, "found": found, "requests": requests}


def inn_origin(db: Session, tender: Tender) -> dict:
    """Откуда ИНН заказчика — для подсказки у ИНН в карточке (01.12.2026, раздел 147).

    Источник восстанавливается по истории закупки и её двойников (`share_fields` копирует ИНН
    без своей записи): ручная правка — запись `customer_inn` с пользователем; rusprofile —
    запись `customer_inn` от поиска (раздел 143/146); карточка ЕИС — `card_autofill` с «ИНН
    заказчика — …»; без записей — пришёл с площадки при сборе. `parent_name` — головная
    организация, если заказчик — филиал: у филиала своего ИНН нет, и это надо видеть рядом
    с номером, иначе ИНН выглядит чужим."""

    from app.models.user import User
    from app.services import tender_twins

    origin: dict = {"source": "none", "parent_name": parent_display(tender.customer_name), "note": None, "by": None, "at": None}
    inn = tender.customer_inn
    if not inn:
        return origin
    primary = tender_twins.subject(db, tender)
    ids = [record.id for record in (primary, *tender_twins.twins(db, primary))] or [tender.id]
    entry = db.scalars(
        select(TenderHistoryEntry)
        .where(
            TenderHistoryEntry.tender_id.in_(ids),
            or_(
                (TenderHistoryEntry.field_name == "customer_inn") & (TenderHistoryEntry.new_value == inn),
                (TenderHistoryEntry.field_name == "card_autofill")
                & TenderHistoryEntry.new_value.contains(f"ИНН заказчика — {inn}"),
            ),
        )
        .order_by(TenderHistoryEntry.created_at.desc())
        .limit(1)
    ).first()
    origin["source"] = "platform"
    if entry is None:
        return origin
    origin["at"] = entry.created_at
    if entry.field_name == "card_autofill":
        origin["source"] = "card"
    elif entry.user_id is not None:
        user = db.get(User, entry.user_id)
        origin["source"], origin["by"] = "manual", (user.full_name or user.username) if user else None
    else:
        origin["source"] = "rusprofile"
        match = re.search(r"\(([^()]*)\)", entry.comment or "")
        origin["note"] = match.group(1) if match and "филиал" not in match.group(1) else None
    return origin
