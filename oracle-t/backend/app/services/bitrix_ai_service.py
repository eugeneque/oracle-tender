"""Пакет ИИ-анализа во вкладку сделки Bitrix24 «ИИ анализ и решения» (20.10.2026).

Второй канал рядом с вебхуком (`bitrix_deal_service`, раздел 45 ARCHITECTURE.md). На портале
установлено приложение `/local/tools/tender_ai_analysis/` с обработчиком `receive.php`
(инструкция заказчика «коннект ИИ и Б24», `docs/AI_API.md` на портале, schema_version 2):
один подписанный JSON-пакет на тендер. Портал сам находит сделку по `deal_id` или по
`lookup` (номер процедуры + тип карточки + номер лота), при разрешении администратора
заводит компанию по ИНН и сделку в тестовой воронке и возвращает её id; короткие поля
пишет в карточку, подробные строки раскладывает по шести разделам вкладки.

Что важно по инструкции и почему так сделано:

1. **Подпись.** `hex(HMAC-SHA256(secret, timestamp + "." + request_id + "." + тело))` —
   от тех же байтов, что уходят в запрос, поэтому тело сериализуется один раз и хранится
   (`bitrix_ai_requests.body`). Секрет — только в `bitrix24_settings` (зашифрован), не в
   теле, не в журнале и не в ответах API.
2. **Повтор = те же байты.** Технически не принятый запрос (сеть, 5xx) повторяется с тем же
   `request_id`, `analysis_id` и телом; меняется только время в заголовке. Новый анализ —
   новые `request_id` и `analysis_id`.
3. **Постоянный `key` строки.** Портал обновляет строку по `section + type + key`, а не
   плодит дубль. Требования при повторном разборе документации пересоздаются с новыми id,
   поэтому ключ — хеш от вида, позиции и текста требования, а не id строки.
4. **Только факты и выводы ИИ.** Ни стадии, ни ответственных, ни решений сотрудников в пакете
   нет — их ведёт сам портал. Значения `data` портал показывает как есть, поэтому они
   по-русски; пустые не передаются (инструкция: «лучше не передавать, чем пустую строку»).
5. **Отправка выключена, пока её не включили** (`ai_push_enabled`) — портал боевой.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.crypto import SecretStorageError, decrypt_secret, encrypt_secret
from app.models.ai_profile import AiProfileScore
from app.models.analysis import (
    ComplianceMatrixEntry,
    ComplianceStatus,
    Requirement,
    RequirementKind,
    TenderOutcome,
    WinPercentage,
)
from app.models.bitrix_deal import BitrixAiRequest, BitrixDealLink
from app.models.integration_setting import Bitrix24Settings
from app.models.log import LogLevel
from app.models.manufacturer import Manufacturer, Product
from app.models.region import Region
from app.models.tender import Tender, TenderStage, TenderStatus, TenderType
from app.models.tender_card import TenderCard
from app.models.tender_document import TenderDocument
from app.models.tender_position import TenderPosition
from app.models.user import User, UserRole
from app.services import qualification_service, tender_positions, tender_twins
from app.services.audit import log_action
from app.services.tender_key_facts import KeyFact, is_generic_norm, key_facts, priority, split_requirement
from app.services.tz_reference import EQUIVALENT_ALLOWED_RE

if TYPE_CHECKING:
    from app.services.ai_conclusion_service import BrandLock

SCHEMA_VERSION = 2
SECTIONS = (
    "preparation",
    "technical_specification",
    "contract",
    "documents",
    "participants_prices",
    "fas",
    "matching",
)
# Пределы портала: 5 МБ на запрос и 5000 строк. Строки режем заранее и с запасом — длинная
# цитата из ТЗ на вкладке всё равно не читается.
MAX_BODY_BYTES = 5 * 1024 * 1024
MAX_ITEMS = 5000
MAX_TEXT = 2000
MAX_QUOTE = 600
TIMEOUT_SECONDS = 60.0
_MSK = ZoneInfo("Europe/Moscow")
_SINGLETON_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


class BitrixAiError(RuntimeError):
    """Отправка невозможна или портал ответил ошибкой. Текст — для человека, без секрета."""


class BitrixAiNotConfiguredError(BitrixAiError):
    """Не задан адрес обработчика или секрет."""


class BitrixAiPushDisabledError(BitrixAiError):
    """Отправка пакетов выключена администратором."""


# --- настройки --------------------------------------------------------------------------------


def _settings(db: Session) -> Bitrix24Settings:
    settings = db.get(Bitrix24Settings, _SINGLETON_ID)
    if settings is None:
        settings = Bitrix24Settings(id=_SINGLETON_ID)
        db.add(settings)
        db.flush()
    return settings


def _secret(settings: Bitrix24Settings) -> str | None:
    if not settings.ai_secret_encrypted:
        return None
    try:
        return decrypt_secret(settings.ai_secret_encrypted)
    except SecretStorageError:
        return None


def normalize_receiver_url(value: str) -> str:
    url = (value or "").strip()
    if not re.match(r"^https://[^/\s]+/\S+\.php$", url):
        raise BitrixAiError(
            "Адрес обработчика должен выглядеть так: https://портал/local/tools/"
            "tender_ai_analysis/integration/receive.php"
        )
    return url


def settings_out(db: Session) -> dict[str, Any]:
    settings = _settings(db)
    secret = _secret(settings)
    return {
        "receiver_url": settings.ai_receiver_url,
        "secret_set": secret is not None,
        # Секрет не отдаётся: только признак и последние четыре знака — сверить с порталом.
        "secret_hint": f"••••{secret[-4:]}" if secret else None,
        "push_enabled": settings.ai_push_enabled,
    }


def update_settings(db: Session, changes: dict[str, Any], *, actor: User) -> dict[str, Any]:
    """PATCH-семантика; пустой адрес или секрет — удаление, и отправка при этом выключается."""

    settings = _settings(db)
    notes: list[str] = []
    if "receiver_url" in changes:
        raw = (changes["receiver_url"] or "").strip()
        settings.ai_receiver_url = normalize_receiver_url(raw) if raw else None
        notes.append(f"обработчик {settings.ai_receiver_url}" if raw else "обработчик удалён")
    if "secret" in changes:
        raw = (changes["secret"] or "").strip()
        if raw and len(raw) < 16:
            raise BitrixAiError("Секрет слишком короткий — скопируйте его из настроек приложения целиком.")
        settings.ai_secret_encrypted = encrypt_secret(raw) if raw else None
        notes.append("секрет задан" if raw else "секрет удалён")
    if not settings.ai_receiver_url or not settings.ai_secret_encrypted:
        settings.ai_push_enabled = False
    if changes.get("push_enabled") is not None:
        enabled = bool(changes["push_enabled"])
        if enabled and (not settings.ai_receiver_url or not settings.ai_secret_encrypted):
            raise BitrixAiNotConfiguredError("Сначала укажите адрес обработчика и секрет.")
        settings.ai_push_enabled = enabled
        notes.append("отправка пакетов включена" if enabled else "отправка пакетов выключена")
    settings.updated_by_id = actor.id
    log_action(
        db,
        component="integrations",
        action="update_bitrix24_ai_settings",
        result="success",
        details=", ".join(notes) or "без изменений",
        user_id=actor.id,
    )
    db.commit()
    return settings_out(db)


# --- значения ---------------------------------------------------------------------------------


def _clip(text: str | None, limit: int = MAX_TEXT, *, lines: bool = False) -> str | None:
    # `lines` — переводы строк сохраняются: причины несоответствия в выжимке портал ждёт
    # каждую с новой строки.
    if text is None:
        return None
    if lines:
        text = "\n".join(re.sub(r"[^\S\n]+", " ", line).strip() for line in str(text).splitlines()).strip()
    else:
        text = re.sub(r"\s+", " ", str(text)).strip()
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _iso(value: date | datetime | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(_MSK).isoformat(timespec="seconds")
    # Дата без времени — полночь по Москве: портал требует ISO 8601 с часовым поясом.
    return datetime(value.year, value.month, value.day, tzinfo=_MSK).isoformat(timespec="seconds")


def _number(value: Decimal | float | None) -> float | int | None:
    if value is None:
        return None
    number = float(value)
    return int(number) if number.is_integer() else round(number, 2)


def _compact(data: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if value not in (None, "", [], {})}


def _key(prefix: str, *parts: Any) -> str:
    raw = "|".join(re.sub(r"\s+", " ", str(part or "")).strip().lower() for part in parts)
    return f"{prefix}-{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]}"


_CRITICALITY = {"critical": "Критическое", "important": "Важное", "minor": "Второстепенное"}
_COMPLIANCE = {
    "meets": "Соответствует",
    "partial": "Соответствует частично",
    "not_meets": "Не соответствует",
    "no_data": "Нет данных — нужно проверить",
}
_VERDICT = {
    "passes": "Проходит по ТЗ",
    "caveats": "Проходит с оговорками",
    "fails": "Не проходит по ТЗ",
    "unknown": "Не хватает данных",
}
_SEVERITY = {"significant": "Существенный", "moderate": "Умеренный", "minor": "Незначительный"}
# `status` строки — вывод ИИ, по нему портал рисует плашку («Нужно проверить»). Значения — как
# в примерах `docs/AI_API.md` 1.4.1: `extracted`, `matches`, `partially_matches`,
# `requires_review`; `not_matches` — по аналогии (в примерах портала не встречается).
STATUS_EXTRACTED = "extracted"
STATUS_REVIEW = "requires_review"
_ROW_STATUS = {
    "meets": "matches",
    "partial": "partially_matches",
    "not_meets": "not_matches",
    "no_data": STATUS_REVIEW,
}
_VERDICT_STATUS = {
    "passes": "matches",
    "caveats": "partially_matches",
    "fails": "not_matches",
    "unknown": STATUS_REVIEW,
}
_PRODUCT_STATUS = {
    "fits": "matches",
    "partial": "partially_matches",
    "not_fits": "not_matches",
    "unchecked": STATUS_REVIEW,
}
# Риски заключения про договор и исполнение — в раздел «Договор», остальные — в подготовку.
_CONTRACT_RISKS = {"contract", "price", "deadline", "logistics", "customer"}


def _status_rank(status: str) -> int:
    return {"meets": 0, "partial": 1, "no_data": 2, "not_meets": 3}.get(status, 4)


# --- короткие поля и поиск сделки ---------------------------------------------------------------


def procedure_number(tender: Tender) -> str:
    return (tender.registry_number or tender.external_id or "").strip()


def customer_inn(db: Session, tender: Tender) -> str | None:
    """Сохранённый ИНН заказчика, а для старых записей — реквизит из карточки любого двойника.

    Портал ищет по нему компанию, поэтому интерфейс и пакет используют одно значение. Подбор
    по наименованию организации запрещён: у филиалов названия могут совпадать."""

    from app.services.customer_identity_service import customer_inn_from_card, normalize_customer_inn

    primary = tender_twins.subject(db, tender)
    records = dict.fromkeys((tender, primary, *tender_twins.twins(db, primary)))
    for item in records:
        if inn := normalize_customer_inn(item.customer_inn):
            return inn
    # Все карточки сравниваются вместе: раздел заказчика у двойника важнее организатора у
    # выгруженной записи, как и до появления отдельной колонки (25.11.2026).
    sections = []
    for item in records:
        card = db.get(TenderCard, item.id)
        if card is not None:
            sections.extend((card.payload or {}).get("sections", []) or [])
    return customer_inn_from_card({"sections": sections})


def _direction(tender: Tender) -> str:
    text = (tender.title or "").lower()
    if re.search(r"\bгаз", text):
        return "GAS"
    if re.search(r"тепл", text):
        return "HEAT"
    if re.search(r"\bвод[аоыуя]|водоснаб|водомер|\bгвс\b|\bхвс\b", text):
        return "WATER"
    # Платформа отбирает закупки по учёту электроэнергии — это направление по умолчанию.
    return "ELECTRICITY"


def _tender_types(tender: Tender) -> list[str]:
    text = (tender.title or "").lower()
    types: list[str] = []
    mapping = {
        TenderType.SUPPLY_ONLY.value: "IPU",
        TenderType.COMPLEX.value: "COMPLEX",
        TenderType.WORKS_ONLY.value: "WORKS",
        TenderType.REVERIFICATION.value: "VERIFY",
    }
    if tender.tender_type in mapping:
        types.append(mapping[tender.tender_type])
    if "успд" in text:
        types.append("USPD")
    if re.search(r"аиис|аскуэ|асуэ|аис куэ", text):
        types.append("ASKUE")
    if re.search(r"программн|\bпо\b", text):
        types.append("SOFTWARE")
    if not types and re.search(r"счётчик|счетчик|прибор", text):
        types.append("IPU")
    return list(dict.fromkeys(types))


def _result_status(db: Session, tender: Tender) -> str:
    """Результат НАШЕЙ заявки. Bitrix24 1.7.0: «не присваивать LOSS при неучастии или
    отсутствии записи о компании». Прежде здесь стоял LOSS при любом победителе не из МИРТЕК
    (по названию производителя в `tender_outcomes`) — и при неучастии тоже; таблица логикой не
    заполнялась, поэтому ошибка не проявлялась. Теперь — только по нашему ИНН в протоколах
    (раздел 96 ARCHITECTURE.md); нас в протоколах нет — PENDING."""

    if tender.status == TenderStatus.CANCELLED.value:
        return "CANCELLED"
    from app.services.protocol_results_service import our_result

    return our_result(db, tender) or "PENDING"


# Статус самой процедуры — отдельно от `result_status` (итог НАШЕЙ заявки): просьба Bitrix24
# 02.12.2026, раздел 151 ARCHITECTURE.md. Коды — по этапам ЕИС; «не состоялась» (FAILED) —
# только по прямой записи итогового протокола, по косвенным признакам не выводится.
_STAGE_CODES = (
    ("приостан", "SUSPENDED"),
    ("отмен", "CANCELLED"),
    ("подача заявок", "COLLECTING"),
    ("работа комиссии", "EVALUATION"),
    ("заверш", "COMPLETED"),
)
_STATUS_CODES = {
    TenderStatus.COLLECTING_BIDS.value: "COLLECTING",
    TenderStatus.EVALUATION.value: "EVALUATION",
    TenderStatus.COMPLETED.value: "COMPLETED",
    TenderStatus.CANCELLED.value: "CANCELLED",
}


def procedure_stage(db: Session, tender: Tender) -> str | None:
    """«Этап закупки» карточки ЕИС дословно (карточка — у основной записи группы двойников)."""

    from app.services import eis_card_tables

    card = db.get(TenderCard, tender_twins.subject(db, tender).id)
    return eis_card_tables.official_stage(card.payload if card else None)


def procedure_status(db: Session, tender: Tender, lot: dict[str, Any] | None = None) -> str | None:
    """Статус процедуры: COLLECTING, EVALUATION, COMPLETED, SUSPENDED, CANCELLED, FAILED.

    Порядок: приостановка/отмена по этапу ЕИС (или отмена в Сове) → исход итогового протокола
    (FAILED — признана несостоявшейся; у сделки лота — по этому лоту, у закупки — если
    несостоявшимися признаны все лоты с итогом) → этап ЕИС → статус Совы. Не определён — None,
    поле не передаётся."""

    from app.services.protocol_results_service import get_results

    stage = (procedure_stage(db, tender) or "").lower()
    by_stage = next((code for marker, code in _STAGE_CODES if marker in stage), None)
    if by_stage in ("SUSPENDED", "CANCELLED"):
        return by_stage
    if tender.status == TenderStatus.CANCELLED.value:
        return "CANCELLED"
    lots = get_results(db, tender)["lots"]
    if lot is not None:
        lots = [item for item in lots if item.get("lot_number") == lot["lot_number"]]
    outcomes = {item.get("outcome") for item in lots if item.get("final") and item.get("outcome")}
    if outcomes == {"FAILED"}:
        return "FAILED"
    if outcomes == {"CANCELLED"}:
        return "CANCELLED"
    return by_stage or _STATUS_CODES.get(tender.status or "")


def procedure_lots(db: Session, tender: Tender) -> list[dict[str, Any]]:
    """Лоты закупки из «Списка лотов» карточки ЕИС (номер, наименование, цена). Пусто, если
    карточки нет — тогда лот считается единственным. Отдельные сделки лотов (`record_type=LOT`,
    22.11.2026, пп. 1, 50 перечня Bitrix24) заводятся, только когда лотов больше одного."""

    from app.services import eis_card_tables

    card = db.get(TenderCard, tender_twins.subject(db, tender).id)
    found = eis_card_tables.lots(card.payload if card else None)
    by_number = {item["lot_number"]: item for item in found}
    return [by_number[number] for number in sorted(by_number, key=int)]


def is_multi_lot(db: Session, tender: Tender) -> bool:
    return len(procedure_lots(db, tender)) > 1


def lot_number_source(db: Session, tender: Tender, lot: dict[str, Any] | None, *, multi: bool) -> str | None:
    """`SOURCE` — номер лота из сведений о закупке, `ASSUMED` — «1» единственного лота поставлен
    СОВОЙ, `None` — у карточки номера лота нет (общая карточка многолотовой закупки)."""

    if lot is not None:
        return "SOURCE"
    if multi:
        return None
    return "SOURCE" if [item["lot_number"] for item in procedure_lots(db, tender)] == ["1"] else "ASSUMED"


def linked_record_type(db: Session, tender: Tender) -> str | None:
    """Вид карточки сделки закупки в портале — как её создали: `record_type` последней принятой
    полной выгрузки на эту сделку (01.12.2026).

    Пакет событий портал сверяет с видом карточки (`IDENTITY_EVENT_SCOPE_CONFLICT`). Сделки,
    заведённые до лотовых сделок (раздел 116, 22.11.2026), — `SINGLE` с лотом «1», даже если
    закупка многолотовая; а события по ним уходили адресованными общей карточке `PROCEDURE`,
    которой в портале нет, — сделка 2058, «пакет события адресован другой карточке». Пакеты
    без `record_type` (до 22.11) — тоже `SINGLE`. Выгрузки не было — None (решает число лотов)."""

    deal_id = _deal_id(db, tender)
    if deal_id <= 0:
        return None
    ids = list(dict.fromkeys((tender.id, tender_twins.subject(db, tender).id)))
    rows = db.scalars(
        select(BitrixAiRequest.body)
        .where(
            BitrixAiRequest.tender_id.in_(ids),
            BitrixAiRequest.full_snapshot.is_(True),
            BitrixAiRequest.accepted.is_(True),
            BitrixAiRequest.deal_id == deal_id,
        )
        .order_by(BitrixAiRequest.sent_at.desc().nulls_last())
    )
    for body in rows:
        try:
            payload = json.loads(body)
        except (TypeError, ValueError):
            continue
        fields = payload.get("deal_fields") or {}
        if fields.get("record_type") == "LOT":
            continue  # пакет сделки лота — не про общую карточку
        return fields.get("record_type") or "SINGLE"
    return None


def build_lookup(
    db: Session, tender: Tender, lot: dict[str, Any] | None = None, *, card_type: str | None = None
) -> dict[str, Any]:
    # У общей карточки многолотовой закупки номера лота нет и в `lookup` (Bitrix24, 23.11.2026).
    # `card_type` — вид уже созданной карточки (`linked_record_type`): `SINGLE` остаётся лотом «1».
    multi = is_multi_lot(db, tender) if card_type != "SINGLE" else False
    return _compact(
        {
            "procedure_number": procedure_number(tender),
            "lot_number": lot["lot_number"] if lot else (None if multi else "1"),
            "customer_inn": customer_inn(db, tender),
            "customer_name": _clip(tender.customer_name, 500),
            "procedure_url": tender.source_url,
        }
    )


# Разбор дат процедуры из карточки ЕИС вынесен в общий модуль 20.10.2026: теми же
# значениями карточка уточняет сроки подачи у самого тендера (раздел 68 ARCHITECTURE.md).
from app.services.eis_card_dates import card_dates, parse_card_datetime  # noqa: E402,F401


def delivery_region(db: Session, tender: Tender) -> str | None:
    """Регион поставки: код из разбора закупки, иначе — по адресу первого места поставки из
    условий поставки (раздел 85). Замечание администратора Bitrix24 10.11.2026: поле нужно
    порталу для обязательных полей новой компании, а у 32616544947 его в пакете не было."""

    if tender.region_delivery_code:
        region = db.get(Region, tender.region_delivery_code)
        if region:
            return region.name
    from app.services.delivery_terms_service import get_terms
    from app.services.region_resolver import region_from_address

    for point in get_terms(db, tender)["points"]:
        region = region_from_address(db, point.get("delivery_address"))
        if region:
            return region.name
    return None


def customer_region(db: Session, tender: Tender) -> str | None:
    """Регион заказчика — запасное значение для портала, когда региона поставки нет
    (замечание 10.11.2026): регион организатора из разбора, иначе по коду в ИНН заказчика."""

    if tender.region_organizer_code:
        region = db.get(Region, tender.region_organizer_code)
        if region:
            return region.name
    from app.services.region_resolver import region_from_inn

    region = region_from_inn(db, customer_inn(db, tender))
    return region.name if region else None


def _platform_commission(db: Session, tender: Tender) -> float | int | None:
    from app.services.contract_conditions_service import get_conditions, platform_commission

    return platform_commission(get_conditions(db, tender)["conditions"])


def _document_trade_dates(db: Session, tender: Tender, dates: dict[str, Any]) -> dict[str, Any]:
    """Даты аукциона и переторжки из документации (раздел 115, пп. 2–3) — только если карточки
    ЕИС нет и в тексте указаны и время, и пояс: иначе поле сделки не заполняется."""

    if dates.get("auction_date") and dates.get("rebid_date"):
        return {}
    from app.services import notice_dates

    found = notice_dates.for_tender(db, tender)
    out = {}
    for key, field in (("auction", "auction_date"), ("rebid", "rebid_date")):
        item = found.get(key)
        if not dates.get(field) and item and item.kind == "exact" and item.moment is not None:
            out[field] = item.moment
    return out


def build_deal_fields(db: Session, tender: Tender, lot: dict[str, Any] | None = None) -> dict[str, Any]:
    from app.services.price_vat_service import deal_amount

    dates = card_dates(db, tender)
    dates = {**_document_trade_dates(db, tender, dates), **{k: v for k, v in dates.items() if v}}
    subject = _clip(tender.title, 180) or "Закупка"
    multi = lot is not None or is_multi_lot(db, tender)
    if lot is not None:
        # Сделка лота: сумма — цена лота, не всей закупки.
        lot_title = f"{procedure_number(tender)} — {lot.get('name') or subject} — лот {lot['lot_number']}"
    elif multi:
        lot_title = f"{procedure_number(tender)} — {subject}"
    else:
        lot_title = f"{procedure_number(tender)} — {subject} — лот 1"
    result_status = _result_status(db, tender)
    source_amount = lot["price"] if lot and lot.get("price") is not None else tender.price
    # П. 96: в сумму сделки — опубликованная цена с НДС 22 % либо расчётная из цены без НДС.
    # Неоднозначность не меняет сумму площадки; после победы договорную сумму НМЦК не затираем.
    amount_with_vat = deal_amount(tender, lot, won=result_status == "WIN")
    fields = _compact(
        {
            "title": lot_title[:250],
            # Bitrix24 (19.11.2026): название сделки формирует портал, ему нужно полное исходное
            # наименование и реестровый номер строкой (ведущие нули сохраняются — это не число).
            "procurement_name": _clip(tender.title, 2000),
            "notice_number": procedure_number(tender) or None,
            "amount": _number(amount_with_vat if amount_with_vat is not None else source_amount),
            "currency": tender.currency or "RUB",
            "procedure_url": tender.source_url,
            "direction": _direction(tender),
            "tender_types": _tender_types(tender),
            "delivery_region": delivery_region(db, tender),
            "customer_region": customer_region(db, tender),
            "procurement_method": _clip(tender.procurement_method, 255),
            # Карточка точнее: окончание подачи в модели — дата из списка выдачи ЕИС без времени.
            "application_start": _iso(dates.get("application_start") or tender.application_start),
            "application_end": _iso(dates.get("application_end") or tender.application_end),
            "result_date": _iso(dates.get("result_date")),
            "auction_date": _iso(dates.get("auction_date")),
            "rebid_date": _iso(dates.get("rebid_date")),
            # Сумма комиссии — только прямо указанная в документах (раздел 95); тариф не
            # пересчитывается, правило госплощадок по памяти не подставляется.
            "platform_commission": _platform_commission(db, tender),
            # Один лот — одна карточка (`SINGLE`). Несколько лотов — общая карточка закупки
            # (`PROCEDURE`, без номера лота) и отдельные сделки лотов (`LOT`): 22.11.2026,
            # «при нескольких будут общая карточка и отдельные сделки лотов» (Bitrix24).
            "lot_number": lot["lot_number"] if lot else (None if multi else "1"),
            # Откуда номер лота (19.12.2026, раздел 231; вопрос Bitrix24 о JSON 24.11): SOURCE —
            # номер есть в сведениях о закупке («Список лотов» ЕИС), ASSUMED — лот один, а номера в
            # источнике нет, и «1» поставила СОВА. У общей карточки многолотовой закупки номера нет.
            "lot_number_source": lot_number_source(db, tender, lot, multi=multi),
            "lot_name": _clip(lot.get("name"), 500) if lot else None,
            "record_type": "LOT" if lot else ("PROCEDURE" if multi else "SINGLE"),
            "result_status": result_status,
            # Состояние процедуры — отдельно от результата заявки (раздел 151).
            "procedure_status": procedure_status(db, tender, lot),
            "procedure_stage": _clip(procedure_stage(db, tender), 255),
        }
    )
    return fields


_PRICING_VAT_BASIS = {"included": "INCLUDED", "excluded": "EXCLUDED", "not_applicable": "NOT_TAXABLE"}


def _pricing_kind(quote: str) -> str | None:
    """Вид цены по формулировке документа; общий с расчётом сделки справочник п. 96."""

    from app.services.price_vat_service import price_kind

    return price_kind(quote)


def build_pricing(tender: Tender, lot: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Блок `pricing` верхнего уровня пакета: исходная сумма, вид цены и НДС из документации.

    По п. 96 ставка 22 % передаётся и тогда, когда она принята для расчёта при неуказанной
    ставке. Сама расчётная сумма в этот блок не подмешивается: она видна отдельной строкой
    анализа и попадает в `deal_fields.amount` только по правилу `price_vat_service.vat22`.
    """

    from app.services.price_vat_service import record_for_lot, vat22

    record = record_for_lot(tender, lot) or {}
    if not record or (tender.currency or "RUB") != "RUB":
        return None
    basis = _PRICING_VAT_BASIS.get(record.get("mode"))
    kind = _pricing_kind(record.get("quote") or "")
    amount = record.get("doc_price")
    if basis is None or kind is None or not amount:
        return None
    calculated = vat22(tender, lot)
    rate = None
    if basis != "NOT_TAXABLE":
        if calculated["eligible"]:
            rate = 22
        elif record.get("vat_rate") and not record.get("rate_assumed"):
            rate = _number(Decimal(record["vat_rate"]))
    return _compact(
        {
            "source_amount": f"{Decimal(amount):.2f}",
            "amount_kind": kind,
            "vat_basis": basis,
            "vat_rate": rate,
            "source_document": _clip(record.get("document"), 500),
            "source_text": _clip(record.get("quote"), 1000),
        }
    )


def _pricing_rows(db: Session, tender: Tender, sections: dict[str, list[dict[str, Any]]]) -> None:
    """Исходная цена и отдельная цена с НДС 22 % по п. 96 — для процедуры и каждого лота."""

    from app.services.price_vat_service import vat22

    lots = procedure_lots(db, tender)
    targets: list[dict[str, Any] | None] = [None, *lots] if len(lots) > 1 else [None]
    for lot in targets:
        number = lot.get("lot_number") if lot else None
        result = vat22(tender, lot)
        record = result["record"]
        kind = _pricing_kind(record.get("quote") or "")
        reason = result["review_reason"]
        if result["eligible"] and kind is None:
            reason = "Назначение цены (лот, договор или единичные расценки) не определено"
        data = {
            "source_amount": result["source_amount"],
            "amount_kind": kind,
            "vat_basis": _PRICING_VAT_BASIS.get(record.get("mode")),
            "amount_with_vat_22": result["amount_with_vat_22"] if result["eligible"] and kind else None,
            "calculation_basis": result.get("calculation_basis") if result["eligible"] and kind else None,
            "review_reason": reason,
            "source_document": record.get("document"),
            "source_text": _clip(record.get("quote"), 1000),
            "lot_number": number,
        }
        sections["contract"].append(
            _row(
                f"price-vat-22{('-lot-' + number) if number else ''}",
                "contract_condition",
                "НМЦК и НДС 22%" + (f" (лот {number})" if number else ""),
                data,
                evidence=_evidence(record.get("document"), record.get("quote")),
                status=STATUS_EXTRACTED if result["eligible"] and kind else STATUS_REVIEW,
            )
        )


# --- подробные строки ---------------------------------------------------------------------------


def _documents(db: Session, tender: Tender) -> dict[uuid.UUID, str]:
    return {
        doc.id: doc.file_name
        for doc in db.scalars(select(TenderDocument).where(TenderDocument.tender_id == tender.id))
    }


def _evidence(document: str | None, quote: str | None) -> list[dict[str, Any]]:
    item = _compact({"document": document, "quote": _clip(quote, MAX_QUOTE)})
    return [item] if item else []


def _row(
    key: str,
    type_: str,
    title: str,
    data: dict[str, Any],
    *,
    evidence: list[dict[str, Any]] | None = None,
    confidence: float | None = None,
    updated_at: datetime | None = None,
    status: str = STATUS_EXTRACTED,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "key": key,
        "type": type_,
        "title": _clip(title, 250) or "—",
        "status": status,
        "data": _compact(data),
        "evidence": evidence or [],
    }
    if confidence is not None:
        row["confidence"] = round(max(0.0, min(1.0, float(confidence))), 3)
    if updated_at is not None:
        row["source_updated_at"] = _iso(updated_at)
    return row


def _equivalent_allowed(requirement: Requirement) -> str | None:
    """«Нет» — фирменное ПО/сервис без оговорки; «Да» — в самом требовании «или эквивалент» /
    «или аналог» (сделка 2092, 03.12.2026: «МИР С-07.05S-… или аналог»)."""

    if requirement.vendor_exclusive:
        return "Нет"
    text = f"{requirement.text or ''} {requirement.normalized_text or ''}"
    return "Да" if EQUIVALENT_ALLOWED_RE.search(text) else None


def _requirement_title(requirement: Requirement) -> str:
    # Полный текст — в `data.requirement`; заголовок строки во вкладке короткий.
    return _clip(requirement.field_name or requirement.category or requirement.text, 120) or "Требование"


def _mirtek_cells(db: Session, tender: Tender) -> dict[uuid.UUID, tuple[ComplianceMatrixEntry, str | None]]:
    """Лучшая ячейка матрицы МИРТЕК по каждому требованию и модель, к которой она относится."""

    rows = db.execute(
        select(ComplianceMatrixEntry, Product.model_name)
        .join(Manufacturer, Manufacturer.id == ComplianceMatrixEntry.manufacturer_id)
        .outerjoin(Product, Product.id == ComplianceMatrixEntry.product_id)
        .where(ComplianceMatrixEntry.tender_id == tender.id, Manufacturer.is_mirtek.is_(True))
    ).all()
    best: dict[uuid.UUID, tuple[ComplianceMatrixEntry, str | None]] = {}
    for entry, model in rows:
        current = best.get(entry.requirement_id)
        if current is None or _status_rank(entry.status) < _status_rank(current[0].status):
            best[entry.requirement_id] = (entry, model)
    return best


_MIME = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "rtf": "application/rtf",
    "txt": "text/plain",
    "zip": "application/zip",
}


def _file_size_label(doc: TenderDocument) -> str | None:
    """«2.4 МБ» — размер скачанного файла; файла в хранилище нет — не передаём."""

    if not doc.storage_path:
        return None
    from app.services.document_service import get_storage_root

    try:
        size = (get_storage_root() / doc.storage_path).stat().st_size
    except OSError:
        return None
    if size >= 1024 * 1024:
        return f"{size / 1024 / 1024:.1f} МБ"
    return f"{max(1, round(size / 1024))} КБ"


_ANALYSIS_STATUS = {"success": "analyzed", "pending": "pending", "error": "failed"}


def document_row(
    tender: Tender,
    doc: TenderDocument,
    published_at: datetime | None = None,
    *,
    lot_numbers: list[str] | None = None,
) -> dict[str, Any]:
    """Строка `procurement_document` раздела `documents` (API 1.7.0). Ключ постоянен для одной
    редакции одного документа (по адресу файла): новая редакция — новый адрес, новая строка,
    прежняя не исчезает. `file_url` — только HTTPS; иначе ссылка на файл не передаётся."""

    from app.models.tender_document import DOCUMENT_CLASS_LABELS

    label = DOCUMENT_CLASS_LABELS.get(doc.document_class or "", "Прочее")
    https = (doc.source_url or "").startswith("https://")
    return _row(
        f"document-{procedure_number(tender)}-{hashlib.sha1((doc.source_url or doc.file_name).encode('utf-8')).hexdigest()[:12]}",
        "procurement_document",
        label if doc.document_class and doc.document_class != "other" else doc.file_name,
        {
            "file_name": doc.file_name,
            "document_type": label,
            "mime_type": _MIME.get((doc.file_type or "").lower().lstrip(".")),
            "file_size": _file_size_label(doc),
            "file_url": doc.source_url if https else None,
            "source_url": tender.source_url if (tender.source_url or "").startswith("https://") else None,
            # Дата публикации на площадке — только если она известна (событие из карточки ЕИС);
            # время получения Битрикс фиксирует сам. Статус разбора виден даже у файла, который
            # прочитать нельзя (23.11.2026, замечание Bitrix24: файл должен появиться всегда).
            "published_at": _iso(published_at),
            "analysis_status": _ANALYSIS_STATUS.get(doc.parse_status, "pending"),
            "analysis_note": _clip(doc.parse_error, 500) if doc.parse_status == "error" else None,
            # Связь с лотом — только подтверждённая; без неё документ остаётся на карточке процедуры.
            "lot_number": lot_numbers[0] if lot_numbers and len(lot_numbers) == 1 else None,
            "lot_numbers": lot_numbers or None,
            "relation_status": "ESTABLISHED" if lot_numbers else None,
        },
        status="published",
        confidence=1.0,
    )


def _delivery_rows(db: Session, tender: Tender, sections: dict[str, list[dict[str, Any]]]) -> None:
    """Модель поставки, места поставки, график и заявки (API 1.7.0, раздел `contract`)."""

    from app.services.delivery_terms_service import get_terms

    terms = get_terms(db, tender)

    def evidence(item: dict[str, Any]) -> list[dict[str, Any]]:
        return _evidence(item.get("document"), item.get("quote"))

    model = terms["supply_model"]
    if model:
        sections["contract"].append(
            _row(
                "supply-model",
                "supply_model",
                "Модель поставки",
                {k: model.get(k) for k in ("delivery_mode", "delivery_order", "general_delivery_terms", "nomenclature_link", "contract_type")},
                evidence=evidence(model),
            )
        )
    for index, point in enumerate(terms["points"], start=1):
        lot = point.get("lot_number") or "1"
        sections["contract"].append(
            _row(
                _key(f"delivery-point-lot-{lot}", point.get("consignee_inn"), point.get("consignee_name"), point.get("delivery_address")),
                "delivery_point",
                f"Место поставки №{index}",
                {k: point.get(k) for k in ("consignee_name", "consignee_inn", "consignee_kpp", "delivery_address", "lot_number", "related_positions", "relation_status")},
                evidence=evidence(point),
            )
        )
    for stage in terms["stages"]:
        lot = stage.get("lot_number") or "1"
        sections["contract"].append(
            _row(
                f"delivery-schedule-lot-{lot}-stage-{stage.get('stage_number')}",
                "delivery_schedule",
                f"Этап №{stage.get('stage_number')}",
                {k: stage.get(k) for k in ("stage_number", "delivery_period", "trigger_event", "quantity_or_volume", "consignee_name", "delivery_address", "lot_number", "related_positions", "relation_status")},
                evidence=evidence(stage),
            )
        )
    requests = terms["requests"]
    if requests:
        sections["contract"].append(
            _row(
                "delivery-request-terms",
                "delivery_request_terms",
                "Условия поставки по заявкам",
                {k: requests.get(k) for k in ("request_method", "fulfillment_term", "min_volume", "max_volume", "request_period", "nomenclature_defined_in_request", "quantity_defined_in_request", "address_defined_in_request", "consignee_defined_in_request")},
                evidence=evidence(requests),
            )
        )


_DAY_TYPE_LABELS = {"CALENDAR": "календарные", "WORKING": "рабочие"}
_OBLIGATION_LABELS = {
    "GUARANTEED_VOLUME": "Обязательный объём",
    "LIMIT_ONLY": "Лимит без гарантированной закупки",
    "MINIMUM_PLUS_LIMIT": "Обязательный минимум плюс лимит",
}


def _contract_condition_rows(db: Session, tender: Tender, sections: dict[str, list[dict[str, Any]]]) -> int:
    """Условия договора и обеспечения (раздел 95 ARCHITECTURE.md): строки `contract_condition`
    раздела `contract`, обеспечение заявки — `checklist` раздела `preparation`. Возвращает
    число строк: при нуле остаются прежние короткие «Условия договора».

    Обеспечение (раздел 156, 05.12.2026): статус `presence` у каждой строки («Указано» /
    «Не требуется» / «Не удалось извлечь»), противоречие документов — несколько строк одного
    вида с `conflict = Да`, условие, общее для всех лотов многолотовой закупки, — `lot_numbers`
    всех лотов (уходит в сделку каждого лота)."""

    from app.services.contract_conditions_service import BASE_TYPES, KINDS, MULTI_KINDS, VAT_TYPES, get_conditions

    found = get_conditions(db, tender)
    lots = [lot["lot_number"] for lot in procedure_lots(db, tender)]
    multi_lot = len(lots) > 1
    count = 0
    numbers: dict[str, int] = {}
    conflict_numbers: dict[tuple[str, str], int] = {}

    def place(kind: str) -> tuple[str, str]:
        if kind == "APPLICATION_SECURITY":
            return "preparation", "checklist"
        if kind == "SUPPLIER_OBLIGATION":  # п. 28: «действие → событие → срок → результат»
            return "contract", "obligation"
        return "contract", "contract_condition"

    def lot_fields(item: dict[str, Any]) -> dict[str, Any]:
        lot = item.get("lot_number") or "1"
        if multi_lot and item.get("all_lots"):
            return {"lot_number": None, "lot_numbers": lots}
        return {"lot_number": lot}

    for item in found["conditions"]:
        kind, lot = item["kind"], item.get("lot_number") or "1"
        numbers[kind] = numbers.get(kind, 0) + 1
        title = KINDS[kind] + (f" {numbers[kind]}" if kind in MULTI_KINDS and numbers[kind] > 1 else "")
        if lot != "1" or (multi_lot and not item.get("all_lots")):
            title += f" (лот {lot})"
        # Ключ одиночного вида — от вида и лота: повторный разбор обновляет ту же строку, даже
        # если модель переформулировала условие. У повторяющихся — ещё и от текста. Вторая и
        # следующие записи противоречия — свой ключ от источника и чисел.
        base_key = f"contract-condition-{kind.lower().replace('_', '-')}"
        conflict_index = 0
        if item.get("conflict") and kind not in MULTI_KINDS:
            conflict_index = conflict_numbers[(kind, lot)] = conflict_numbers.get((kind, lot), 0) + 1
        if kind in MULTI_KINDS:
            key = _key(base_key, lot, item.get("value") or item.get("term"))
        elif conflict_index > 1:
            key = _key(base_key, lot, "conflict", item.get("document"), item.get("presence"), item.get("amount"), item.get("percent"))
            title += f" — вариант {conflict_index}"
        else:
            key = f"{base_key}-lot-{lot}"
        absent = item.get("presence") == "NOT_REQUIRED"
        data = {
            "condition_kind": kind,
            "presence": "Не требуется" if absent else "Указано",
            "condition": "Не требуется (прямо указано в документации)" if absent else item.get("value"),
            "amount": item.get("amount"),
            "percent": item.get("percent"),
            "calculation_base": item.get("base"),
            "calculation_base_type": BASE_TYPES.get(item.get("base_type") or ""),
            "vat": VAT_TYPES.get(item.get("vat") or ""),
            "term": item.get("term"),
            "day_type": _DAY_TYPE_LABELS.get(item.get("day_type") or ""),
            "trigger_event": item.get("trigger_event"),
            "payer": item.get("payer"),
            "allowed_forms": item.get("allowed_forms"),
            "guarantee_validity": item.get("guarantee_validity"),
            "guarantee_requirements": item.get("guarantee_requirements"),
            "obligation_model": _OBLIGATION_LABELS.get(item.get("obligation_model") or ""),
            "result_form": item.get("result"),
            "obligated_party": item.get("obligated_party"),
            "document_form": item.get("document_form"),
            "recurrence": item.get("recurrence"),
            "recurrence_period": item.get("recurrence_period"),
            **lot_fields(item),
        }
        if item.get("conflict"):
            data["conflict"] = "Да"
            data["conflict_note"] = "Документы расходятся: у этого вида условия несколько вариантов, каждый со своим источником."
        evidence = [
            _compact({"document": item.get("document"), "page": item.get("page"), "quote": _clip(item.get("quote"), MAX_QUOTE)})
        ]
        # Санкции — всегда на проверку (п. 24 перечня); противоречие и условие без цитаты — тоже.
        review = kind == "PENALTY" or not item.get("quote") or bool(item.get("conflict"))
        section, type_ = place(kind)
        if kind == "SUPPLIER_OBLIGATION":
            data["action"] = data.pop("condition")
            data.pop("presence")
        sections[section].append(
            _row(
                key,
                type_,
                title,
                data,
                evidence=[e for e in evidence if e],
                status=STATUS_REVIEW if review else STATUS_EXTRACTED,
            )
        )
        count += 1
    # Обеспечение упомянуто, но не разобрано — строка «Не удалось извлечь» на проверку. Ключ —
    # тот же, что у разобранного условия: следующий удачный разбор обновит эту же строку.
    for item in found["not_extracted"]:
        kind = item["kind"]
        section, type_ = place(kind)
        evidence = _compact({"document": item.get("document"), "quote": _clip(item.get("quote"), MAX_QUOTE)})
        sections[section].append(
            _row(
                f"contract-condition-{kind.lower().replace('_', '-')}-lot-1",
                type_,
                f"{KINDS[kind]}: не удалось извлечь",
                {
                    "condition_kind": kind,
                    "presence": "Не удалось извлечь",
                    "condition": "В документации есть упоминание, но условие не разобрано — проверьте по документу.",
                    **({"lot_number": None, "lot_numbers": lots} if multi_lot else {"lot_number": "1"}),
                },
                evidence=[evidence] if evidence else [],
                status=STATUS_REVIEW,
            )
        )
        count += 1
    return count


_RESULT_LABELS = {
    "WIN": "Победа",
    "LOSS": "Проигрыш",
    "NOT_ADMITTED": "Заявка не допущена",
    "PENDING": "Рассмотрение продолжается",
}
_ADMISSION_LABELS = {"ADMITTED": "Допущена", "REJECTED": "Отклонена"}


def protocol_rows(db: Session, tender: Tender, sections: dict[str, list[dict[str, Any]]]) -> int:
    """Итог процедуры и участники из протоколов (раздел 96 ARCHITECTURE.md): строка
    `procedure_result` на лот и `participant` на участника лота. Возвращает число строк."""

    from app.services.protocol_results_service import get_results, labels

    results = get_results(db, tender)
    names = labels()
    single_lot = len(results["lots"]) <= 1
    count = 0
    for lot in results["lots"]:
        number = lot.get("lot_number") or "1"
        deviation = None
        if lot.get("winner_price") is not None and tender.price and single_lot:
            deviation = round((float(lot["winner_price"]) / float(tender.price) - 1) * 100, 2)
        conflicts = lot.get("conflicts") or []
        our = lot.get("our_result")
        # Не итоговый протокол, противоречия и наш недопуск — на проверку тендерному отделу
        # (пп. 69, 79, 85 перечня).
        review = not lot.get("final") or bool(conflicts) or our == "NOT_ADMITTED" or (bool(lot.get("winner")) and not lot.get("quote"))
        sections["participants_prices"].append(
            _row(
                "procedure-result" if number == "1" else f"procedure-result-lot-{number}",
                "procedure_result",
                "Итог процедуры" + ("" if number == "1" else f" (лот {number})"),
                {
                    "lot_number": number,
                    "protocol_kind": names["kinds"].get(lot.get("protocol_kind") or ""),
                    "protocol_date": lot.get("protocol_date"),
                    "protocol_number": lot.get("protocol_number"),
                    "is_final": lot.get("final"),
                    "procedure_outcome": names["outcomes"].get(lot.get("outcome") or ""),
                    "failed_reason": lot.get("failed_reason"),
                    "winner": lot.get("winner"),
                    "winner_inn": lot.get("winner_inn"),
                    "preliminary_winner": lot.get("preliminary_winner"),
                    "initial_price": _number(tender.price) if single_lot else None,
                    "final_price": lot.get("winner_price"),
                    "deviation_percent": deviation,
                    "participants_count": lot.get("participants_count"),
                    "our_result": _RESULT_LABELS.get(our or ""),
                    "our_rejection_reason": _clip(lot.get("our_rejection_reason")),
                    "conflicts": "; ".join(conflicts) or None,
                    "document": lot.get("protocol_document"),
                    # Редакции протокола (п. 84) и уверенность по полям правилом (п. 86, раздел 113).
                    "revision_of": lot.get("revision_of"),
                    "superseded_documents": "; ".join(lot.get("superseded_documents") or []) or None,
                    "confidence_winner": (lot.get("confidence") or {}).get("winner"),
                    "confidence_price": (lot.get("confidence") or {}).get("price"),
                    "confidence_result": (lot.get("confidence") or {}).get("result"),
                    "confidence_lot": (lot.get("confidence") or {}).get("lot"),
                    "confidence_version": (lot.get("confidence") or {}).get("version"),
                    "confidence_basis": (lot.get("confidence") or {}).get("basis"),
                },
                evidence=_evidence(lot.get("protocol_document"), lot.get("quote")),
                confidence=min(
                    (v for k, v in (lot.get("confidence") or {}).items() if k != "basis" and isinstance(v, (int, float))),
                    default=None,
                ),
                status=STATUS_REVIEW if review else STATUS_EXTRACTED,
            )
        )
        count += 1
    for item in results["participants"]:
        number = item.get("lot_number") or "1"
        label = item.get("name") or (f"Заявка №{item['application_number']}" if item.get("application_number") else "Участник")
        identity = item.get("inn") or item.get("application_number") or item.get("name")
        sources = item.get("sources") or []
        sections["participants_prices"].append(
            _row(
                _key(f"participant-lot-{number}", identity),
                "participant",
                label,
                {
                    "participant": item.get("name"),
                    "inn": item.get("inn"),
                    "kpp": item.get("kpp"),
                    "application_number": item.get("application_number"),
                    "lot_number": number,
                    "price": item.get("price"),
                    "currency": item.get("currency"),
                    "vat": item.get("vat"),
                    "admission": _ADMISSION_LABELS.get(item.get("admission") or ""),
                    "rejection_reason": _clip(item.get("rejection_reason")),
                    "rejection_category": names["rejection"].get(item.get("rejection_category") or ""),
                    "place": item.get("place"),
                    "is_winner": True if item.get("is_winner") is True and item.get("in_final") else None,
                    "is_ours": item.get("is_ours") or None,
                    "delivery_term": item.get("delivery_term"),
                },
                evidence=[
                    _compact({"document": src.get("document"), "quote": _clip(src.get("quote"), MAX_QUOTE)})
                    for src in sources
                ],
                status=STATUS_REVIEW if item.get("conflict") or not sources else STATUS_EXTRACTED,
            )
        )
        count += 1
    return count


def _document_rows(
    db: Session,
    tender: Tender,
    sections: dict[str, list[dict[str, Any]]],
    *,
    requirements: list[Requirement] | None = None,
    positions: list[TenderPosition] | None = None,
) -> None:
    """Документы процедуры и их подтверждённые связи с лотами (п. 1).

    Если из документа извлечено требование, сопоставленное с позицией лота, это явная связь
    источника с лотом. Файл без такой связи не копируется во все сделки предположительно.
    """

    lots_by_document: dict[uuid.UUID, set[str]] = {}
    if is_multi_lot(db, tender) and requirements is not None and positions is not None:
        for requirement in requirements:
            if requirement.source_document_id is None:
                continue
            _, relation = requirement_position(requirement, positions)
            if relation.get("position_scope") == "position" and relation.get("lot_number"):
                lots_by_document.setdefault(requirement.source_document_id, set()).add(relation["lot_number"])
    for doc in db.scalars(
        select(TenderDocument).where(TenderDocument.tender_id == tender.id).order_by(TenderDocument.created_at)
    ):
        numbers = sorted(lots_by_document.get(doc.id, set()), key=int)
        sections["documents"].append(document_row(tender, doc, lot_numbers=numbers or None))


# Тип строки по виду требования к участнику (замечание Bitrix24 по сделке 2092, 03.12.2026):
# раньше все требования «к участнику» уходили `qualification`. Новый `type` портал принимает
# без изменений своей базы (раздел 95), строка обновляется по `section + type + key`.
PARTICIPANT_ROW_TYPES = {
    qualification_service.CLASS_QUALIFICATION: "qualification",
    qualification_service.CLASS_EVALUATION: "evaluation_criterion",
    qualification_service.CLASS_PARTICIPATION: "participation_condition",
    qualification_service.CLASS_INFORMATION: "participation_info",
}


def _participant_row(
    db: Session,
    requirement: Requirement,
    key: str,
    evidence: list[dict[str, Any]],
    company_cache: dict[str, Any],
) -> dict[str, Any]:
    """Строка требования к участнику: вид, обязательность, критичность, этап (раздел 152).

    Сверка с «Моей компанией» (раздел 113, пп. 9–13) — только там, где речь о самой компании:
    у квалификации и у оценочного критерия (дополнительный опыт приносит баллы). У условий
    участия и сведений о процедуре сверять нечего: «вправе направить представителя» — не
    требование к персоналу.
    """

    term = qualification_service.classify_term(requirement.text or "", requirement.criticality)
    data: dict[str, Any] = {"requirement": _clip(requirement.text), **term.data()}
    status = STATUS_EXTRACTED if evidence else STATUS_REVIEW
    if term.klass in (qualification_service.CLASS_QUALIFICATION, qualification_service.CLASS_EVALUATION):
        if "facts" not in company_cache:
            company_cache["facts"] = qualification_service.company_facts(db)
        assessed = qualification_service.assess(requirement.text or "", company_cache["facts"])
        assessed_data = assessed.data()
        if term.klass == qualification_service.CLASS_EVALUATION:
            # Нехватка по критерию — меньше баллов, а не отказ: «не хватает» не пишем.
            assessed_data.pop("missing", None)
            assessed_data["result"] = (
                "Баллы по данным «Моей компании» — сверить" if assessed.basis else "Подготовить подтверждения для баллов"
            )
            assessed_data.pop("deadline", None)
        else:
            if not (assessed.status in ("meets", "declaration") and evidence):
                status = STATUS_REVIEW
        data = {**data, **{k: v for k, v in assessed_data.items() if k not in data or not data[k]}}
    if term.klass == qualification_service.CLASS_INFORMATION:
        # Права и сведения о порядке не требуют действия — критичность у них не передаётся,
        # иначе «критическое» право направить представителя читается как условие допуска.
        criticality = None
    elif term.klass == qualification_service.CLASS_EVALUATION:
        criticality = None
    else:
        criticality = _CRITICALITY.get(requirement.criticality)
    data["criticality"] = criticality
    if term.klass == qualification_service.CLASS_PARTICIPATION and term.stage is None:
        data["stage"] = "Этап в документации не указан — проверить"
        status = STATUS_REVIEW
    return _row(
        key,
        PARTICIPANT_ROW_TYPES[term.klass],
        _requirement_title(requirement),
        data,
        evidence=evidence,
        updated_at=requirement.created_at,
        status=status,
    )



def build_sections(db: Session, tender: Tender) -> dict[str, list[dict[str, Any]]]:
    sections: dict[str, list[dict[str, Any]]] = {name: [] for name in SECTIONS}
    documents = _documents(db, tender)
    requirements = list(
        db.scalars(
            select(Requirement)
            .where(Requirement.tender_id == tender.id)
            .order_by(Requirement.created_at, Requirement.parameter_no)
        )
    )
    cells = _mirtek_cells(db, tender)
    lock = _brand_lock(db, tender, requirements)
    positions = tender_positions.list_positions(db, tender)

    # Замечания тендерного отдела 23.10.2026: менеджер смотрит сначала ключевые сведения и
    # причины несоответствия, а не сотню требований подряд. Сведения — блоком «Краткая
    # выжимка по ТЗ» (одна строка `technical_summary`), первым в разделе.
    summary_row = _summary_row(key_facts(db, tender, requirements, cells, lock))

    # ТЗ и номенклатура: требования к товару и работам — с выводом по МИРТЕК, по приоритету:
    # сначала то, по чему наш прибор не проходит, затем критичные. Общие нормы (паспорт,
    # методика поверки, условия поставки, типовые требования к участнику по закону) не
    # передаются, если только прибор по ним не проходит. Требования к участнику — квалификация
    # в «Подготовке заявки».
    requirement_rows: list[tuple[tuple[int, int, str], tuple[int, int, int], int, dict[str, Any]]] = []
    company_cache: dict[str, Any] = {}
    for index, requirement in enumerate(requirements):
        cell = cells.get(requirement.id)
        entry, model = cell if cell else (None, None)
        if is_generic_norm(requirement) and not (entry and entry.status == ComplianceStatus.NOT_MEETS.value):
            continue
        document = documents.get(requirement.source_document_id) if requirement.source_document_id else None
        evidence = _evidence(document, requirement.text)
        criticality = _CRITICALITY.get(requirement.criticality)
        key = _key("req", requirement.kind, requirement.position, requirement.normalized_text or requirement.text)
        if requirement.kind == RequirementKind.PARTICIPANT.value:
            sections["preparation"].append(
                _participant_row(db, requirement, key, evidence, company_cache)
            )
            continue
        # Портал 1.4.1 показывает параметр и требуемое значение раздельно (`required_value`);
        # формулировка ТЗ целиком — в цитате источника.
        subject, required = split_requirement(requirement)
        group, position = requirement_position(requirement, positions)
        row = _row(
            key,
            "requirement",
            _requirement_title(requirement),
            {
                **position,
                "requirement": _clip(subject),
                "required_value": _clip(required),
                "criticality": criticality,
                "equivalent_allowed": _equivalent_allowed(requirement),
                "manufacturer": requirement.vendor,
                "proposed_model": model,
                "result": _COMPLIANCE.get(entry.status) if entry else None,
                "actual_value": _clip(entry.explanation) if entry else None,
            },
            evidence=evidence,
            confidence=float(entry.confidence) if entry and entry.confidence is not None else None,
            updated_at=requirement.created_at,
            status=_ROW_STATUS.get(entry.status, STATUS_REVIEW) if entry else STATUS_REVIEW,
        )
        requirement_rows.append((group, priority(requirement, entry.status if entry else None), index, row))
    # Позиция за позицией (замечание специалиста Bitrix24, 11.11.2026): сначала общие для
    # всех позиций требования, затем по порядку спецификации, внутри позиции — по приоритету
    # (несоответствия, затем критичные). Причины несоответствия собраны и в выжимке выше.
    first_seen: dict[tuple[int, int, str], int] = {}
    for group, _, index, _ in requirement_rows:
        first_seen.setdefault(group, index)
    requirement_rows.sort(key=lambda item: (item[0][0], item[0][1], first_seen[item[0]], item[1], item[2]))

    score = db.scalar(
        select(AiProfileScore)
        .where(AiProfileScore.tender_id == tender.id, AiProfileScore.is_current.is_(True))
        .order_by(AiProfileScore.calculated_at.desc())
    )
    conclusion = (score.conclusion if score else None) or {}

    # Вывод по производителям: процент и вердикт матрицы плюс комментарий заключения ИИ.
    manufacturers = {item.id: item for item in db.scalars(select(Manufacturer))}
    notes_by_name = {
        (item.get("manufacturer") or "").lower(): item for item in conclusion.get("competitors") or []
    }
    wins = db.scalars(
        select(WinPercentage).where(
            WinPercentage.tender_id == tender.id, WinPercentage.is_current.is_(True)
        )
    ).all()
    competitor_rows: list[dict[str, Any]] = []
    for win in sorted(wins, key=lambda item: -float(item.percentage)):
        manufacturer = manufacturers.get(win.manufacturer_id)
        if manufacturer is None:
            continue
        name = manufacturer.brand_name or manufacturer.legal_name
        if manufacturer.is_mirtek:
            continue
        note = notes_by_name.get(name.lower())
        competitor_rows.append(
            _row(
                f"mfr-{manufacturer.id}",
                "manufacturer_match",
                name,
                {
                    "manufacturer": name,
                    "model": (note or {}).get("model"),
                    "match_percent": _number(win.percentage),
                    "result": _VERDICT.get(win.verdict or "", None),
                    "risk": _clip((note or {}).get("note")) or _clip(win.reason_summary),
                },
                # Модель и риск — из заключения ИИ, процент — из матрицы: время редакции — позднее
                # из двух. Было `win.calculated_at`, и пересчитанное 04.12 заключение ушло с временем
                # матрицы от 01.12 — портал отклонил 7 строк `ITEM_SOURCE_CONFLICT` (сделка 2092).
                updated_at=max(win.calculated_at, score.calculated_at) if note and score else win.calculated_at,
                status=_VERDICT_STATUS.get(win.verdict or "", STATUS_REVIEW),
            )
        )
    mirtek_win = next(
        (win for win in wins if manufacturers.get(win.manufacturer_id) and manufacturers[win.manufacturer_id].is_mirtek),
        None,
    )
    mirtek_rows: list[dict[str, Any]] = []
    for product in conclusion.get("our_products") or []:
        mirtek_rows.append(
            _row(
                f"mirtek-{product.get('product_id') or _key('m', product.get('model'))}",
                "mirtek_recommendation",
                product.get("model") or "Прибор МИРТЕК",
                {
                    "proposed_model": product.get("model"),
                    "match_percent": _number(mirtek_win.percentage) if mirtek_win else None,
                    "result": product.get("status_label"),
                    "action": _clip(product.get("note")),
                },
                updated_at=score.calculated_at if score else None,
                status=_PRODUCT_STATUS.get(product.get("status") or "", STATUS_REVIEW),
            )
        )
    if not conclusion.get("our_products") and mirtek_win is not None:
        mirtek_rows.append(
            _row(
                "mirtek-matrix",
                "mirtek_recommendation",
                "МИРТЕК по матрице соответствия",
                {
                    "match_percent": _number(mirtek_win.percentage),
                    "result": _VERDICT.get(mirtek_win.verdict or "", None),
                    "risk": _clip(mirtek_win.reason_summary),
                },
                updated_at=mirtek_win.calculated_at,
                status=_VERDICT_STATUS.get(mirtek_win.verdict or "", STATUS_REVIEW),
            )
        )

    # Порядок вкладки: выжимка, позиции закупки, наши приборы, требования по приоритету,
    # конкуренты.
    sections["technical_specification"] = (
        [summary_row] + position_rows(db, tender, positions) + mirtek_rows + [row for *_, row in requirement_rows] + competitor_rows
    )

    # Подготовка заявки: вывод ИИ об участии и шаги стратегии — как пункты чек-листа.
    if conclusion.get("fit_label"):
        sections["preparation"].append(
            _row(
                "ai-conclusion",
                "checklist",
                f"Вывод ИИ: {conclusion['fit_label']}",
                {
                    "result": _clip(conclusion.get("headline")),
                    "influence": _clip(conclusion.get("rationale")),
                },
                updated_at=score.calculated_at if score else None,
            )
        )
    strategy = conclusion.get("strategy") or {}
    for index, step in enumerate(strategy.get("steps") or [], start=1):
        sections["preparation"].append(
            _row(f"strategy-step-{index}", "checklist", f"Шаг {index}", {"action": _clip(step)})
        )
    from app.services import bitrix_extra_rows

    for risk in conclusion.get("risks") or []:
        contract = risk.get("category") in _CONTRACT_RISKS
        # п. 29 (раздел 115): риск из заключения ИИ — с цитатой документа, на которую он опирается
        # (условие договора, требование или фрагмент договора); не нашлась — «требует проверки».
        source = bitrix_extra_rows.risk_evidence(db, tender, risk.get("text"), requirements, documents)
        sections["contract" if contract else "preparation"].append(
            _row(
                _key("risk", risk.get("category"), risk.get("text")),
                "contract_risk" if contract else "checklist",
                f"Риск: {risk.get('category_label') or 'прочее'}",
                {
                    "risk": _clip(risk.get("text")),
                    "criticality": _SEVERITY.get(risk.get("severity") or ""),
                    "measure": _clip(risk.get("mitigation")),
                    "basis": None if source else "Подтверждающая цитата в документах не найдена",
                },
                evidence=_evidence(*source) if source else [],
                updated_at=score.calculated_at if score else None,
                status=STATUS_EXTRACTED if source else STATUS_REVIEW,
            )
        )

    # Условия из вкладки «Дополнительно»: договор, особые условия, требования к заявке.
    card = db.get(TenderCard, tender.id)
    extra = ((card.payload or {}).get("extra_sections") or {}) if card else {}
    extra_sections = extra.get("sections") or {}
    extra_at = None
    if extra.get("generated_at"):
        try:
            extra_at = datetime.fromisoformat(extra["generated_at"])
        except ValueError:
            extra_at = None
    # Структурные условия договора (раздел 95) заменяют короткие строки «Условия контракта»
    # вкладки «Дополнительно»: это те же сроки, оплата, санкции и обеспечение, только без
    # цитаты и полей — вместе они выглядели бы во вкладке «Договор» дублями.
    structured = _contract_condition_rows(db, tender, sections)
    for source_key, section, type_, field, title in (
        ("contract_terms", "contract", "contract_condition", "requirement", "Условие договора"),
        ("special_conditions", "contract", "obligation", "requirement", "Обязательство"),
        ("application_requirements", "preparation", "checklist", "document", "Состав заявки"),
    ):
        if source_key == "contract_terms" and structured:
            continue
        for number, text in enumerate(extra_sections.get(source_key) or [], start=1):
            # Наименование — короткая подпись с номером, а не сам текст: иначе в таблице
            # портала «Наименование» и «Требование» показывают одно и то же (06.11.2026).
            sections[section].append(
                _row(
                    _key(source_key, text),
                    type_,
                    f"{title} {number}",
                    {field: _clip(text)},
                    updated_at=extra_at,
                )
            )

    _pricing_rows(db, tender, sections)
    _delivery_rows(db, tender, sections)
    _document_rows(db, tender, sections, requirements=requirements, positions=positions)

    # Участники и цены: разбор протоколов (раздел 96); без него — прежний итог из
    # `tender_outcomes`, если его когда-нибудь заполнят вручную.
    if not protocol_rows(db, tender, sections):
        outcome = db.scalar(
            select(TenderOutcome)
            .where(TenderOutcome.tender_id == tender.id)
            .order_by(TenderOutcome.created_at.desc())
        )
        if outcome is not None and (outcome.winner_manufacturer_name or outcome.winner_price is not None):
            deviation = None
            if outcome.winner_price is not None and tender.price:
                deviation = round((float(outcome.winner_price) / float(tender.price) - 1) * 100, 2)
            sections["participants_prices"].append(
                _row(
                    "procedure-result",
                    "procedure_result",
                    "Итог процедуры",
                    {
                        "winner": outcome.winner_manufacturer_name,
                        "initial_price": _number(tender.price),
                        "final_price": _number(outcome.winner_price),
                        "deviation_percent": deviation,
                        "date": _iso(outcome.published_at),
                        "document": outcome.protocol_url,
                    },
                )
            )

    # ФАС: ТЗ под товарный знак конкурента без эквивалента — признак ограничения конкуренции,
    # с уверенностью, сравнением и проектом обоснования жалобы; плюс лоты, история заказчика,
    # запросы разъяснений, раунды цен и выводы по итогам (раздел 113, `bitrix_extra_rows`).
    from app.services import bitrix_extra_rows

    bitrix_extra_rows.extra_rows(db, tender, requirements, documents, cells, lock, sections)

    # Порядок строк внутри раздела — как собраны; общий предел портала — 5000 строк.
    total = 0
    for name in SECTIONS:
        # Портал отклоняет пакет целиком, если `type + key` в разделе повторяется (первая
        # выгрузка 20.10.2026, HTTP 400): модель извлечения иногда даёт два требования,
        # различающихся одним двоеточием, а ключ строится от нормализованного текста.
        # Повтор получает порядковый суффикс — порядок требований стабилен (по времени и номеру).
        seen: dict[tuple[str, str], int] = {}
        for row in sections[name]:
            marker = (row["type"], row["key"])
            seen[marker] = seen.get(marker, 0) + 1
            if seen[marker] > 1:
                row["key"] = f"{row['key']}-{seen[marker]}"
        rows = sections[name][: max(0, MAX_ITEMS - total)]
        for index, row in enumerate(rows, start=1):
            row["sort"] = index * 10
        sections[name] = rows
        total += len(rows)
    return sections


def _brand_lock(db: Session, tender: Tender, requirements: list[Requirement]) -> "BrandLock | None":
    """Эталон ТЗ по требованиям к товару: нужен и сигналу ФАС, и ключевым сведениям."""

    # Импорт здесь: модуль заключения тяжёлый (клиенты моделей), а нужен ему один детектор.
    from app.services.ai_conclusion_service import detect_brand_lock

    product = [item for item in requirements if item.kind == RequirementKind.PRODUCT.value]
    if not product:
        return None
    return detect_brand_lock(db, tender, product, list(db.scalars(select(Manufacturer))))


def position_key(item: TenderPosition) -> str:
    """Постоянный ключ строки `procurement_position` — по номеру лота и позиции, без номера —
    по наименованию: позиции пересоздаются при каждом разборе, и ключ от id завёл бы на
    портале дубли. На этот же ключ ссылаются строки требований (`position_key`)."""

    number = (item.position_no or "").strip()
    lot = re.sub(r"[^\w.-]+", "-", item.lot_number or "1").strip("-") or "1"
    row_no = re.sub(r"[^\w.-]+", "-", number).strip("-")
    if row_no:
        return f"procurement-position-lot-{lot}-row-{row_no}"
    return f"procurement-position-lot-{lot}-{_key('name', item.name)}"


def position_label(item: TenderPosition) -> str:
    number = (item.position_no or "").strip().rstrip(".")
    return f"{number}. {item.name}" if number else item.name


def position_rows(
    db: Session, tender: Tender, positions: list[TenderPosition] | None = None
) -> list[dict[str, Any]]:
    """Позиции закупки строками `procurement_position` (портал 1.4.1)."""

    rows = []
    for item in positions if positions is not None else tender_positions.list_positions(db, tender):
        number = (item.position_no or "").strip()
        quantity = _number(item.quantity) if item.quantity is not None else _clip(item.quantity_text, 100)
        rows.append(
            _row(
                position_key(item),
                "procurement_position",
                f"Позиция №{number}" if number else (_clip(item.name, 120) or "Позиция"),
                {
                    "position": number or None,
                    "name": _clip(item.name, 1000),
                    "unit": item.unit,
                    "quantity": quantity,
                    "lot_number": item.lot_number or "1",
                },
                evidence=_evidence(item.document_name, item.quote),
            )
        )
    return rows


def requirement_position(
    requirement: Requirement, positions: list[TenderPosition]
) -> tuple[tuple[int, int, str], dict[str, Any]]:
    """Позиция спецификации для строки требования (замечание специалиста Bitrix24, 11.11.2026):
    поля строки и ключ группы для сортировки «позиция за позицией».

    Подпись модели сводится к строке спецификации (`tender_positions.match_position`), и у
    всех требований одной позиции поле `position` пишется одинаково — как в спецификации.
    Пустая подпись — требование общее для всех позиций («Все позиции»; у требования к
    прибору при одной позиции — она сама). Подпись, которую не удалось свести, передаётся как
    есть и группируется сама с собой после позиций спецификации.

    Группу на портале задаёт `position_scope` (согласовано со специалистом Bitrix24
    11.11.2026): `position` — с `position_key` строки позиции, `all` — все позиции,
    `unknown` — позиция не определена. Текст `position` портал для группы не использует."""

    label = (requirement.position or "").strip()
    item = tender_positions.match_position(label, positions)
    if item is None and not label and requirement.kind == RequirementKind.PRODUCT.value and len(positions) == 1:
        item = positions[0]
    if item is not None:
        number = (item.position_no or "").strip().rstrip(".") or None
        group = (1, positions.index(item), "")
        return group, {
            "position_scope": "position",
            "position": _clip(position_label(item), 200),
            "position_no": number,
            "position_key": position_key(item),
            "lot_number": item.lot_number or "1",
        }
    if not label:
        return (0, 0, ""), {
            "position_scope": "all",
            "position": tender_positions.ALL_POSITIONS,
            "position_no": None,
            "position_key": None,
        }
    number, _ = tender_positions.split_number(label)
    return (2, 0, re.sub(r"\s+", " ", label.lower())), {
        "position_scope": "unknown",
        "position": _clip(label, 200),
        "position_no": number,
        "position_key": None,
    }


def _summary_row(facts: list[KeyFact]) -> dict[str, Any]:
    """Строка «Краткая выжимка по ТЗ» (`technical_summary`, портал 1.4.1): одна на сделку,
    ключ постоянный, имена полей `data` — как в документации портала. Статус «нужно
    проверить», если хоть одно сведение выведено по признакам или не найдено."""

    evidence = [
        item
        for fact in facts
        if fact.quote
        for item in _evidence(fact.document, f"{fact.title}: {fact.quote}")
    ]
    return _row(
        "technical-summary",
        "technical_summary",
        "Краткая выжимка по ТЗ",
        {fact.key: _clip(fact.text, lines=True) for fact in facts},
        evidence=evidence,
        status=STATUS_REVIEW if any(fact.review for fact in facts) else STATUS_EXTRACTED,
    )


def _brand_lock_signal(lock: "BrandLock | None", sections: dict[str, list]) -> None:
    if lock is None or lock.is_ours:
        return
    if lock.equivalent_allowed is not False and not lock.exclusive:
        return
    name = lock.manufacturer.brand_name or lock.manufacturer.legal_name
    reason = (
        "эквивалент прямо запрещён" if lock.equivalent_allowed is False else
        "требуется фирменное ПО или сервис производителя: " + ", ".join(lock.exclusive)
    )
    sections["fas"].append(
        _row(
            f"brand-lock-{lock.manufacturer.id}",
            "fas_signal",
            f"ТЗ под товарный знак {name}",
            {
                "requirement": "Модели: " + ", ".join(lock.models) if lock.models else None,
                "reason": f"ТЗ называет модели одного производителя, {reason}",
                "risk": "Возможное ограничение конкуренции",
                "question": "Допускается ли эквивалент указанной модели?",
            },
            evidence=_evidence(None, lock.clause),
            status=STATUS_REVIEW,
        )
    )


# --- пакет и отправка ----------------------------------------------------------------------------


def deal_owner(db: Session, tender: Tender) -> Tender:
    """Запись закупки, с которой заведена сделка Bitrix24 (02.12.2026, раздел 150).

    События находит любая запись группы (раздел 138 ставит под наблюдение и разобранных
    двойников), но портал сверяет `lookup` пакета с карточкой сделки: пакет от записи
    Тендерплана с адресом ЕИС на сделку, заведённую с ЭТП ГПБ, отклоняется
    `IDENTITY_SOURCE_MISMATCH: площадка не совпадает` (сделка 2018). Поэтому адресат и
    реквизиты пакета событий — всегда от этой записи. Сделки нет — сама запись."""

    subject = tender_twins.subject(db, tender)
    for item in dict.fromkeys((tender, subject, *tender_twins.twins(db, subject))):
        link = db.get(BitrixDealLink, item.id)
        if link and link.deal_id:
            return item
    return tender


def _deal_id(db: Session, tender: Tender) -> int:
    """Сделка закупки: выгружена с этой записи или с основной записи той же закупки."""

    for item in dict.fromkeys((tender, tender_twins.subject(db, tender))):
        link = db.get(BitrixDealLink, item.id)
        if link and link.deal_id:
            return int(link.deal_id)
    return 0


def _lot_sections(sections: dict[str, list[dict[str, Any]]], number: str) -> dict[str, list[dict[str, Any]]]:
    """Строки сделки лота: явная одиночная связь либо документ, связанный с несколькими лотами."""

    out = {}
    for name, rows in sections.items():
        mine = []
        for row in rows:
            data = row.get("data") or {}
            if str(data.get("lot_number") or "") == number:
                mine.append(row)
            elif number in [str(value) for value in data.get("lot_numbers") or []]:
                contextual = {**row, "data": {**data, "lot_number": number}}
                contextual["data"].pop("lot_numbers", None)
                mine.append(contextual)
        if mine:
            out[name] = mine
    return out


def snapshot_blockers(db: Session, tender: Tender) -> list[str]:
    """Почему полный снимок (`full_snapshot`) сейчас отправлять нельзя (19.12.2026, раздел 231).

    Полный снимок говорит порталу: строк, которых в пакете нет, больше нет — портал скрывает их
    как неактуальные. Если часть документов не скачалась или не разобралась, либо перечень файлов
    площадки не получен, строки из этих файлов пропадут из пакета, и портал примет временную
    недоступность за удаление заказчиком (вопрос Bitrix24 по сделке 2092). Тогда пакет уходит
    обычным обновлением (`full_snapshot = false`): строки обновляются, старые не скрываются, а
    у строк `documents` видно, какой файл не разобран (`analysis_status`)."""

    from app.models.tender_document import ParseStatus, TenderDocumentCheck

    subject = tender_twins.subject(db, tender)
    documents = list(db.scalars(select(TenderDocument).where(TenderDocument.tender_id == subject.id)))
    reasons: list[str] = []
    if not documents:
        reasons.append("документов закупки нет")
    for doc in documents:
        if doc.parse_status == ParseStatus.PENDING.value:
            reasons.append(f"файл «{doc.file_name}» ещё скачивается")
        elif doc.parse_status == ParseStatus.ERROR.value:
            reasons.append(f"файл «{doc.file_name}» не получен или не разобран")
    check = db.get(TenderDocumentCheck, subject.id)
    if check is not None and check.error:
        reasons.append(f"перечень файлов площадки не получен: {check.error[:200]}")
    return reasons


# Сколько прошлых принятых пакетов смотреть, чтобы узнать, что портал хранит по строке.
STAMP_HISTORY = 6


def _row_digest(row: dict[str, Any]) -> str:
    body = {key: value for key, value in row.items() if key not in ("source_updated_at", "sort")}
    return hashlib.sha1(json.dumps(body, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _rejected_refs(response_body: str | None) -> set[tuple[str, str, str]]:
    """Строки, которые портал не принял (`item_warnings` частичного приёма): у него осталось
    прежнее значение, а не наше."""

    try:
        answer = json.loads(response_body or "")
    except ValueError:
        return set()
    result = answer.get("result") if isinstance(answer, dict) else None
    warnings = (result or {}).get("item_warnings") if isinstance(result, dict) else None
    return {
        (str(item.get("section") or ""), str(item.get("type") or ""), str(item.get("key") or ""))
        for item in warnings or []
        if isinstance(item, dict)
    }


def _sent_rows(
    db: Session, tender: Tender, lot_number: str | None
) -> tuple[dict[tuple[str, str, str], tuple[str, str]], set[tuple[str, str, str]]]:
    """Что портал хранит по каждой строке: отпечаток содержимого и время редакции из последнего
    принятого пакета, где строка была и не была отклонена. Время без `source_updated_at` —
    время формирования того пакета. Второе значение — строки, которые портал отклонял: если
    принятой копии не нашлось, их прежнее время заведомо занято другим содержимым."""

    ids = [tender.id, *(item.id for item in tender_twins.twins(db, tender))]
    records = db.scalars(
        select(BitrixAiRequest)
        .where(BitrixAiRequest.tender_id.in_(ids), BitrixAiRequest.accepted.is_(True))
        .order_by(BitrixAiRequest.created_at.desc())
        .limit(STAMP_HISTORY * 4)
    ).all()
    out: dict[tuple[str, str, str], tuple[str, str]] = {}
    refused: set[tuple[str, str, str]] = set()
    used = 0
    for record in records:
        try:
            body = json.loads(record.body)
        except ValueError:
            continue
        sections = body.get("sections") if isinstance(body, dict) else None
        if not sections:
            continue  # пакет событий
        is_lot = (body.get("deal_fields") or {}).get("record_type") == "LOT"
        if (lot_number is not None) != is_lot or (is_lot and (body.get("lookup") or {}).get("lot_number") != lot_number):
            continue
        rejected = _rejected_refs(record.response_body)
        refused |= rejected
        generated = body.get("generated_at") or _iso(record.created_at)
        for section, rows in sections.items():
            for row in rows or []:
                ref = (section, str(row.get("type")), str(row.get("key")))
                if ref in out or ref in rejected:
                    continue
                out[ref] = (_row_digest(row), row.get("source_updated_at") or generated)
        used += 1
        if used >= STAMP_HISTORY:
            break
    return out, refused


def _moment(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def stamp_rows(
    db: Session, tender: Tender, sections: dict[str, list[dict[str, Any]]], *, lot_number: str | None, now: datetime
) -> None:
    """Время редакции строки (`source_updated_at`) согласовано с тем, что портал уже хранит
    (19.12.2026, раздел 231).

    Портал отклоняет строку, если при том же времени редакции пришло другое содержимое
    (`ITEM_SOURCE_CONFLICT`). Время бралось из источника строки, а содержимое собирается и из
    других данных: у производителей — модель и риск из заключения ИИ, у требований — вердикт
    матрицы, у условий договора времени не было вовсе (сделка 2092, 17.12.2026: 7 строк из 525 не
    приняты). Правило: содержимое не изменилось — время то же, что портал уже получил; изменилось —
    время источника, если оно позже прежнего, иначе время сборки пакета; новая строка — время
    источника или время сборки. Прошлое содержимое — из принятых пакетов (`bitrix_ai_requests`),
    отклонённые строки пропускаются: у портала по ним осталось прежнее."""

    sent, refused = _sent_rows(db, tender, lot_number)
    built = _iso(now)
    for section, rows in sections.items():
        for row in rows:
            ref = (section, str(row.get("type")), str(row.get("key")))
            source = row.get("source_updated_at")
            previous = sent.get(ref)
            if previous is None:
                stamp = built if ref in refused else (source or built)
            elif previous[0] == _row_digest(row):
                stamp = previous[1]
            else:
                before, own = _moment(previous[1]), _moment(source)
                stamp = source if own is not None and before is not None and own > before else built
            row["source_updated_at"] = stamp


def build_payload(
    db: Session,
    tender: Tender,
    *,
    full_snapshot: bool = False,
    request_id: str | None = None,
    lot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # Разбор закупки — требования, матрица, документы, условия поставки, заключение ИИ —
    # хранится у основной записи (tender_twins, 29.09.2026), а в Bitrix24 выгружают ту запись,
    # которую открыл пользователь (ЕИС, площадка или Госплан). Пакет собирался по самой записи,
    # и у 32616544947 (10.11.2026) в сделку ушли поля и пустая выжимка — без разбора ИИ и без
    # документов. Теперь данные берутся у основной записи; журнал запросов и связь со сделкой —
    # по-прежнему у записи, с которой выгружали.
    deal_id = _deal_id(db, tender) if lot is None else 0  # сделку лота ищет портал по lookup
    tender = tender_twins.subject(db, tender)
    sections = build_sections(db, tender)
    if lot is not None:
        sections = _lot_sections(sections, lot["lot_number"])
    now = datetime.now(timezone.utc)
    stamp_rows(db, tender, sections, lot_number=lot["lot_number"] if lot is not None else None, now=now)
    digest = hashlib.sha1(
        json.dumps(sections, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:8]
    payload = {
        "schema_version": SCHEMA_VERSION,
        "request_id": request_id or f"sova-{uuid.uuid4()}",
        "deal_id": deal_id,
        # Новая версия анализа на каждую отправку: портал ведёт по ней историю строк.
        "analysis_id": f"sova-{tender.id.hex[:12]}-{now:%Y%m%dT%H%M%SZ}-{digest}-{uuid.uuid4().hex[:6]}",
        "generated_at": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        # Полный снимок — только при полном комплекте документов (`snapshot_blockers`): иначе
        # строки из недокачанного файла портал скрыл бы как удалённые заказчиком.
        "full_snapshot": bool(full_snapshot) and lot is None and not snapshot_blockers(db, tender),
        "lookup": build_lookup(db, tender, lot),
        "deal_fields": build_deal_fields(db, tender, lot),
        "sections": sections,
    }
    # После победы цена — договорная, НМЦК-блок не отправляем (как и `amount` в событиях).
    if _result_status(db, tender) != "WIN":
        pricing = build_pricing(tender, lot)
        if pricing:
            payload["pricing"] = pricing
    return payload


def serialize(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def sign(secret: str, timestamp: str, request_id: str, body: bytes) -> str:
    message = timestamp.encode("utf-8") + b"." + request_id.encode("utf-8") + b"." + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def items_count(payload: dict[str, Any]) -> int:
    return sum(len(rows) for rows in (payload.get("sections") or {}).values())


def resolve_tender(db: Session, ref: str) -> Tender:
    """Тендер по id или по номеру закупки — администратор вводит то, что видит в списке."""

    ref = (ref or "").strip()
    try:
        tender = db.get(Tender, uuid.UUID(ref))
    except ValueError:
        tender = db.scalar(
            select(Tender)
            .where((Tender.external_id == ref) | (Tender.registry_number == ref))
            .order_by(Tender.created_at.desc())
        )
    if tender is None:
        raise LookupError(f"Тендер «{ref}» не найден")
    return tender


def preview(db: Session, tender: Tender, *, full_snapshot: bool = False) -> dict[str, Any]:
    payload = build_payload(db, tender, full_snapshot=full_snapshot)
    return {
        "tender_id": str(tender.id),
        "payload": payload,
        "items_count": items_count(payload),
        "size_bytes": len(serialize(payload)),
    }


def _post(settings: Bitrix24Settings, record: BitrixAiRequest, transport: httpx.BaseTransport | None) -> None:
    secret = _secret(settings)
    if not settings.ai_receiver_url or not secret:
        raise BitrixAiNotConfiguredError(
            "Обработчик Bitrix24 не настроен: укажите адрес receive.php и секрет в «Приложения → Bitrix24»."
        )
    body = record.body.encode("utf-8")
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "X-Tender-AI-Timestamp": timestamp,
        "X-Tender-AI-Request-Id": record.request_id,
        "X-Tender-AI-Signature": sign(secret, timestamp, record.request_id, body),
    }
    record.attempts = (record.attempts or 0) + 1
    record.sent_at = datetime.now(timezone.utc)
    try:
        with httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport) as client:
            response = client.post(settings.ai_receiver_url, content=body, headers=headers)
    except httpx.TimeoutException:
        record.http_status = None
        record.error = f"Портал не ответил за {TIMEOUT_SECONDS:.0f} с — пакет можно повторить."
        return
    except httpx.HTTPError as exc:
        record.http_status = None
        record.error = f"Не удалось связаться с порталом: {type(exc).__name__} — пакет можно повторить."
        return

    record.http_status = response.status_code
    record.response_body = response.text[:20000]
    try:
        answer = response.json()
    except ValueError:
        answer = None
    result = (answer or {}).get("result") if isinstance(answer, dict) else None
    if response.status_code in (200, 202) and isinstance(answer, dict) and answer.get("ok"):
        result = result or {}
        record.accepted = True
        record.duplicate = bool(result.get("duplicate"))
        record.deal_id = int(result["deal_id"]) if result.get("deal_id") else None
        record.deal_created = result.get("deal_created")
        record.error = None
        return
    record.accepted = False
    record.error = _describe(response.status_code, answer)


_HTTP_HINTS = {
    400: "ошибка структуры JSON, даты, значения или идентификатора",
    401: "не приняты подпись, заголовки или время запроса — сверьте секрет и часы сервера",
    403: "сделка не относится к тестовой тендерной воронке",
    404: "сделка не найдена",
    409: "конфликт: повтор запроса с другим телом, другая компания у сделки или блокировка создания",
    413: "пакет больше 5 МБ",
    422: "недостаточно данных для поиска или создания сделки либо компании",
    500: "внутренняя ошибка портала — пакет можно повторить",
    503: "на портале не задан секрет интеграции",
}


def _describe(status_code: int, answer: Any) -> str:
    detail = ""
    if isinstance(answer, dict):
        error = answer.get("error")
        if isinstance(error, dict):
            detail = str(error.get("message") or error.get("code") or "")
        elif error:
            detail = str(error)
        detail = detail or str(answer.get("message") or "")
    hint = _HTTP_HINTS.get(status_code, "портал не принял пакет")
    return f"HTTP {status_code}: {hint}" + (f". Ответ портала: {detail}" if detail else "")


def _finish(
    db: Session, tender: Tender, record: BitrixAiRequest, actor: User, *, note: str | None = None, lot: bool = False
) -> dict[str, Any]:
    # Сделка лота не подменяет связь закупки: `bitrix_deal_links` держит сделку общей карточки.
    if record.accepted and record.deal_id and not lot:
        link = db.get(BitrixDealLink, tender.id) or BitrixDealLink(tender_id=tender.id)
        link.deal_id = record.deal_id
        link.pushed_at = record.sent_at
        link.pushed_by_id = actor.id
        link.last_error = None
        db.merge(link)
        from app.services.bitrix_deal_service import _start_tracking

        _start_tracking(db, tender, actor)
    partial = partial_acceptance(record)
    if partial["partial"]:
        listed = "; ".join(f"{item['title']} ({item['code'] or 'без кода'})" for item in partial["rejected_items"][:10])
        note = "; ".join(filter(None, [
            note,
            f"портал принял {partial['items_accepted']} из {partial['items_received']} строк, не принял: {listed or 'без списка'}",
        ]))
    log_action(
        db,
        component="integrations",
        action="push_bitrix24_ai_package",
        result="success" if record.accepted else "error",
        level=LogLevel.INFO if record.accepted and not partial["partial"] else LogLevel.WARNING,
        details=(
            f"Тендер {tender.external_id}: request_id {record.request_id}, "
            + (
                f"сделка {record.deal_id}{' создана' if record.deal_created else ''}, строк {record.items_count}"
                + (" (повтор, уже был принят)" if record.duplicate else "")
                if record.accepted
                else record.error or "ошибка"
            )
            + (f" ({note})" if note else "")
        ),
        user_id=actor.id,
    )
    db.commit()
    db.refresh(record)
    return request_out(db, record)


def send(
    db: Session,
    tender: Tender,
    *,
    actor: User,
    full_snapshot: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    settings = _settings(db)
    if not settings.ai_push_enabled:
        raise BitrixAiPushDisabledError(
            "Отправка пакетов в Bitrix24 выключена. Включите её в «Приложения → Bitrix24» после "
            "проверки адреса и секрета."
        )
    payload = build_payload(db, tender, full_snapshot=full_snapshot)
    if full_snapshot and not payload["full_snapshot"]:
        log_action(
            db,
            component="integrations",
            action="push_bitrix24_ai_package",
            result="success",
            level=LogLevel.WARNING,
            details=(
                f"Тендер {tender.external_id}: полный снимок не отправлен — "
                + "; ".join(snapshot_blockers(db, tender))[:1500]
                + ". Пакет уходит обновлением строк (full_snapshot = false)."
            ),
            user_id=actor.id,
        )
    result = _send_package(db, tender, settings, payload, actor, transport)
    if result.get("accepted") and any(item["code"] == "ITEM_SOURCE_CONFLICT" for item in result.get("rejected_items") or []):
        # Портал не взял строки, у которых при том же времени редакции другое содержимое. Новый
        # пакет соберётся с учётом этого отказа (`stamp_rows` пропускает отклонённые строки), и
        # они уйдут с более поздним временем — один повтор сразу, без участия человека.
        payload = build_payload(db, tender, full_snapshot=full_snapshot)
        result = _send_package(db, tender, settings, payload, actor, transport)
    # Несколько лотов: после общей карточки — по сделке на каждый лот. Сбой лота не отменяет
    # принятую карточку; ошибка видна в журнале запросов.
    if result.get("accepted") and is_multi_lot(db, tender):
        for lot in procedure_lots(db, tender):
            lot_payload = build_payload(db, tender, lot=lot)
            lot_record = _record(tender, lot_payload, actor)
            db.add(lot_record)
            _post(settings, lot_record, transport)
            _finish(db, tender, lot_record, actor, note=f"лот {lot['lot_number']}", lot=True)
    return result


def _send_package(
    db: Session,
    tender: Tender,
    settings: Bitrix24Settings,
    payload: dict[str, Any],
    actor: User,
    transport: httpx.BaseTransport | None,
) -> dict[str, Any]:
    record = _record(tender, payload, actor)
    db.add(record)
    _post(settings, record, transport)

    # Запасные пакеты при HTTP 500 (замечания 09.11.2026). Портал отвечает «Внутренняя ошибка
    # обработки» на часть закупок, а пакеты из одной выжимки («строк 1») принимает. Первая
    # гипотеза — строки 1.7.0 (условия поставки, документы процедуры) — подтвердилась не
    # везде: 32616549050 упал в 10:14 ещё до разбора, а 32616544947 после обновления сервера
    # падал без второй записи в журнале, то есть строк 1.7.0 в его пакете не было. Поэтому
    # ступени: сначала без строк 1.7.0, затем минимальный пакет — поля сделки и выжимка.
    # Каждая ступень — новый запрос (повтор теми же байтами 500 не лечит); отклонённые
    # запросы остаются в истории, их request_id передают администратору портала.
    original = record
    if not record.accepted and record.http_status == 500 and _has_new_rows(payload):
        _finish(db, tender, record, actor)
        reduced = _without_new_rows(payload)
        record = _record(tender, reduced, actor)
        db.add(record)
        _post(settings, record, transport)
        if record.accepted or record.http_status != 500 or items_count(reduced) <= items_count(
            _minimal(payload)
        ):
            return _finish(
                db,
                tender,
                record,
                actor,
                note=(
                    f"без условий поставки и документов процедуры: на полный пакет {original.request_id} "
                    "портал ответил HTTP 500"
                    + (" — без них пакет принят" if record.accepted else " — и без них тоже не принят")
                ),
            )

    minimal = _minimal(payload)
    if record.accepted or record.http_status != 500 or items_count(payload) <= items_count(minimal):
        if not record.accepted and record.http_status == 500:
            record.error = _minimal_failed_text(db, tender, record)
        return _finish(db, tender, record, actor)

    _finish(db, tender, record, actor)
    fallback = _record(tender, minimal, actor)
    db.add(fallback)
    _post(settings, fallback, transport)
    if not fallback.accepted and fallback.http_status == 500:
        fallback.error = _minimal_failed_text(db, tender, fallback)
    return _finish(
        db,
        tender,
        fallback,
        actor,
        note=(
            f"минимальный пакет (поля сделки и выжимка, строк {fallback.items_count} из "
            f"{original.items_count}): на полный пакет {original.request_id} портал ответил HTTP 500"
            + (
                " — минимальный принят, подробные строки передайте администратору портала"
                if fallback.accepted
                else " — и минимальный не принят"
            )
        ),
    )


def _minimal(payload: dict[str, Any]) -> dict[str, Any]:
    """Самый простой пакет, который портал принимает: поля сделки и одна строка «Краткая
    выжимка по ТЗ» — как у закупок без разбора («строк 1»). Остальные разделы не передаются:
    отсутствующий раздел портал не трогает. `full_snapshot` снят, чтобы на уже созданной
    сделке не скрылись строки прошлых выгрузок."""

    summary = [
        row
        for row in (payload.get("sections") or {}).get("technical_specification", [])
        if row.get("type") == "technical_summary"
    ]
    return {
        **payload,
        "request_id": f"sova-{uuid.uuid4()}",
        "analysis_id": f"{payload['analysis_id']}-m{uuid.uuid4().hex[:4]}",
        "full_snapshot": False,
        "sections": {"technical_specification": summary} if summary else {},
    }


def _minimal_failed_text(db: Session, tender: Tender, record: BitrixAiRequest) -> str:
    """Минимальный пакет тоже не принят — значит, портал падает не на строках анализа, а на
    поиске или создании сделки и компании. Это и пишем: тогда понятно, что чинить на портале,
    а не в пакете."""

    inn = customer_inn(db, tender)
    return (
        f"{record.error or 'HTTP 500'}. Портал не принял даже минимальный пакет (поля сделки и "
        "выжимка) — сбой на стороне Bitrix24 при поиске или создании сделки/компании "
        f"(номер процедуры {procedure_number(tender)}, ИНН заказчика {inn or 'не найден'}). "
        f"request_id для администратора портала: {record.request_id}"
    )


def _record(tender: Tender, payload: dict[str, Any], actor: User) -> BitrixAiRequest:
    body = serialize(payload)
    if len(body) > MAX_BODY_BYTES:
        raise BitrixAiError(f"Пакет {len(body) // 1024} КБ больше предела портала 5 МБ.")
    return BitrixAiRequest(
        tender_id=tender.id,
        request_id=payload["request_id"],
        analysis_id=payload["analysis_id"],
        deal_id_sent=payload["deal_id"],
        full_snapshot=payload["full_snapshot"],
        items_count=items_count(payload),
        body=body.decode("utf-8"),
        sent_by_id=actor.id,
    )


# Типы строк, появившиеся в приложении портала 1.7.0 (раздел 85 ARCHITECTURE.md).
NEW_ROW_TYPES = {
    "supply_model",
    "delivery_point",
    "delivery_schedule",
    "delivery_request_terms",
    "procurement_document",
}


def _has_new_rows(payload: dict[str, Any]) -> bool:
    return any(
        row.get("type") in NEW_ROW_TYPES for rows in (payload.get("sections") or {}).values() for row in rows
    )


def _without_new_rows(payload: dict[str, Any]) -> dict[str, Any]:
    """Тот же анализ без строк 1.7.0 — новым запросом (`request_id`/`analysis_id` новые:
    повтор старого `request_id` с другим телом портал отклонил бы как конфликт). Раздел
    `documents` убирается целиком: отсутствующий раздел портал не трогает даже при
    `full_snapshot`, а пустой при полном снимке очистил бы."""

    sections = {
        name: [row for row in rows if row.get("type") not in NEW_ROW_TYPES]
        for name, rows in payload["sections"].items()
        if name != "documents"
    }
    return {
        **payload,
        "request_id": f"sova-{uuid.uuid4()}",
        "analysis_id": f"{payload['analysis_id']}-r{uuid.uuid4().hex[:4]}",
        "sections": sections,
    }


def retry(
    db: Session, request_pk: uuid.UUID, *, actor: User, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    """Повтор тем же `request_id` и теми же байтами — только для технически не принятого
    запроса (нет ответа или 5xx). Ошибку данных (4xx) повтор не исправит: нужен новый пакет."""

    record = db.get(BitrixAiRequest, request_pk)
    if record is None:
        raise LookupError("Запрос не найден")
    if record.accepted:
        raise BitrixAiError("Этот пакет уже принят порталом — повторять незачем.")
    if record.http_status is not None and record.http_status < 500:
        raise BitrixAiError(
            f"Портал отклонил пакет (HTTP {record.http_status}) — повтор того же тела не поможет, "
            "отправьте новый пакет."
        )
    settings = _settings(db)
    if not settings.ai_push_enabled:
        raise BitrixAiPushDisabledError("Отправка пакетов в Bitrix24 выключена.")
    tender = db.get(Tender, record.tender_id)
    _post(settings, record, transport)
    return _finish(db, tender, record, actor)


def request_out(db: Session, record: BitrixAiRequest) -> dict[str, Any]:
    tender = db.get(Tender, record.tender_id)
    settings = db.get(Bitrix24Settings, _SINGLETON_ID)
    portal = None
    if settings and settings.ai_receiver_url:
        match = re.match(r"^(https://[^/]+)", settings.ai_receiver_url)
        portal = match.group(1) if match else None
    return {
        "id": str(record.id),
        "tender_id": str(record.tender_id),
        "tender_number": tender.external_id if tender else None,
        "tender_title": tender.title if tender else None,
        "request_id": record.request_id,
        "analysis_id": record.analysis_id,
        "deal_id_sent": record.deal_id_sent,
        "full_snapshot": record.full_snapshot,
        "items_count": record.items_count,
        "http_status": record.http_status,
        "response_body": record.response_body,
        "accepted": record.accepted,
        "duplicate": record.duplicate,
        "deal_id": record.deal_id,
        "deal_created": record.deal_created,
        "deal_url": f"{portal}/crm/deal/details/{record.deal_id}/" if portal and record.deal_id else None,
        "error": record.error,
        "attempts": record.attempts,
        "retryable": not record.accepted and (record.http_status is None or record.http_status >= 500),
        "sent_at": record.sent_at,
        **partial_acceptance(record),
    }


_ITEM_CODES = {
    "ITEM_SOURCE_CONFLICT": "при том же времени редакции портал хранит другое содержимое",
}


def partial_acceptance(record: BitrixAiRequest) -> dict[str, Any]:
    """Частичный приём пакета (19.12.2026, раздел 231): портал ответил `accepted`, но часть строк
    не взял (`partial_acceptance`, `items_accepted`, `item_warnings`). Раньше СОВА считала такую
    отправку полностью успешной, и семь отклонённых строк сделки 2092 нигде не были видны."""

    try:
        answer = json.loads(record.response_body or "")
    except ValueError:
        answer = None
    result = answer.get("result") if isinstance(answer, dict) else None
    if not record.accepted or not isinstance(result, dict) or not result.get("partial_acceptance"):
        return {"partial": False, "items_received": None, "items_accepted": None, "rejected_items": []}
    titles: dict[tuple[str, str, str], str] = {}
    try:
        body = json.loads(record.body)
        for section, rows in (body.get("sections") or {}).items():
            for row in rows or []:
                titles[(section, str(row.get("type")), str(row.get("key")))] = row.get("title") or ""
    except (ValueError, AttributeError):
        pass
    rejected = []
    for item in result.get("item_warnings") or []:
        if not isinstance(item, dict):
            continue
        ref = (str(item.get("section") or ""), str(item.get("type") or ""), str(item.get("key") or ""))
        code = str(item.get("code") or "")
        rejected.append({
            "section": ref[0],
            "type": ref[1],
            "key": ref[2],
            "title": titles.get(ref) or ref[2],
            "code": code,
            "reason": _ITEM_CODES.get(code, code or "причина не указана"),
        })
    return {
        "partial": True,
        "items_received": result.get("items_received"),
        "items_accepted": result.get("items_accepted"),
        "rejected_items": rejected,
    }


def list_requests(db: Session, *, limit: int = 30) -> list[dict[str, Any]]:
    records = db.scalars(
        select(BitrixAiRequest)
        .order_by(BitrixAiRequest.sent_at.desc().nullslast(), BitrixAiRequest.created_at.desc())
        .limit(limit)
    ).all()
    return [request_out(db, record) for record in records]


# --- кнопка «Загрузить в Битрикс» на странице тендера (20.10.2026) -------------------------------

# Выгружается проверенная закупка: человек взял её в работу («На проверке») или дальше.
# «Новая» — ещё никто не смотрел, «Отклонён» — работы по ней не будет; сделка в воронке
# под такую закупку только засоряла бы канбан менеджеров.
ELIGIBLE_STAGES = {
    TenderStage.UNDER_REVIEW.value,
    TenderStage.APPLICATION_SUBMITTED.value,
    TenderStage.WON.value,
    TenderStage.LOST.value,
}


def _not_eligible_reason(
    tender: Tender, *, db: Session | None = None, user: User | None = None
) -> str | None:
    # Менеджер (раздел 197) этапы не двигает, поэтому для него условие другое: закупка
    # разобрана ИИ — пустую и неразобранную в Bitrix24 не выгружаем.
    if user is not None and db is not None and user.role == UserRole.MANAGER.value:
        if tender.stage == TenderStage.REJECTED.value:
            return "Закупка отклонена — в Bitrix24 её не выгружаем."
        from app.services import ai_profile_service, tender_twins

        if ai_profile_service.get_current(db, tender_twins.subject(db, tender).id) is None:
            return "Сначала разберите закупку ИИ — неразобранную в Bitrix24 не выгружаем."
        return None
    if tender.stage in ELIGIBLE_STAGES:
        return None
    if tender.stage == TenderStage.REJECTED.value:
        return "Закупка отклонена — в Bitrix24 её не выгружаем."
    return "Сначала проверьте закупку: переведите её на этап «На проверке»."


def tender_state(db: Session, tender: Tender, user: User | None = None) -> dict[str, Any]:
    """Что показывать у кнопки: можно ли выгрузить, куда уже выгружено, чем кончилась
    последняя попытка."""

    settings = _settings(db)
    last = db.scalar(
        select(BitrixAiRequest)
        .where(BitrixAiRequest.tender_id == tender.id)
        .order_by(BitrixAiRequest.sent_at.desc().nullslast(), BitrixAiRequest.created_at.desc())
    )
    last_out = request_out(db, last) if last else None
    deal_id = _deal_id(db, tender) or None
    portal = None
    if settings.ai_receiver_url:
        match = re.match(r"^(https://[^/]+)", settings.ai_receiver_url)
        portal = match.group(1) if match else None
    reason = _not_eligible_reason(tender, db=db, user=user)
    if reason is None and not (settings.ai_receiver_url and settings.ai_secret_encrypted):
        reason = "Bitrix24 не подключён — обратитесь к администратору."
    elif reason is None and not settings.ai_push_enabled:
        # Название флажка и путь к нему (24.10.2026): «выключена администратором» читали как
        # поломку — Bitrix24 на странице выглядит подключённым, а снят лишь флажок отправки.
        reason = (
            "Отправка в Bitrix24 выключена: не стоит флажок «Отправлять пакеты анализа»."
        )
    return {
        "can_upload": reason is None,
        "reason": reason,
        "deal_id": deal_id,
        "deal_url": f"{portal}/crm/deal/details/{deal_id}/" if portal and deal_id else None,
        "last_request": last_out,
    }


def upload_from_card(
    db: Session, tender: Tender, *, actor: User, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    reason = _not_eligible_reason(tender, db=db, user=actor)
    if reason:
        raise BitrixAiError(reason)
    # Полный снимок (23.10.2026): пакет содержит весь анализ, и строки прошлых выгрузок,
    # которых в нём больше нет (общие нормы, пересозданные требования), портал скрывает как
    # неактуальные, а не держит рядом с новыми. Решения сотрудников портал хранит отдельно —
    # их снимок не трогает (`docs/AI_API.md` 1.4.1).
    send(db, tender, actor=actor, transport=transport, full_snapshot=True)
    return tender_state(db, tender, actor)
