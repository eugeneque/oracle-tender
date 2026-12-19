"""Отслеживание изменений по закупкам (05.11.2026, раздел 84 ARCHITECTURE.md).

Bitrix24 принимает изменения по тендерам в «Журнале событий». Чтобы передать «было → стало»,
по каждой закупке под наблюдением хранится слепок прошлой проверки (`tender_monitors.snapshot`);
проверка заново снимает данные с площадки и из карточки ЕИС, строит новый слепок и сравнивает.

Что сравнивается: срок окончания подачи; даты аукциона, переторжки и подведения итогов (из
карточки ЕИС, с поясом); НМЦК; статус; условия обеспечения (поля карточки); состав документов
(новый файл, новая редакция, протокол, разъяснение, договор, ТЗ).

Первая проверка событий не создаёт: она снимает исходный слепок (в документе Bitrix24 —
«при первичной загрузке изменение не выдумывать»).

С 12.11.2026 (раздел 100) под наблюдение сама встаёт каждая закупка, выгруженная в Bitrix24,
а с 30.11.2026 — и каждая разобранная. Найденные изменения уходят письмом, важные для оценки
помечают разбор неактуальным, а новая документация и цена ставят повторный разбор с полной
выгрузкой (разделы 118, 124).

С 01.12.2026 (раздел 143) закупка, поставленная под наблюдение человеком, проверяется раз в
6 часов, а закрытие закупки (завершена/отменена) останавливает любое наблюдение — событие об
этом остаётся в журнале.

События отдельных лотов маршрутизируются на сделки лотов (раздел 117). Документ, заменённый
по тому же адресу без изменения карточки ЕИС, по-прежнему не замечается; статус приостановки
берётся из официального этапа и журнала ЕИС, а не из общего статуса коммерческой площадки.
"""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from loguru import logger
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.adapters.http_utils import BrowserCheckError
from app.adapters.registry import get_adapter
from app.models.log import LogLevel
from app.models.tender import Tender
from app.models.tender_card import TenderCard
from app.models.tender_document import DocumentClass
from app.models.bitrix_deal import BitrixDealLink
from app.models.tender_event import EventDelivery, TenderEvent, TenderEventView, TenderMonitor
from app.models.user import User
from app.services import document_service, eis_card_dates, eis_card_tables, tender_card_service, tender_positions
from app.services.audit import log_action

# Коды событий — по документации Bitrix24 «События СОВА и Bitrix24» (редакция 2026-11-05,
# приложение 1.7.0, schema_version 2): 16 кодов с русскими подписями и два новых для даты итогов
# и общего статуса процедуры. Значение — согласован ли код: событие с несогласованным кодом
# записывается как `held` и не отправляется. Сейчас согласованы все, которые мы формируем.
# Не заменять близкими по смыслу названиями из других документов: у портала именно
# `APPLICATION_END_CHANGED` и `AUCTION_DATE_CHANGED`, а не `DEADLINE_CHANGED`/`AUCTION_CHANGED`.
EVENT_TYPES: dict[str, bool] = {
    "APPLICATION_END_CHANGED": True,
    "AUCTION_DATE_CHANGED": True,
    "REBID_DATE_CHANGED": True,
    "DOCUMENT_ADDED": True,
    "DOCUMENT_REPLACED": True,
    "DOCUMENT_REMOVED": True,
    "TECHNICAL_REQUIREMENT_CHANGED": True,
    "CONTRACT_CHANGED": True,
    # Заключение договора — отдельно от изменения его условий (Bitrix24, 02.12.2026, раздел 151).
    "CONTRACT_CONCLUDED": True,
    "AMOUNT_CHANGED": True,
    "SECURITY_CHANGED": True,
    "CLARIFICATION_PUBLISHED": True,
    "PROCEDURE_SUSPENDED": True,
    "PROCEDURE_RESUMED": True,
    "PROCEDURE_CANCELLED": True,
    "PROTOCOL_PUBLISHED": True,
    "RESULT_CHANGED": True,
    "RESULT_DATE_CHANGED": True,
    "PROCEDURE_STATUS_CHANGED": True,
}

_STATUS_LABELS = {
    "collecting_bids": "приём заявок",
    "evaluation": "рассмотрение заявок",
    "completed": "завершена",
    "cancelled": "отменена",
}

# Изменения, после которых разбор ИИ может оказаться неверным (раздел 100): требования, цена,
# обеспечение, проект договора, разъяснения — то, из чего складываются матрица соответствия
# и оценка. Сроки, даты аукциона, статус и протоколы на оценку соответствия не влияют: о них
# сообщает журнал событий, а разбор остаётся актуальным.
ANALYSIS_AFFECTING_EVENTS = frozenset(
    {
        "AMOUNT_CHANGED",
        "SECURITY_CHANGED",
        "DOCUMENT_ADDED",
        "DOCUMENT_REPLACED",
        "TECHNICAL_REQUIREMENT_CHANGED",
        "CONTRACT_CHANGED",
        "CLARIFICATION_PUBLISHED",
    }
)

# После финального статуса автоматическое наблюдение выполняет ещё один проход и останавливается:
# карточка и события остаются в базе, а новые сетевые проверки больше не нужны. Для записей без
# финального статуса служит ограничение по давности срока подачи.
AUTO_MONITOR_DAYS_AFTER_DEADLINE = 60

# Сколько дней событие считается «новым» для зелёной точки, если журнал так и не открыли:
# иначе у давно забытых закупок точка горела бы вечно.
UNSEEN_EVENTS_DAYS = 30

# Пауза между закупками при плановой проверке: каждая — несколько обращений к площадке и ЕИС.
DELAY_BETWEEN_TENDERS_SECONDS = 2.0

# Закупку, которую человек сам поставил «Отслеживать изменения», плановый проход проверяет раз
# в 6 часов (01.12.2026, раздел 143): решение о наблюдении — за пользователем, и таких закупок
# может быть много, а каждая проверка — заходы на площадку и в ЕИС. Автоматическое наблюдение
# разобранных и выгруженных в Bitrix24 остаётся на получасовом цикле задания: от него зависит
# «Журнал событий» Bitrix24.
MANUAL_CHECK_INTERVAL = timedelta(hours=6)

# Закупка закрыта — проверять дальше нечего: наблюдение (и ручное, и автоматическое)
# останавливается после прохода, в котором это обнаружено. Кроме «завершена» без итогов: она
# ждёт итоговый протокол или договор (`awaiting_results`, 19.12.2026, раздел 231).
FINAL_STATUSES = frozenset({"completed", "cancelled"})
_CLOSED_TITLES = {
    "completed": "Закупка завершена — наблюдение остановлено",
    "cancelled": "Процедура отменена — наблюдение остановлено",
}


# --- слепок -----------------------------------------------------------------------------------


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat(timespec="minutes")


def _same_instant(left: str | None, right: str | None) -> bool:
    if left == right:
        return True
    if not left or not right:
        return False
    try:
        return datetime.fromisoformat(left) == datetime.fromisoformat(right)
    except ValueError:
        return False


def _same_price(left: str | None, right: str | None) -> bool:
    try:
        return Decimal(left or "x") == Decimal(right or "x")
    except InvalidOperation:
        return left == right


def _our_result(db: Session, tender: Tender) -> str | None:
    from app.services.protocol_results_service import our_result

    return our_result(db, tender)


def _position_label(item: Any) -> str:
    number = (item.position_no or "").strip().rstrip(".")
    label = f"{number}. {item.name}" if number else item.name
    return label[:300] + (f" (лот {item.lot_number})" if item.lot_number not in (None, "1") else "")


def _protocol_missing(
    fields: dict[str, Any],
    documents: dict[str, Any],
    card_protocols: dict[str, Any],
    *,
    now: datetime | None = None,
    lag: timedelta = timedelta(0),
) -> bool:
    """Дата итогов наступила, а протокола нет (п. 69). Дата без времени ждёт конца суток.
    `lag` — запас на отставание источника: открытые данные ЕИС приносят протоколы раз в сутки
    (раздел 196), и без запаса протокол, размещённый в день итогов, считался бы пропавшим."""

    value = fields.get("result_date")
    if not value:
        return False
    try:
        expected = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    if expected.tzinfo is None:
        expected = expected.replace(tzinfo=timezone.utc)
    if (expected.hour, expected.minute, expected.second) == (0, 0, 0):
        expected += timedelta(days=1)
    expected += lag
    has_documents = any((item.get("class") == DocumentClass.PROTOCOL.value) for item in documents.values())
    has_card_protocols = any("недейств" not in (item.get("status") or "").lower() for item in card_protocols.values())
    return not has_documents and not has_card_protocols and (now or datetime.now(timezone.utc)) > expected


# Отставание открытых данных ЕИС у Госплана (раздел 196): протоколы выкачиваются раз в сутки.
OPEN_DATA_LAG = timedelta(days=1)

# Блоки слепка, взятые из карточки ЕИС: при смене источника карточки они не сравниваются.
_CARD_BLOCKS = (
    "stage", "journal", "card_protocols", "card_contracts", "card_changes", "protocol_missing", "protocol_files",
)
_CARD_DATES = ("auction_date", "rebid_date", "result_date")
# Перенос срока подачи при смене источника — событие, только если сдвиг не меньше полусуток:
# ошибка пояса даёт сдвиг на целые часы (до 9), а настоящий перенос — обычно на дни.
_REBASE_DEADLINE_SHIFT = timedelta(hours=12)


def _rebase_card(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Прошлый слепок, в котором блоки карточки заменены новыми, если карточка сменила источник
    (15.12.2026, раздел 196: страница ЕИС → открытые данные ЕИС). У источников разные названия
    протоколов («Иной протокол №…-01» / «Протокол рассмотрения заявок №…-01»), полей обеспечения
    и строк изменений, а страница, закрытая с 11.12, и вовсе устарела: сравнение выдало бы в
    Bitrix24 «опубликован протокол» по каждому старому протоколу. Поэтому первая проверка на
    новом источнике только запоминает его данные. Исключение — срок подачи: его перенос, не
    замеченный, пока карточка не обновлялась, важнее всего остального, и он сравнивается по
    моменту времени, который у обоих источников общий (`_REBASE_DEADLINE_SHIFT`)."""

    if old.get("card_source") == new.get("card_source"):
        return old
    view = {key: value for key, value in old.items() if key not in _CARD_BLOCKS}
    if old.get("results_pending"):
        # Наблюдение включено заново после преждевременной остановки (миграция 0170, раздел 231):
        # протоколы и договоры, опубликованные, пока оно стояло, Bitrix24 не получал — их
        # сообщаем, а не запоминаем молча (сделка 2092: протокол № 1577 от 10.12, договор 16.12).
        view["card_protocols"] = {}
        view["card_contracts"] = {}
    view["security"] = new.get("security") or {}
    fields = dict(old.get("fields") or {})
    new_fields = new.get("fields") or {}
    for name in _CARD_DATES:
        fields[name] = new_fields.get(name)
    before, after = _parse_at(fields.get("application_end")), _parse_at(new_fields.get("application_end"))
    if before is None or after is None or abs(after - before) < _REBASE_DEADLINE_SHIFT:
        fields["application_end"] = new_fields.get("application_end")
    view["fields"] = fields
    return view


def build_snapshot(db: Session, tender: Tender) -> dict[str, Any]:
    """Слепок наблюдаемых показателей закупки в виде, пригодном для сравнения и для JSONB."""

    card = db.get(TenderCard, tender.id)
    payload = card.payload if card is not None else None
    dates = eis_card_dates.dates_from_payload(payload)
    # Срок подачи — по карточке ЕИС (точное время и пояс), иначе по выдаче площадки.
    fields = {
        "application_end": _iso(dates.get("application_end") or tender.application_end),
        "auction_date": _iso(dates.get("auction_date")),
        "rebid_date": _iso(dates.get("rebid_date")),
        "result_date": _iso(dates.get("result_date")),
        "price": str(tender.price) if tender.price is not None else None,
        "currency": tender.currency,
        "status": tender.status,
        # Результат нашей заявки по протоколам (раздел 96): None — нас в протоколах нет.
        "our_result": _our_result(db, tender),
    }
    security = {
        name: value.strip()[:500]
        for name, value in eis_card_dates._fields(payload)  # noqa: SLF001 - тот же разбор полей карточки
        if "обеспечени" in name and value.strip()
    }
    documents = {
        doc.source_url: {"name": doc.file_name, "class": doc.document_class}
        for doc in document_service.list_tender_documents(db, tender.id)
    }
    # 17.11.2026 (раздел 113): официальный этап, журнал ЕИС, редакции протоколов и договоров,
    # изменения/разъяснения и позиции спецификации. Сравниваются, только если ключ был и в
    # прошлом слепке: у снятых раньше слепков их нет, и первая проверка не выдумывает событий.
    card_payload = payload or {}
    card_source = tender_card_service.card_source_of(card_payload)
    positions = {
        _position_label(item):
        (str(item.quantity.normalize()) if item.quantity is not None else None) or item.quantity_text or ""
        for item in tender_positions.list_positions(db, tender)
    }
    return {
        "fields": fields,
        "security": security,
        # Карточка ЕИС прочитана: без неё пропажа полей обеспечения — не отмена, а нет данных.
        "card_loaded": bool(eis_card_dates._fields(payload)),  # noqa: SLF001
        # Откуда карточка (раздел 196): сменился источник — блоки карточки не сравниваются
        # (`_rebase_card`), у разных источников разные названия протоколов и полей.
        "card_source": card_source,
        "documents": documents,
        "stage": eis_card_tables.official_stage(card_payload),
        "journal": eis_card_tables.notable_journal(card_payload),
        "card_protocols": eis_card_tables.documents_map(card_payload, "protocols"),
        # Чьи это файлы (раздел 199): ссылка → название протокола из таблицы «Протоколы». Есть у
        # карточки из открытых данных ЕИС; по ней файл протокола не даёт второго события.
        "protocol_files": eis_card_tables.file_owners(card_payload, "protocols"),
        "card_contracts": eis_card_tables.documents_map(card_payload, "contracts"),
        "card_changes": eis_card_tables.documents_map(card_payload, "changes"),
        "positions": positions,
        # Ключ `doc_security_v2` (05.12.2026, раздел 156): новые поля, лоты и противоречия —
        # прежний `doc_security` в сравнении не участвует, иначе первая проверка после
        # обновления выдала бы «изменение» по каждой закупке только из-за формата строки.
        "doc_security_v2": _doc_security(db, tender),
        "protocol_missing": _protocol_missing(
            fields,
            documents,
            card_payload and eis_card_tables.documents_map(card_payload, "protocols") or {},
            lag=OPEN_DATA_LAG if card_source == "gosplan" else timedelta(0),
        ),
        **_registry_snapshot(db, tender),
    }


def _registry_snapshot(db: Session, tender: Tender) -> dict[str, Any]:
    """Жалобы и договоры из реестров ЕИС (раздел 115): только если реестры уже читались —
    иначе пустой блок выглядел бы как «жалоб нет», а первое чтение — как новые жалобы."""

    from app.services import eis_registry_service

    data = eis_registry_service.get(db, tender)
    if data["registry_checked_at"] is None:
        return {}
    complaints = {
        item["number"]: {
            "status": item.get("status"), "outcome": item.get("outcome"), "prescription": item.get("prescription"),
            "hearing_at": item.get("hearing_at"), "decision": item.get("decision_number"),
            "decision_form": item.get("decision_form"), "decision_url": item.get("decision_url"),
            "resolutive_url": item.get("resolutive_url"), "full_url": item.get("full_url"),
            "decision_date": item.get("decision_date") or item.get("result_placed"),
            "applicant": item.get("applicant"), "control_body": item.get("control_body"), "placed": item.get("placed"),
        }
        for item in data["complaints"]
    }
    related = {
        item["number"]: {
            "related_to": item["related_to"], "url": item.get("url"),
            "status": item.get("status"), "published": item.get("published"),
        }
        for item in data["customer_history"]
        if item.get("related_to")
    }
    contracts = {}
    for item in data["contracts"]:
        versions = item.get("versions") or []
        last = versions[-1] if versions else item
        contracts[item["number"]] = {
            "version": last.get("version") or 1, "price": last.get("price"), "execution_end": last.get("execution_end"),
            "change_reason": last.get("change_reason"), "change_date": last.get("change_date"), "placed": last.get("placed"),
        }
    return {
        "registry_complaints": complaints,
        "registry_contracts": contracts,
        "registry_related_procedures": related,
    }


SECURITY_LABELS = {
    "APPLICATION_SECURITY": ("APPLICATION", "заявки"),
    "CONTRACT_SECURITY": ("CONTRACT", "исполнения договора"),
    "ADVANCE_SECURITY": ("ADVANCE", "возврата аванса"),
    "WARRANTY_SECURITY": ("WARRANTY", "гарантийных обязательств"),
}


def _doc_security(db: Session, tender: Tender) -> dict[str, str] | None:
    """Обеспечение по разбору документации (разделы 95, 156) — п. 59: условия меняются в новой
    редакции документации, а поля карточки ЕИС у коммерческих площадок пусты.

    Ключ — «вид:лот[:вариант]» (лот `all` — общее для всех лотов или лот один; вариант — вторая
    запись противоречия), значение — всё, что важно для заявки: наличие, сумма, процент, база,
    НДС, формы, срок предоставления, срок действия гарантии. «Не удалось извлечь» — тоже
    значение. `None` — документацию ещё не разбирали: сравнивать не с чем."""

    from app.services.bitrix_ai_service import is_multi_lot
    from app.services.contract_conditions_service import BASE_TYPES, SECURITY_KINDS, VAT_TYPES, get_conditions

    found = get_conditions(db, tender)
    if not found["extracted"]:
        return None
    multi_lot = is_multi_lot(db, tender)
    out: dict[str, str] = {}
    for item in found["conditions"]:
        if item.get("kind") not in SECURITY_KINDS:
            continue
        lot = (item.get("lot_number") or "1") if multi_lot and not item.get("all_lots") else "all"
        if item.get("presence") == "NOT_REQUIRED":
            parts = ["не требуется"]
        else:
            parts = [
                item.get("value"),
                f"{item['percent']} %" if item.get("percent") is not None else None,
                f"{item['amount']} руб." if item.get("amount") is not None else None,
                f"база: {BASE_TYPES[item['base_type']]}" if item.get("base_type") else None,
                VAT_TYPES.get(item.get("vat") or ""),
                f"формы: {item['allowed_forms']}" if item.get("allowed_forms") else None,
                f"срок: {item['term']}" if item.get("term") else None,
                f"срок действия гарантии: {item['guarantee_validity']}" if item.get("guarantee_validity") else None,
            ]
        key = f"{item['kind']}:{lot}"
        index = 2
        while key in out:  # противоречие документов — вторая и следующие записи
            key, index = f"{item['kind']}:{lot}:{index}", index + 1
        out[key] = "; ".join(p for p in parts if p)[:500]
    for item in found["not_extracted"]:
        out.setdefault(f"{item['kind']}:all", "не удалось извлечь из документации")
    return out


def _doc_security_changes(old_ds: dict[str, str] | None, new_ds: dict[str, str] | None) -> list[dict[str, Any]]:
    """Появление, изменение и отмена обеспечения по новому разбору документации (раздел 156).
    Сравнивается, только если документацию разбирали и до, и после."""

    if old_ds is None or new_ds is None:
        return []
    out = []
    for key in sorted(set(old_ds) | set(new_ds)):
        before, after = old_ds.get(key), new_ds.get(key)
        if before == after:
            continue
        kind, lot = key.split(":")[:2]
        security_kind, label = SECURITY_LABELS.get(kind, ("OTHER", ""))
        if before is None:
            title = f"Появилось требование обеспечения {label} (документация)"
        elif after is None:
            title = f"Обеспечение {label} больше не указано в документации"
        else:
            title = f"Изменились условия обеспечения {label} (документация)"
        out.append(_change(
            "SECURITY_CHANGED", f"doc-security:{key}", title, before, after,
            data={"security_kind": security_kind, "change": "ADDED" if before is None else "REMOVED" if after is None else "CHANGED"},
            **({"scope": "LOT", "lot_number": lot} if lot != "all" else {}),
            note="По разбору документации (новая редакция); поля карточки ЕИС могли не измениться."
            + (" В новой редакции условие не найдено — проверьте, отменено ли обеспечение." if after is None else ""),
        ))
    return out


# --- сравнение --------------------------------------------------------------------------------


def _change(
    event_type: str,
    field_key: str,
    title: str,
    old: str | None,
    new: str | None,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "event_type": event_type,
        "field_key": field_key,
        "title": title,
        "old_value": old,
        "new_value": new,
        **extra,
    }


_NO_PREVIOUS = "Прежнего значения нет: показатель обнаружен впервые."
_RESULT_TITLES = {
    "WIN": "Опубликована наша победа",
    "LOSS": "Опубликован итог: победил другой участник",
    "NOT_ADMITTED": "Наша заявка не допущена",
    "PENDING": "Рассмотрение нашей заявки продолжается",
}


def _security_kind(name: str) -> str | None:
    """Вид обеспечения по названию поля карточки: заявки или исполнения контракта."""

    lowered = name.lower()
    if "заяв" in lowered:
        return "APPLICATION"
    if any(word in lowered for word in ("исполнен", "контракт", "договор")):
        return "CONTRACT"
    return None


def _document_event(url: str, doc: dict[str, Any], old_docs: dict[str, Any]) -> dict[str, Any]:
    name = doc.get("name") or "документ"
    klass = doc.get("class")
    old_names = {d.get("name") for d in old_docs.values()}
    had_class = any(d.get("class") == klass for d in old_docs.values())
    revised = name in old_names
    lowered = name.lower()
    common = {"source_document": name, "source_url": url}
    # Файл с тем же названием, но другим адресом — вероятно, новая редакция; номер версии не
    # выдумываем (требование Bitrix24).
    revision_note = "Файл с тем же названием, но другим адресом — вероятно, новая редакция." if revised else None

    if klass == DocumentClass.PROTOCOL.value:
        return _change(
            "PROTOCOL_PUBLISHED", f"doc:{url}", f"Опубликован протокол: {name}", None, name,
            data={"protocol_kind": name, "is_final": True if "итогов" in lowered else None},
            note="Итоговый характер определён по названию файла." if "итогов" in lowered
            else "Итоговый ли протокол, по названию файла не определить.",
            **common,
        )
    if "разъяснен" in lowered:
        return _change(
            "CLARIFICATION_PUBLISHED", f"doc:{url}", f"Опубликовано разъяснение: {name}", None, name,
            note="В значении — название файла; содержание разъяснения в самом документе.",
            **common,
        )
    if klass == DocumentClass.CONTRACT.value and had_class:
        return _change(
            "CONTRACT_CHANGED", f"doc:{url}", f"Новая редакция проекта договора: {name}",
            name if revised else None, name,
            note=revision_note or "Опубликован ещё один файл договора; различия пунктов не сверялись.",
            **common,
        )
    # Файл «изменения в ТТ/ТЗ» — новая редакция требований, даже если отдельного ТЗ в слепке не было.
    if klass == DocumentClass.TZ_DESCRIPTION.value and (had_class or document_service._TZ_CHANGE_RE.search(name)):  # noqa: SLF001
        return _change(
            "TECHNICAL_REQUIREMENT_CHANGED", f"doc:{url}", f"Новая редакция ТЗ: {name}",
            name if revised else None, name,
            note=revision_note or "Опубликован ещё один файл ТЗ; изменённые требования не сверялись.",
            **common,
        )
    if revised:
        return _change(
            "DOCUMENT_REPLACED", f"doc:{url}", f"Заменён документ: {name}", name, name,
            note=revision_note, **common,
        )
    return _change(
        "DOCUMENT_ADDED", f"doc:{url}", f"Добавлен документ: {name}", None, name,
        note="Прежнего значения нет: документ опубликован впервые.", **common,
    )


def diff_snapshots(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    """Изменения между двумя слепками. Чистая функция: без базы и сети."""

    rebased = old.get("card_source") != new.get("card_source")
    old = _rebase_card(old, new)
    changes: list[dict[str, Any]] = []
    of, nf = old.get("fields") or {}, new.get("fields") or {}

    for field, code, title_first, title_changed in (
        ("application_end", "APPLICATION_END_CHANGED", "Назначен срок окончания подачи заявок",
         "Изменился срок окончания подачи заявок"),
        # Дата пропала из карточки — не событие: чаще это сбой разбора страницы, чем снятие даты.
        ("auction_date", "AUCTION_DATE_CHANGED", "Назначена дата аукциона", "Изменилась дата аукциона"),
        ("rebid_date", "REBID_DATE_CHANGED", "Назначена переторжка", "Изменилась дата переторжки"),
        ("result_date", "RESULT_DATE_CHANGED", "Назначена дата подведения итогов",
         "Изменилась дата подведения итогов"),
    ):
        if nf.get(field) and not _same_instant(of.get(field), nf[field]):
            first = not of.get(field)
            changes.append(
                _change(
                    code, field, title_first if first else title_changed, of.get(field), nf[field],
                    note=_NO_PREVIOUS if first else None,
                )
            )

    if nf.get("price") is not None and not _same_price(of.get("price"), nf["price"]):
        changes.append(
            _change(
                "AMOUNT_CHANGED", "price", "Изменилась НМЦК", of.get("price"), nf["price"],
                data={"currency": nf.get("currency") or "RUB"},
                note=_NO_PREVIOUS if of.get("price") is None else None,
            )
        )

    old_status, new_status = of.get("status"), nf.get("status")
    if new_status and new_status != old_status:
        cancelled = new_status == "cancelled"
        changes.append(
            _change(
                "PROCEDURE_CANCELLED" if cancelled else "PROCEDURE_STATUS_CHANGED",
                "status",
                "Процедура отменена" if cancelled else "Изменился статус процедуры",
                _STATUS_LABELS.get(old_status, old_status),
                _STATUS_LABELS.get(new_status, new_status),
                note="Статус — по классификации СОВА, а не дословная формулировка площадки.",
            )
        )

    # Результат нашей заявки (RESULT_CHANGED, пример `events_06` Bitrix24). Пропавший результат —
    # не событие (как и пропавшая дата): «нет нас в протоколах» не отменяет прежний итог.
    if nf.get("our_result") and nf["our_result"] != of.get("our_result"):
        changes.append(
            _change(
                "RESULT_CHANGED",
                "our_result",
                _RESULT_TITLES.get(nf["our_result"], "Изменился результат нашей заявки"),
                of.get("our_result"),
                nf["our_result"],
                source_document="Протоколы закупки",
                note="Определено разбором протоколов по ИНН наших компаний; итог проверяет тендерный отдел.",
            )
        )

    old_sec, new_sec = old.get("security") or {}, new.get("security") or {}
    for kind in ("APPLICATION", "CONTRACT", None):
        o = {k: v for k, v in old_sec.items() if _security_kind(k) == kind}
        n = {k: v for k, v in new_sec.items() if _security_kind(k) == kind}
        # Пропажа полей — отмена обеспечения, только если карточку прочитали (раздел 156):
        # не загрузившаяся карточка не должна выглядеть отменой.
        if o == n or (not n and not new.get("card_loaded")):
            continue
        removed = not n

        def render(data: dict[str, str]) -> str | None:
            return "\n".join(f"{k}: {v}" for k, v in sorted(data.items())) or None

        label = {"APPLICATION": "заявки", "CONTRACT": "исполнения договора", None: ""}[kind]
        changes.append(
            _change(
                "SECURITY_CHANGED",
                f"security:{kind or 'OTHER'}",
                (f"Обеспечение {label} больше не указано в карточке ЕИС" if removed else f"Изменились условия обеспечения {label}").replace("  ", " ").strip(),
                render(o),
                render(n),
                data={**({"security_kind": kind} if kind else {}), "change": "REMOVED" if removed else "ADDED" if not o else "CHANGED"},
                note=(
                    "Поля обеспечения исчезли из карточки ЕИС — проверьте, отменено ли обеспечение." if removed
                    else None if o else _NO_PREVIOUS
                ),
            )
        )

    old_docs, new_docs = old.get("documents") or {}, new.get("documents") or {}
    # Файл протокола из таблицы «Протоколы» карточки (раздел 199) — не отдельное событие: о новом
    # протоколе и его редакции сообщает карточка (`_card_changes`, со ссылкой на этот файл), а файл
    # протокола, который карточка уже знала, — не новость. Так бывает, когда перечень файлов
    # пополнился позже карточки: с 16.12.2026 в документы 44-ФЗ попадают печатные формы протоколов,
    # и без этого каждая закупка под наблюдением получила бы «Опубликован протокол» по всем своим
    # старым протоколам. Только если карточку есть с чем сравнить (или источник сменился — тогда
    # блоки карточки снимаются заново, `_rebase_card`); иначе о протоколе сообщит файл, как раньше.
    owners = (new.get("protocol_files") or {}) if ("card_protocols" in old or rebased) else {}
    # Исходный слепок выгруженной в Bitrix24 закупки снимается из базы (12.11.2026); если её
    # документы ещё не скачивались (`documents_pending`), первая загрузка — не изменение, иначе
    # проверка выдала бы «Добавлен документ» на каждый файл.
    for url, doc in (() if old.get("documents_pending") else new_docs.items()):
        if url not in old_docs and url not in owners:
            changes.append(_document_event(url, doc, old_docs))
    # `DOCUMENT_REMOVED` намеренно не формируем: Bitrix24 просит передавать его только при
    # подтверждённом удалении, а пропажа файла из выдачи площадки чаще означает сбой страницы.
    changes.extend(_card_changes(old, new, changes))
    return changes


# --- этап, журнал и таблицы карточки ЕИС (раздел 113) ---------------------------------------------

_ROUND_CANCEL_RE = re.compile(r"отмен\w*.{0,80}?(переторж|дополнительн\w+\s+ценов|аукцион|торг|ценов\w+\s+предложен)", re.I | re.S)
_PROCEDURE_CANCEL_RE = re.compile(r"отмен\w*\s+(?:определения\s+поставщика|закупки|процедуры)|переведена на этап «[^»]*отменен", re.I)
_FAS_RE = re.compile(r"жалоб|предписан|антимонопол|\bФАС\b", re.I)
_CARD_SOURCE = "Карточка закупки ЕИС"


def _fas_kind(text: str) -> str:
    lowered = text.lower()
    if "предписан" in lowered:
        return "PRESCRIPTION"
    if "решени" in lowered:
        return "DECISION"
    return "COMPLAINT"


_FAS_TITLES = {
    "COMPLAINT": "Подана жалоба на закупку (журнал ЕИС)",
    "DECISION": "Опубликовано решение по жалобе (журнал ЕИС)",
    "PRESCRIPTION": "Выдано предписание по закупке (журнал ЕИС)",
}


def _card_changes(old: dict[str, Any], new: dict[str, Any], found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Изменения по этапу, журналу и таблицам карточки ЕИС. Каждый блок сравнивается, только
    если он был и в прошлом слепке (иначе первая проверка после обновления выдала бы всю
    историю закупки событиями)."""

    out: list[dict[str, Any]] = []
    types = lambda: {c["event_type"] for c in found + out}  # noqa: E731 - короткая проверка дублей

    # П. 69: ожидаемая дата итогов прошла, а протокол так и не опубликован. Первый слепок без
    # этого признака события не создаёт; повторные проверки того же отсутствия — тоже.
    if "protocol_missing" in old and new.get("protocol_missing") and not old.get("protocol_missing"):
        expected = (new.get("fields") or {}).get("result_date")
        out.append(_change(
            "PROCEDURE_STATUS_CHANGED", "protocol_missing",
            "Дата подведения итогов прошла, протокол не опубликован", expected, None,
            data={"protocol_missing": True, "expected_result_date": expected},
            source_document=_CARD_SOURCE,
            note="Проверены документы закупки и вкладка протоколов ЕИС; результат по плановой дате не выдумывается."))

    # Официальный этап (пп. 62, 63, 66): формулировка ЕИС главнее классификации СОВЫ.
    if "stage" in old and new.get("stage") and old.get("stage") and new["stage"] != old["stage"]:
        before, after = old["stage"], new["stage"]
        if eis_card_tables.is_suspended(after):
            code, title = "PROCEDURE_SUSPENDED", "Процедура приостановлена"
        elif eis_card_tables.is_suspended(before) and not eis_card_tables.is_cancelled(after):
            code, title = "PROCEDURE_RESUMED", "Процедура возобновлена"
        elif eis_card_tables.is_cancelled(after):
            code, title = "PROCEDURE_CANCELLED", "Процедура отменена"
        else:
            code, title = "PROCEDURE_STATUS_CHANGED", f"Этап закупки: {after}"
        out.append(
            _change(code, "stage", title, before, after, source_document=_CARD_SOURCE,
                    note="Официальная формулировка этапа из карточки ЕИС.")
        )
        # Статус по классификации СОВЫ о том же переходе — дубль официального.
        found[:] = [c for c in found if c.get("field_key") != "status"]

    # Журнал событий ЕИС (пп. 41–47, 62, 66, 67): приостановка, возобновление, жалоба,
    # предписание, отмена раунда — с моментом из самого журнала.
    if "journal" in old:
        for key, entry in (new.get("journal") or {}).items():
            if key in (old.get("journal") or {}):
                continue
            text, at = entry.get("text") or "", entry.get("at")
            common = {"source_document": "Журнал событий закупки ЕИС", "effective_at": at}
            lowered = text.lower()
            if "приостан" in lowered and "PROCEDURE_SUSPENDED" not in types():
                out.append(_change("PROCEDURE_SUSPENDED", "stage", "Процедура приостановлена", None, text[:500],
                                   note="Запись журнала событий ЕИС.", **common))
            elif "возобнов" in lowered and "PROCEDURE_RESUMED" not in types():
                out.append(_change("PROCEDURE_RESUMED", "stage", "Процедура возобновлена", None, text[:500],
                                   note="Запись журнала событий ЕИС.", **common))
            elif _FAS_RE.search(text):
                kind = _fas_kind(text)
                out.append(_change("PROCEDURE_STATUS_CHANGED", f"fas:{key}"[:300], _FAS_TITLES[kind], None, text[:500],
                                   data={"fas_event": kind},
                                   note="Запись журнала событий ЕИС; текст жалобы и решения — в реестре жалоб ЕИС.",
                                   **common))
            elif (match := _ROUND_CANCEL_RE.search(text)) and not _PROCEDURE_CANCEL_RE.search(text):
                rebid = "переторж" in match.group(1).lower() or "дополнительн" in match.group(1).lower()
                field = "rebid_date" if rebid else "auction_date"
                out.append(_change(
                    "REBID_DATE_CHANGED" if rebid else "AUCTION_DATE_CHANGED", field,
                    "Отменена переторжка" if rebid else "Отменён аукцион (раунд торгов)",
                    (old.get("fields") or {}).get(field), None,
                    note="Подтверждённая отмена раунда по журналу ЕИС; процедура в целом не отменена.",
                    data={"round_cancelled": True}, **common))
            elif "отмен" in lowered and "PROCEDURE_CANCELLED" not in types() and _PROCEDURE_CANCEL_RE.search(text):
                out.append(_change("PROCEDURE_CANCELLED", "stage", "Процедура отменена", None, text[:500],
                                   note="Запись журнала событий ЕИС.", **common))

    # Протоколы карточки (п. 84): новая редакция или признание недействующим — файл часто
    # остаётся по тому же адресу, и по составу документов это не видно.
    if "card_protocols" in old:
        before_all = old.get("card_protocols") or {}
        # Новый файл протокола (раздел 199) — ссылка события: с ней в Bitrix24 уходит и строка
        # документа (`tender_event_service.event_document_rows`), как у события по файлу.
        old_docs, new_docs = old.get("documents") or {}, new.get("documents") or {}
        fresh: dict[str, str] = {}
        for url, owner in (new.get("protocol_files") or {}).items():
            if url in new_docs and url not in old_docs and not old.get("documents_pending"):
                fresh.setdefault(owner, url)
        for name, doc in (new.get("card_protocols") or {}).items():
            prev = before_all.get(name)
            file_link = {"source_url": fresh[name]} if name in fresh else {}
            if prev is None:
                # Протокол может появиться только во вкладке ЕИС, без нового файла у адаптера.
                # Раньше такая запись пропускалась, а `protocol_missing` уже снимался — закупка
                # молча оставалась без события и результата в Bitrix24 (сделка 2018, 25.11.2026).
                out.append(_change(
                    "PROTOCOL_PUBLISHED", f"card-protocol:{name}"[:300], f"Опубликован протокол: {name}",
                    None, name, source_document=name, source_version=doc.get("revision"), effective_at=doc.get("placed"),
                    data={"protocol_kind": name, "is_final": True if "итог" in name.lower() else None},
                    note="Новый протокол из карточки ЕИС; итоги перечитываются из его текста.", **file_link))
            elif doc.get("revision") and doc.get("revision") != prev.get("revision"):
                out.append(_change(
                    "PROTOCOL_PUBLISHED", f"card-protocol:{name}"[:300], f"Новая редакция протокола: {name}",
                    f"Редакция {prev.get('revision') or '—'}", f"Редакция {doc['revision']}",
                    source_document=name, source_version=doc["revision"], effective_at=doc.get("placed"),
                    data={"protocol_kind": name, "is_final": True if "итог" in name.lower() else None, "is_revision": True},
                    note="Редакция протокола из карточки ЕИС; итоги перечитываются из нового текста.", **file_link))
            elif (doc.get("status") or "") != (prev.get("status") or "") and "недейств" in (doc.get("status") or "").lower():
                out.append(_change(
                    "PROTOCOL_PUBLISHED", f"card-protocol:{name}"[:300], f"Протокол признан недействующим: {name}",
                    prev.get("status"), doc.get("status"), source_document=name, source_version=doc.get("revision"),
                    data={"protocol_kind": name, "is_revision": True, "is_active": False},
                    note="Статус протокола в карточке ЕИС сменился на «Недействующая»."))

    # Сведения о договоре (пп. 88, 94): договор заключён; новая редакция сведений — изменение
    # условий (допсоглашение) или исполнение.
    if "card_contracts" in old:
        before_all = old.get("card_contracts") or {}
        for name, doc in (new.get("card_contracts") or {}).items():
            prev = before_all.get(name)
            if prev is None:
                # Первое появление сведений — факт заключения (`CONTRACT_CONCLUDED`, 02.12.2026);
                # `CONTRACT_CHANGED` — только новые редакции, то есть изменение условий.
                out.append(_change(
                    "CONTRACT_CONCLUDED", f"card-contract:{name}"[:300], f"Опубликованы сведения о заключённом договоре: {name}",
                    None, name, source_document=name, source_version=doc.get("revision"), effective_at=doc.get("placed"),
                    note="Реестр договоров ЕИС: договор по закупке заключён (сведения размещены)."))
            elif doc.get("revision") and doc.get("revision") != prev.get("revision"):
                out.append(_change(
                    "CONTRACT_CHANGED", f"card-contract:{name}"[:300], f"Изменены сведения о договоре: {name}",
                    f"Редакция {prev.get('revision') or '—'}", f"Редакция {doc['revision']}",
                    source_document=name, source_version=doc["revision"], effective_at=doc.get("placed"),
                    note="Новая редакция сведений о договоре в ЕИС: изменение условий (дополнительное соглашение) "
                         "или исполнение; что именно изменилось — в карточке договора ЕИС."))

    # Изменения, разъяснения и запросы заказчика (пп. 52, 60, 65): редакция того же документа и
    # запросы заказчика (по 223-ФЗ — в той же таблице).
    if "card_changes" in old:
        before_all = old.get("card_changes") or {}
        for name, doc in (new.get("card_changes") or {}).items():
            prev = before_all.get(name)
            lowered = name.lower()
            if prev is None and "запрос" in lowered:
                out.append(_change(
                    "DOCUMENT_ADDED", f"card-change:{name}"[:300], f"Запрос заказчика: {name}", None, name,
                    source_document=name, source_version=doc.get("revision"), effective_at=doc.get("placed"),
                    data={"customer_request": True},
                    note="Запрос заказчика из карточки ЕИС. Касается ли он нашей заявки — по тексту запроса."))
            elif prev is not None and doc.get("revision") and doc.get("revision") != prev.get("revision"):
                out.append(_change(
                    "DOCUMENT_REPLACED", f"card-change:{name}"[:300], f"Новая редакция: {name}",
                    f"Редакция {prev.get('revision') or '—'}", f"Редакция {doc['revision']}",
                    source_document=name, source_version=doc["revision"], effective_at=doc.get("placed"),
                    note="Номер редакции — из карточки ЕИС."))

    # Обеспечение по документации (п. 59, раздел 156) — после нового разбора документации.
    out.extend(_doc_security_changes(old.get("doc_security_v2"), new.get("doc_security_v2")))

    # Реестр жалоб ЕИС (пп. 41–47): новая жалоба, назначено рассмотрение, итог, предписание.
    if "registry_complaints" in old:
        before_all = old.get("registry_complaints") or {}
        for number, item in (new.get("registry_complaints") or {}).items():
            prev = before_all.get(number)
            common = {"source_document": f"Реестр жалоб ЕИС, жалоба № {number}"}
            if prev is None:
                out.append(_change(
                    "PROCEDURE_STATUS_CHANGED", f"fas:{number}:filed", f"Подана жалоба № {number}", None,
                    f"{item.get('applicant') or 'Заявитель не указан'} → {item.get('control_body') or 'орган контроля'}",
                    data={"fas_event": "COMPLAINT", "complaint_number": number}, effective_at=item.get("placed"),
                    note=f"Статус в реестре: {item.get('status') or 'не указан'}.", **common))
            if item.get("hearing_at") and item.get("hearing_at") != (prev or {}).get("hearing_at"):
                out.append(_change(
                    "PROCEDURE_STATUS_CHANGED", f"fas:{number}:hearing", f"Назначено рассмотрение жалобы № {number}",
                    (prev or {}).get("hearing_at"), item["hearing_at"],
                    data={"fas_event": "HEARING", "complaint_number": number}, **common))
            if item.get("outcome") and item.get("outcome") != (prev or {}).get("outcome"):
                out.append(_change(
                    "PROCEDURE_STATUS_CHANGED", f"fas:{number}:decision", f"Решение по жалобе № {number}: {item['outcome']}",
                    (prev or {}).get("outcome"), item["outcome"],
                    data={"fas_event": "DECISION", "complaint_number": number, "decision_number": item.get("decision")}, **common))
            if item.get("decision_form") and (
                item.get("decision_form") != (prev or {}).get("decision_form")
                or item.get("decision_url") != (prev or {}).get("decision_url")
            ):
                full = item["decision_form"] == "FULL"
                out.append(_change(
                    "PROCEDURE_STATUS_CHANGED", f"fas:{number}:decision-form",
                    f"Опубликован {'полный текст решения' if full else 'резолютивная часть решения'} по жалобе № {number}",
                    (prev or {}).get("decision_form"), item["decision_form"],
                    data={
                        "fas_event": "DECISION", "complaint_number": number,
                        "decision_form": item["decision_form"], "decision_url": item.get("decision_url"),
                    },
                    effective_at=item.get("decision_date"), source_url=item.get("decision_url"), **common))
            if item.get("prescription") is True and (prev or {}).get("prescription") is not True:
                out.append(_change(
                    "PROCEDURE_STATUS_CHANGED", f"fas:{number}:prescription", f"Выдано предписание по жалобе № {number}",
                    None, "Предписание выдано", data={"fas_event": "PRESCRIPTION", "complaint_number": number}, **common))

    # Повторная публикация после жалобы (п. 47): связь подтверждена текстом новой карточки ЕИС,
    # а не совпадением заказчика/ОКПД2. Портал создаёт связанную сделку по новому номеру.
    if "registry_related_procedures" in old:
        for number, item in (new.get("registry_related_procedures") or {}).items():
            if number in (old.get("registry_related_procedures") or {}):
                continue
            complaints = new.get("registry_complaints") or {}
            complaint_number = next(iter(complaints), None)
            out.append(_change(
                "PROCEDURE_STATUS_CHANGED", f"fas:repeat:{number}"[:300],
                f"Опубликована повторная закупка № {number}", item["related_to"], number,
                data={
                    "fas_event": "REPEAT_PUBLICATION", "complaint_number": complaint_number,
                    "related_procedure_number": number, "related_procedure_url": item.get("url"),
                    "relation": "REPEAT_AFTER_COMPLAINT", "procedure_status": item.get("status"),
                },
                effective_at=item.get("published"), source_url=item.get("url"),
                source_document="Карточка повторной закупки ЕИС",
                note="Связь с прежней процедурой прямо указана в карточке новой закупки."))

    # Реестр договоров ЕИС (пп. 90, 94): новая редакция сведений — что изменилось.
    if "registry_contracts" in old:
        before_all = old.get("registry_contracts") or {}
        for number, item in (new.get("registry_contracts") or {}).items():
            prev = before_all.get(number)
            if prev is None or item.get("version") == prev.get("version"):
                continue
            diff = [
                {"key": field, "field": label, "old_value": prev.get(field), "new_value": item.get(field)}
                for field, label in (("price", "Цена договора"), ("execution_end", "Окончание исполнения"))
                if prev.get(field) != item.get(field)
            ]
            out.append(_change(
                "CONTRACT_CHANGED", f"registry-contract:{number}",
                f"Договор № {number}: {item.get('change_reason') or 'новая редакция сведений'}",
                f"Редакция {prev.get('version')}", f"Редакция {item.get('version')}",
                source_document=f"Реестр договоров ЕИС, № {number}", source_version=str(item.get("version")),
                effective_at=item.get("placed"), data={"changes": diff, "change_reason": item.get("change_reason")},
                note=("Изменились: " + ", ".join(d["field"] for d in diff) + ".") if diff
                else "Цена и срок исполнения не изменились."))

    # Позиции спецификации (пп. 53, 55): состав и количество после нового разбора документации.
    old_pos, new_pos = old.get("positions"), new.get("positions")
    if old_pos and new_pos and _positions_content(old_pos) != _positions_content(new_pos):
        diff = []
        for label in list(old_pos) + [k for k in new_pos if k not in old_pos]:
            if old_pos.get(label) != new_pos.get(label):
                diff.append({"key": _key_of(label), "field": label[:300],
                             "old_value": old_pos.get(label) if label in old_pos else None,
                             "new_value": new_pos.get(label) if label in new_pos else None})
        added = sum(1 for d in diff if d["old_value"] is None and d["field"] not in old_pos)
        removed = sum(1 for d in diff if d["field"] not in new_pos)
        changed = len(diff) - added - removed
        render = lambda data: "\n".join(f"{k}: {v or '—'}" for k, v in list(data.items())[:40])  # noqa: E731
        lots_touched = {
            (m.group(1) if (m := re.search(r"\(лот (\S+)\)$", d["field"])) else "1") for d in diff
        }
        multi_lot = any(re.search(r"\(лот \S+\)$", label) for label in list(old_pos) + list(new_pos))
        lot_scope = {"scope": "LOT", "lot_number": next(iter(lots_touched))} if multi_lot and len(lots_touched) == 1 else {}
        out.append(_change(
            "TECHNICAL_REQUIREMENT_CHANGED", "positions", "Изменился состав или количество позиций",
            render(old_pos)[:3000], render(new_pos)[:3000],
            data={"changes": diff[:50]}, **lot_scope,
            note=f"Позиций добавлено {added}, убрано {removed}, изменено количество у {changed} — по разбору спецификации."))
    return out


_POSITION_LOT_RE = re.compile(r"\s*\(лот \S+\)$")
_POSITION_NO_RE = re.compile(r"^\s*\d+(?:\.\d+)*\.\s*")


def _positions_content(positions: dict[str, str]) -> Counter:
    """Состав спецификации без номеров позиций и подписей лотов: наименование и количество.

    Позиции — результат разбора документации моделью (`tender_positions`), и повторный разбор
    той же документации нумерует и раскладывает их по лотам по-разному. На боевом 32616607415
    (17.12.2026, раздел 225) одни и те же 12 позиций с теми же количествами то были «(лот 4)», то
    без лота — и каждая проверка отслеживания давала «Изменился состав или количество позиций» в
    Bitrix24. Событие — только когда изменилось наименование или количество."""

    content: Counter = Counter()
    for label, quantity in positions.items():
        name = _POSITION_NO_RE.sub("", _POSITION_LOT_RE.sub("", label))
        name = " ".join(name.lower().replace("ё", "е").split())
        content[(name, str(quantity or "").strip())] += 1
    return content


def _key_of(label: str) -> str:
    return "pos-" + hashlib.sha1(label.encode("utf-8")).hexdigest()[:10]


# --- повторный сбор данных --------------------------------------------------------------------


def _refresh_fields(db: Session, tender: Tender) -> None:
    """Поля закупки со страницы площадки (цена, статус, сроки) — как при плановом опросе, но
    только для этой закупки, а не поиском по выдаче."""

    from app.services.tender_service import _UPDATABLE_FIELDS

    adapter = get_adapter(tender.source.adapter_key)
    if adapter is None:
        return
    names = _UPDATABLE_FIELDS
    try:
        details = adapter.get_tender_details(tender.external_id)
    except BrowserCheckError:
        # Страница ЕИС закрыта проверкой браузера (раздел 195) — этап и НМЦК из открытых данных
        # ЕИС (раздел 196). Только они: название, способ закупки и ссылку Госплан пишет иначе,
        # чем выдача ЕИС, и их подмена выглядела бы изменением закупки.
        details = _open_data_details(tender)
        if details is None:
            raise
        names = ("status", "price", "currency")
    for name in names:
        value = getattr(details, name, None)
        if name == "customer_inn" and tender.customer_inn:
            continue
        if value is None or getattr(tender, name) == value:
            continue
        if eis_card_dates.keep_card_deadline(db, tender, name, value):
            continue
        setattr(tender, name, value)
    db.add(tender)


def _open_data_details(tender: Tender):
    from app.adapters.eis_documents import eis_number_of
    from app.adapters.gosplan import GosplanAdapter

    number = eis_number_of(tender.external_id, tender.registry_number, tender.source_url)
    return GosplanAdapter.with_stored_key().purchase_details(number) if number else None


def _refresh_documents(db: Session, tender: Tender) -> None:
    """Дописывает документы, которых ещё нет у закупки, и докачивает недокачанные. Уже
    сохранённые не трогаются. Та же сверка, что при открытии карточки (раздел 194), но
    без паузы между сверками: наблюдение само решает, когда смотреть."""

    error = document_service.refresh_tender_documents(db, tender, force=True)
    if error:
        raise RuntimeError(error)


def _refresh_protocols(db: Session, tender: Tender) -> None:
    from app.services.protocol_results_service import refresh_if_new

    refresh_if_new(db, tender)


def _refresh_registries(db: Session, tender: Tender) -> None:
    from app.services import eis_registry_service

    eis_registry_service.refresh(db, tender)


def refresh_tender(db: Session, tender: Tender) -> list[str]:
    """Заново собирает данные закупки. Сбой одного источника не отменяет остальные —
    возвращает тексты ошибок."""

    errors: list[str] = []
    for label, step in (
        ("страница площадки", lambda: _refresh_fields(db, tender)),
        ("карточка ЕИС", lambda: tender_card_service.sync_card(db, tender, force=True, strict=True)),
        ("документы", lambda: _refresh_documents(db, tender)),
        # Новый протокол — сразу разбор: иначе слепок не увидит смену нашего результата до
        # следующего ручного анализа. Модель вызывается только при новом файле протокола.
        ("протоколы", lambda: _refresh_protocols(db, tender)),
        # Реестры жалоб и договоров ЕИС и история заказчика (раздел 115) — со своим интервалом.
        ("реестры ЕИС", lambda: _refresh_registries(db, tender)),
    ):
        try:
            step()
            db.commit()
        except Exception as exc:  # noqa: BLE001 - изоляция сбоя одного источника
            db.rollback()
            errors.append(f"{label}: {exc}")
            logger.warning(f"Отслеживание {tender.external_id}: {label} не обновлено — {exc}")
    return errors


# --- проверка ---------------------------------------------------------------------------------


def get_monitor(db: Session, tender_id: uuid.UUID) -> TenderMonitor | None:
    return db.get(TenderMonitor, tender_id)


def enable(db: Session, tender: Tender, *, actor: User | None) -> TenderMonitor:
    """Ставит закупку под наблюдение и снимает исходный слепок (если его ещё нет)."""

    monitor = get_monitor(db, tender.id)
    if monitor is None:
        monitor = TenderMonitor(tender_id=tender.id, started_by_id=actor.id if actor else None)
        db.add(monitor)
    monitor.enabled = True
    # Включил человек — и снимать будет человек, а не правило «закупка завершена».
    monitor.auto = False
    db.commit()
    check_tender(db, tender)
    log_action(
        db,
        component="monitoring",
        action=f"enable_monitoring:{tender.external_id}",
        result="success",
        user_id=actor.id if actor else None,
    )
    db.commit()
    db.refresh(monitor)
    return monitor


def disable(db: Session, tender: Tender, *, actor: User | None) -> TenderMonitor | None:
    monitor = get_monitor(db, tender.id)
    if monitor is not None:
        monitor.enabled = False
        log_action(
            db,
            component="monitoring",
            action=f"disable_monitoring:{tender.external_id}",
            result="success",
            user_id=actor.id if actor else None,
        )
        db.commit()
    return monitor


def _last_event_id(db: Session, tender_id: uuid.UUID, field_key: str) -> str | None:
    return db.scalar(
        select(TenderEvent.event_id)
        .where(TenderEvent.tender_id == tender_id, TenderEvent.field_key == field_key)
        .order_by(TenderEvent.detected_at.desc(), TenderEvent.created_at.desc())
        .limit(1)
    )


def _parse_at(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def record_events(
    db: Session, tender: Tender, changes: list[dict[str, Any]], *, detected_at: datetime | None = None
) -> list[TenderEvent]:
    detected_at = detected_at or datetime.now(timezone.utc)
    events: list[TenderEvent] = []
    for change in changes:
        event_type = change["event_type"]
        agreed = EVENT_TYPES.get(event_type, False)
        event = TenderEvent(
            tender_id=tender.id,
            event_id=f"sova-evt-{uuid.uuid4().hex}",
            event_type=event_type,
            field_key=change["field_key"],
            title=change["title"][:300],
            # Лот — только если изменение точно относится к одному лоту (п. 50); иначе процедура.
            scope=change.get("scope") or "PROCEDURE",
            lot_number=change.get("lot_number") if change.get("scope") == "LOT" else None,
            old_value=change.get("old_value"),
            new_value=change.get("new_value"),
            detected_at=detected_at,
            data=change.get("data") or None,
            source_document=(change.get("source_document") or None),
            source_url=change.get("source_url") or tender.source_url,
            note=change.get("note"),
            effective_at=_parse_at(change.get("effective_at")),
            source_version=(str(change["source_version"])[:100] if change.get("source_version") else None),
            supersedes_event_id=_last_event_id(db, tender.id, change["field_key"]),
            delivery=EventDelivery.PENDING.value if agreed else EventDelivery.HELD.value,
        )
        db.add(event)
        db.flush()
        events.append(event)
    return events


_TEXT_DIFF_EVENTS = {"TECHNICAL_REQUIREMENT_CHANGED", "CONTRACT_CHANGED", "DOCUMENT_REPLACED"}


def enrich_document_changes(db: Session, tender: Tender, changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Содержание изменений документов (раздел 113, пп. 52–54, 60, 35): новая редакция ТЗ или
    договора сравнивается по тексту с прежней (`document_diff`), разъяснение — кратким
    содержанием и тем, на что оно влияет. Без текста событие остаётся как было."""

    from app.services import document_diff

    docs = None
    for change in changes:
        key = change.get("field_key") or ""
        if not key.startswith("doc:"):
            continue
        if change["event_type"] not in _TEXT_DIFF_EVENTS | {"CLARIFICATION_PUBLISHED"}:
            continue
        if docs is None:
            docs = list(document_service.list_tender_documents(db, tender.id))
        url = key[4:]
        current = next((d for d in docs if d.source_url == url), None)
        if current is None or not current.extracted_text:
            continue
        if change["event_type"] == "CLARIFICATION_PUBLISHED":
            excerpt = document_diff.clarification_excerpt(current.extracted_text)
            areas = document_diff.impact_areas(excerpt)
            if excerpt:
                change["new_value"] = excerpt
                change["data"] = {**(change.get("data") or {}), "affects": areas, "document": current.file_name}
                change["note"] = (
                    "Содержание — из текста разъяснения (без пересказа). Влияет на: "
                    + (", ".join(areas) if areas else "по словам текста не определить") + "."
                )
            continue
        previous = [
            d for d in docs
            if d.id != current.id and d.extracted_text
            and (d.document_class == current.document_class or d.file_name == current.file_name)
            and (d.created_at or now_utc()) <= (current.created_at or now_utc())
        ]
        if not previous:
            continue
        prior = max(previous, key=lambda d: d.created_at or now_utc())
        diff = document_diff.diff_texts(prior.extracted_text, current.extracted_text)
        if not diff["total"]:
            change["note"] = f"Текст совпадает с прежней редакцией «{prior.file_name}»: содержательных изменений нет."
            continue
        before, after = document_diff.summary_values(diff)
        change["old_value"], change["new_value"] = before, after
        change["data"] = {**(change.get("data") or {}), "changes": diff["changes"], "compared_with": prior.file_name}
        change["note"] = (
            f"Сравнение с «{prior.file_name}»: изменено фрагментов — {diff['total']}"
            + (f", показаны первые {len(diff['changes'])}" if diff["total"] > len(diff["changes"]) else "")
            + (". Изменений очень много — возможно, другой документ или другое распознавание; нужна проверка." if diff["noisy"] else ".")
        )
    # После сравнения текстов: продление гарантии видно по изменённым фрагментам о сроках.
    _bank_guarantee_notes(db, tender, changes)
    return changes


def _bank_guarantee_notes(db: Session, tender: Tender, changes: list[dict[str, Any]]) -> None:
    """п. 32: срок сдвинулся — нужно ли продлевать банковскую гарантию. Гарантия должна
    покрывать новый срок, если документация допускает её как форму обеспечения; решение о
    продлении — за сотрудником, здесь только пометка с основанием."""

    from app.services.contract_conditions_service import get_conditions

    conditions = get_conditions(db, tender)["conditions"]

    def guarantee(kind: str) -> dict[str, Any] | None:
        return next(
            (c for c in conditions if c.get("kind") == kind and "гарант" in (c.get("allowed_forms") or c.get("value") or "").lower()),
            None,
        )

    for change in changes:
        shift = None
        if change["event_type"] == "APPLICATION_END_CHANGED" and change.get("old_value") and change.get("new_value"):
            try:
                shift = datetime.fromisoformat(change["new_value"]) - datetime.fromisoformat(change["old_value"])
            except ValueError:
                shift = None
            item = guarantee("APPLICATION_SECURITY")
            if shift and shift.total_seconds() > 0 and item:
                days = shift.days or 1
                change["data"] = {**(change.get("data") or {}), "bank_guarantee_check": "APPLICATION"}
                change["note"] = ((change.get("note") or "") + (
                    f" Срок подачи сдвинут на {days} дн. позже; обеспечение заявки допускается банковской гарантией — "
                    "проверьте, что срок действия выданной гарантии покрывает новые даты (продление — решение тендерного отдела)."
                )).strip()
        elif change["event_type"] == "CONTRACT_CHANGED" and (
            _execution_end_change(change)
            or re.search(r"срок", f"{change.get('old_value')}{change.get('new_value')}", re.I)
        ):
            # Новая редакция в реестре договоров (допсоглашение) — «Редакция 1 → 2»: слова «срок»
            # в значениях нет, сдвиг виден по `execution_end` в `data.changes` (раздел 156).
            item = guarantee("CONTRACT_SECURITY")
            if item:
                change["data"] = {
                    **(change.get("data") or {}),
                    "bank_guarantee_check": "CONTRACT",
                    "contract_security": _security_summary(item),
                }
                change["note"] = ((change.get("note") or "") + (
                    " Изменение касается сроков, обеспечение договора допускается банковской гарантией — "
                    "проверьте, требуется ли продление гарантии."
                )).strip()
    _guarantee_coverage_notes(db, tender, changes)


def _execution_end_change(change: dict[str, Any]) -> dict[str, Any] | None:
    return next((c for c in (change.get("data") or {}).get("changes") or [] if c.get("key") == "execution_end"), None)


def _security_summary(item: dict[str, Any]) -> str:
    """Условие обеспечения договора по документации одной строкой — для события п. 32."""

    parts = [
        item.get("value"),
        f"{item['percent']} %" if item.get("percent") is not None else None,
        f"{item['amount']} руб." if item.get("amount") is not None else None,
        f"формы: {item['allowed_forms']}" if item.get("allowed_forms") else None,
        f"срок действия гарантии: {item['guarantee_validity']}" if item.get("guarantee_validity") else None,
    ]
    return "; ".join(p for p in parts if p)[:500]


def _guarantee_coverage_notes(db: Session, tender: Tender, changes: list[dict[str, Any]]) -> None:
    """Выданные гарантии (раздел 115): срок подачи или исполнения сдвинулся — покрывает ли
    срок действия внесённой гарантии новую дату. Ответ точный, а не «проверьте»."""

    from app.services import guarantee_service

    guarantees = guarantee_service.list_for(db, tender)
    for change in changes:
        # Срок исполнения сдвинут, а сведений о выданной гарантии нет — так и сказать (п. 32),
        # а не молчать: покрытие нового срока не проверено.
        shift = _execution_end_change(change) if change["event_type"] == "CONTRACT_CHANGED" else None
        if shift and not any(g.kind == "CONTRACT" for g in guarantees):
            change["data"] = {
                **(change.get("data") or {}),
                "execution_end_old": shift.get("old_value"),
                "execution_end_new": shift.get("new_value"),
                "guarantee_info": "NO_DATA",
            }
            change["note"] = ((change.get("note") or "") + (
                " Сведений о выданной банковской гарантии в системе нет — покрытие нового срока не проверено."
            )).strip()
        elif shift:
            change["data"] = {
                **(change.get("data") or {}),
                "execution_end_old": shift.get("old_value"),
                "execution_end_new": shift.get("new_value"),
            }
    if not guarantees:
        return
    for change in changes:
        if change["event_type"] == "APPLICATION_END_CHANGED" and change.get("new_value"):
            kind, required, margin = "APPLICATION", change["new_value"], timedelta(0)
        elif change["event_type"] == "CONTRACT_CHANGED" and any(
            c.get("key") == "execution_end" for c in (change.get("data") or {}).get("changes") or []
        ):
            new_end = next(c["new_value"] for c in change["data"]["changes"] if c.get("key") == "execution_end")
            kind, required, margin = "CONTRACT", new_end, guarantee_service.CONTRACT_MARGIN
        else:
            continue
        for item in (g for g in guarantees if g.kind == kind):
            result = guarantee_service.coverage(item, required, margin=margin)
            if result["covered"] is None:
                continue
            change["data"] = {
                **(change.get("data") or {}),
                "bank_guarantee_check": kind,
                "guarantee_extension_required": not result["covered"],
            }
            label = f"Гарантия{(' № ' + item.number) if item.number else ''}"
            change["note"] = ((change.get("note") or "") + " " + (
                f"{label}: {result['basis']} — требуется продление." if not result["covered"]
                else f"{label}: {result['basis']} — новый срок покрывает."
            )).strip()


def enrich_contract_changes(db: Session, tender: Tender, changes: list[dict[str, Any]], *, fetch: bool) -> None:
    """Событие «договор заключён» — с данными договора (19.12.2026, раздел 231).

    Строка «Сведения о договорах» карточки ЕИС — только название; номер, цена, срок исполнения
    и поставщик — в проверке победителя (`tender_winner_service.check`: договор из открытых
    данных ЕИС, у 223-ФЗ поставщик — из итогового протокола). Bitrix24 просил эти данные в
    событии (сделка 2092). Проверка не удалась — событие уходит как раньше, без данных."""

    concluded = [change for change in changes if change["event_type"] == "CONTRACT_CONCLUDED"]
    if not concluded:
        return
    from app.services import tender_winner_service

    try:
        row = tender_winner_service.check(db, tender, fetch=fetch, announce=False)
    except Exception as exc:  # noqa: BLE001 - событие важнее его подробностей
        db.rollback()
        logger.warning(f"Данные договора закупки {tender.external_id} для события не получены: {exc}")
        return
    if row is None or not row.contract_number:
        return
    for change in concluded:
        name = change.get("new_value") or ""
        if len(concluded) > 1 and row.contract_number not in name:
            continue
        change["data"] = {**(change.get("data") or {}), **tender_winner_service.contract_event_data(row)}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def check_tender(db: Session, tender: Tender, *, refresh: bool = True) -> list[TenderEvent]:
    """Одна проверка закупки: сбор → слепок → сравнение → события. Первая проверка только
    снимает слепок."""

    monitor = get_monitor(db, tender.id)
    if monitor is None:
        raise LookupError("Закупка не поставлена под наблюдение")
    errors = refresh_tender(db, tender) if refresh else []
    new_snapshot = build_snapshot(db, tender)
    events: list[TenderEvent] = []
    now = datetime.now(timezone.utc)
    if monitor.snapshot:
        changes = enrich_document_changes(db, tender, diff_snapshots(monitor.snapshot, new_snapshot))
        enrich_contract_changes(db, tender, changes, fetch=refresh)
        events = record_events(db, tender, changes, detected_at=now)
    else:
        monitor.snapshot_at = now
    monitor.snapshot = new_snapshot
    monitor.last_checked_at = now
    monitor.checks_count = (monitor.checks_count or 0) + 1
    monitor.last_error = "; ".join(errors)[:2000] if errors else None
    if tender.status in FINAL_STATUSES and monitor.enabled and not awaiting_results(db, tender, new_snapshot, now):
        _stop_closed(monitor, tender, events)
    db.add(monitor)
    if events:
        log_action(
            db,
            component="monitoring",
            action=f"check_tender:{tender.external_id}",
            result="success",
            level=LogLevel.INFO,
            details="; ".join(f"{e.event_type}: {e.title}" for e in events)[:1500],
        )
    db.commit()
    if events:
        _notify(db, tender, events)
        _schedule_reanalysis(db, tender, events)
    return events


def awaiting_results(db: Session, tender: Tender, snapshot: dict[str, Any], now: datetime) -> bool:
    """«Завершена», но итогов ещё нет — наблюдение продолжается (19.12.2026, раздел 231).

    Сделка 2092 (закупка 32616651940): статус «завершена» СОВА получила 08.12, через несколько
    часов после окончания подачи, и остановила наблюдение; итоговый протокол № 1577 вышел 10.12,
    договор — 16.12, и ни то ни другое в Bitrix24 не попало. По 223-ФЗ этап «Закупка завершена»
    и статус площадки опережают итоги. Поэтому закрытая закупка проверяется дальше, пока не
    известен итог — итоговый протокол, договор в карточке ЕИС или в проверке победителя, — но не
    дольше `AUTO_MONITOR_DAYS_AFTER_DEADLINE` после срока подачи и только у закупок с номером ЕИС.
    Отмена итогов не ждёт."""

    if tender.status != "completed":
        return False
    from app.services import tender_twins, tender_winner_service

    # Ждать есть чего только у закупок ЕИС: их протоколы и договоры приходят из открытых данных.
    # Коммерческие закупки (Тендерплан, площадки без номера ЕИС) итогов обычно не публикуют.
    subject = tender_twins.subject(db, tender)
    if not (tender_winner_service._eis_number(subject) or tender_winner_service._eis_number(tender)):  # noqa: SLF001
        return False
    deadline = tender.application_end
    if deadline is None:
        return False
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    if deadline < now - timedelta(days=AUTO_MONITOR_DAYS_AFTER_DEADLINE):
        return False
    return not results_known(db, tender, snapshot)


def results_known(db: Session, tender: Tender, snapshot: dict[str, Any] | None = None) -> bool:
    """Итог закупки известен: итоговый протокол разобран или договор есть в карточке ЕИС либо у
    проверки победителя (раздел 148). Договор при протоколе в карточке, из которого ещё ничего не
    разобрано, итогом не считается: участники и цены протокола нужны Bitrix24 (сделка 2092 —
    договор пришёл через шесть дней после протокола, и наблюдение не должно остановиться, пока
    протокол не прочитан). Предел ожидания — тот же срок `AUTO_MONITOR_DAYS_AFTER_DEADLINE`."""

    from app.models.tender_winner import TenderWinner
    from app.services import protocol_results_service, tender_twins

    results = protocol_results_service.get_results(db, tender)
    if any(lot.get("final") for lot in results["lots"]):
        return True
    row = db.get(TenderWinner, tender_twins.subject(db, tender).id)
    contract = bool((snapshot or {}).get("card_contracts")) or (
        row is not None and bool(row.winner_name or row.contract_number)
    )
    if not contract:
        return False
    return not (snapshot or {}).get("card_protocols") or bool(results["protocols"])


def _stop_closed(monitor: TenderMonitor, tender: Tender, events: list[TenderEvent]) -> None:
    """Закупка закрылась — наблюдение останавливается (01.12.2026, раздел 143).

    Событие о закрытии — то самое изменение статуса, найденное этой проверкой: его заголовок
    говорит, что наблюдение остановлено, а код (`PROCEDURE_STATUS_CHANGED`/`PROCEDURE_CANCELLED`)
    остаётся согласованным с Bitrix24. Если закупка была закрыта ещё до начала наблюдения,
    изменения не было и события не выдумываем: журнал покажет «Закупка закрыта» по статусу.
    Проверка до остановки выполнена полностью — протоколы и итоги уже подтянуты."""

    for event in events:
        if event.field_key == "status":
            event.title = _CLOSED_TITLES[tender.status]
    monitor.enabled = False


# События о документах, после которых разбор и выгрузка в Bitrix24 пересчитываются сами
# (раздел 118): новые требования, проект договора, разъяснения и просто новые файлы документации.
REANALYSIS_EVENTS = frozenset(
    {
        "AMOUNT_CHANGED",
        "DOCUMENT_ADDED",
        "DOCUMENT_REPLACED",
        "TECHNICAL_REQUIREMENT_CHANGED",
        "CONTRACT_CHANGED",
        "CLARIFICATION_PUBLISHED",
    }
)


def _schedule_reanalysis(db: Session, tender: Tender, events: list[TenderEvent]) -> None:
    """Новая документация → полный разбор заново, после него — полная выгрузка в Bitrix24.

    Раньше пересчёта не было: Bitrix24 получал событие «новая редакция ТЗ», а требования, документы
    и матрица в сделке оставались прежними (замечание коллеги по сделке 2062). Ставится только
    если у закупки уже есть разбор (иначе обновлять нечего — `analysis_outdated_events` пуст) и
    только для закупок, выгруженных в Bitrix24. Расходует токены ИИ — отключается настройкой
    `monitor_auto_reanalyze`. Сбой постановки проверку не отменяет."""

    from app.core.config import get_settings
    from app.core.jobs import enqueue
    from app.models.job import JobKind
    from app.services import tender_twins

    if not get_settings().monitor_auto_reanalyze:
        return
    # Позиции спецификации выдаёт сам разбор: их изменение — следствие повторного разбора, а не
    # повод для следующего. Иначе выходила петля (раздел 225): разбор → позиции разложены
    # по-другому → событие → снова разбор; на боевом 32616607415 — три полных разбора за час.
    events = [e for e in events if e.field_key != "positions"]
    if not any(e.event_type in REANALYSIS_EVENTS for e in events):
        return
    try:
        link = db.get(BitrixDealLink, tender.id)
        if link is None or not link.deal_id:
            return
        # Завершённую закупку не разбираем заново (01.12.2026, раздел 148): новые файлы после
        # итогов — протоколы и договор, решения об участии они уже не меняют.
        from app.services import tender_winner_service

        if tender_winner_service.is_finished(db, tender):
            return
        if not analysis_outdated_events(db, tender, among=[e for e in events if e.event_type in REANALYSIS_EVENTS]):
            return
        subject = tender_twins.subject(db, tender)
        enqueue(
            db,
            kind=JobKind.TENDER_FULL_REVIEW,
            tender=subject,
            actor=None,
            payload={"push_bitrix_tender_id": str(tender.id), "reason": "monitor_documents"},
        )
        log_action(
            db,
            component="monitoring",
            action=f"reanalysis_queued:{tender.external_id}",
            result="success",
            level=LogLevel.INFO,
            details="Новая документация: повторный полный разбор и выгрузка в Bitrix24.",
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001 - пересчёт вторичен, события уже записаны
        db.rollback()
        logger.warning(f"Повторный разбор {tender.external_id} не поставлен: {exc}")


def push_after_review(db: Session, tender_id: uuid.UUID) -> str | None:
    """Полная выгрузка в Bitrix24 после повторного разбора (вызывает обработчик задачи).
    От имени того, кто выгрузил сделку или поставил закупку под наблюдение; без такого
    пользователя или при выключенной отправке пакетов — ничего не делает."""

    from app.services import bitrix_ai_service

    tender = db.get(Tender, tender_id)
    if tender is None:
        return None
    link = db.get(BitrixDealLink, tender.id)
    monitor = get_monitor(db, tender.id)
    actor_id = (link.pushed_by_id if link else None) or (monitor.started_by_id if monitor else None)
    actor = db.get(User, actor_id) if actor_id else None
    if actor is None:
        return "выгрузка в Bitrix24 пропущена: неизвестен пользователь"
    try:
        bitrix_ai_service.send(db, tender, actor=actor, full_snapshot=True)
    except bitrix_ai_service.BitrixAiPushDisabledError:
        return "выгрузка в Bitrix24 выключена"
    return "полная выгрузка в Bitrix24 отправлена"


def _notify(db: Session, tender: Tender, events: list[TenderEvent]) -> None:
    from app.services import notification_service

    try:
        outdated = bool(analysis_outdated_events(db, tender, among=events))
        notification_service.notify_tender_changed(db, tender, events, analysis_outdated=outdated)
    except Exception as exc:  # noqa: BLE001 - письмо — побочный эффект, проверку не отменяет
        db.rollback()
        logger.warning(f"Письмо об изменениях {tender.external_id} не отправлено: {exc}")


# --- разбор ИИ и изменения --------------------------------------------------------------------


def _group_ids(db: Session, tender: Tender) -> list[uuid.UUID]:
    """Записи одной закупки (раздел 93): разбор хранится у основной, а события — у той, что
    выгружена в Bitrix24. Сверять нужно по всей группе."""

    from app.services import tender_twins

    subject = tender_twins.subject(db, tender)
    return [subject.id, *(twin.id for twin in tender_twins.twins(db, subject))]


def analysis_outdated_events(
    db: Session, tender: Tender, *, among: list[TenderEvent] | None = None
) -> list[TenderEvent]:
    """Важные для оценки изменения, обнаруженные после текущего разбора ИИ.

    Пусто — разбор актуален (или его нет: устареть нечему). Флаг не хранится, а вычисляется:
    новый разбор сам «снимает» пометку, и её не нужно сбрасывать в каждом месте, где
    пересчитывается оценка."""

    from app.services import ai_profile_service, tender_twins

    subject = tender_twins.subject(db, tender)
    score = ai_profile_service.get_current(db, subject.id)
    if score is None:
        return []
    if among is not None:
        return [
            e for e in among
            if e.event_type in ANALYSIS_AFFECTING_EVENTS and e.detected_at > score.calculated_at
        ]
    return list(
        db.scalars(
            select(TenderEvent)
            .where(
                TenderEvent.tender_id.in_(_group_ids(db, tender)),
                TenderEvent.event_type.in_(ANALYSIS_AFFECTING_EVENTS),
                TenderEvent.detected_at > score.calculated_at,
            )
            .order_by(TenderEvent.detected_at.desc())
            .limit(50)
        )
    )


# --- новые события для пользователя (зелёная точка) ---------------------------------------------


def _unseen_cutoff() -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=UNSEEN_EVENTS_DAYS)


def unseen_counts(db: Session, user: User) -> dict[uuid.UUID, int]:
    """Сколько событий по каждой закупке пользователь ещё не видел."""

    rows = db.execute(
        select(TenderEvent.tender_id, func.count())
        .outerjoin(
            TenderEventView,
            (TenderEventView.tender_id == TenderEvent.tender_id)
            & (TenderEventView.user_id == user.id),
        )
        .where(
            TenderEvent.created_at >= _unseen_cutoff(),
            (TenderEventView.seen_at.is_(None)) | (TenderEvent.created_at > TenderEventView.seen_at),
        )
        .group_by(TenderEvent.tender_id)
    ).all()
    return {tender_id: count for tender_id, count in rows}


def seen_at(db: Session, user: User, tender_id: uuid.UUID) -> datetime | None:
    view = db.get(TenderEventView, (user.id, tender_id))
    return view.seen_at if view else None


def mark_seen(db: Session, user: User, tender_id: uuid.UUID) -> None:
    view = db.get(TenderEventView, (user.id, tender_id))
    if view is None:
        view = TenderEventView(user_id=user.id, tender_id=tender_id)
    view.seen_at = datetime.now(timezone.utc)
    db.merge(view)
    db.commit()


# --- автоматическое наблюдение за разобранными и выгруженными закупками -----------------------


def ensure_auto(db: Session, tender: Tender, *, actor: User | None = None) -> TenderMonitor | None:
    """Ставит закупку под автоматическое наблюдение после разбора или выгрузки в Bitrix24.

    Исходный слепок — из базы, без заходов на площадку: первая плановая проверка сравнит его
    со свежими данными и не выдаст за изменения то, что уже было известно системе. Снятое
    человеком наблюдение не включается заново."""

    monitor = get_monitor(db, tender.id)
    if monitor is not None:
        return monitor
    now = datetime.now(timezone.utc)
    snapshot = build_snapshot(db, tender)
    if not snapshot["documents"]:
        snapshot["documents_pending"] = True
    monitor = TenderMonitor(
        tender_id=tender.id,
        enabled=True,
        auto=True,
        started_by_id=actor.id if actor else None,
        snapshot=snapshot,
        snapshot_at=now,
        last_checked_at=now,
        checks_count=0,
    )
    db.add(monitor)
    db.flush()
    return monitor


def ensure_for_bitrix(db: Session, tender: Tender, *, actor: User | None = None) -> TenderMonitor | None:
    """Прежняя точка вызова выгрузки; основание наблюдения теперь не только Bitrix24."""

    return ensure_auto(db, tender, actor=actor)


def _auto_finished(db: Session, monitor: TenderMonitor, tender: Tender, now: datetime) -> bool:
    # Закрытая закупка останавливается, только если итогов уже не ждём (`awaiting_results`,
    # раздел 231): «завершена» без протокола и договора проверяется дальше.
    if tender.status in FINAL_STATUSES:
        return not awaiting_results(db, tender, monitor.snapshot or {}, now)
    deadline = tender.application_end
    if deadline is None:
        return False
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    return deadline < now - timedelta(days=AUTO_MONITOR_DAYS_AFTER_DEADLINE)


def enroll_tracked_tenders(db: Session) -> int:
    """Все разобранные и выгруженные закупки без монитора — в следующий проход наблюдения.

    Уже завершённые тоже включаются: `run_all` сначала сделает по ним финальное обновление и
    только потом остановит автонаблюдение. Существующий выключенный монитор не пересоздаётся,
    поэтому ручной отказ от проверок сохраняется."""

    from app.services.tender_service import analyzed_condition

    missing = db.scalars(
        select(Tender)
        .outerjoin(BitrixDealLink, BitrixDealLink.tender_id == Tender.id)
        .outerjoin(TenderMonitor, TenderMonitor.tender_id == Tender.id)
        .where(
            TenderMonitor.tender_id.is_(None),
            or_(BitrixDealLink.deal_id.is_not(None), analyzed_condition()),
        )
    ).all()
    for tender in missing:
        ensure_auto(db, tender)
    db.commit()
    return len(missing)


def enroll_bitrix_tenders(db: Session) -> int:
    """Совместимость со старыми вызовами: набор теперь включает и разобранные закупки."""

    return enroll_tracked_tenders(db)


def _due(monitor: TenderMonitor, now: datetime) -> bool:
    """Пора ли проверять: автоматическое наблюдение — каждый проход, ручное — раз в 6 часов."""

    if monitor.auto or monitor.last_checked_at is None:
        return True
    return monitor.last_checked_at <= now - MANUAL_CHECK_INTERVAL


def next_check_at(monitor: TenderMonitor | None) -> datetime | None:
    """Когда ручное наблюдение проверит закупку в следующий раз (для подписи в интерфейсе)."""

    if monitor is None or not monitor.enabled or monitor.auto or monitor.last_checked_at is None:
        return None
    return monitor.last_checked_at + MANUAL_CHECK_INTERVAL


def run_all(db: Session, *, delay: float = DELAY_BETWEEN_TENDERS_SECONDS) -> dict[str, int]:
    """Плановый проход: обновление, события, затем остановка закрытых закупок.

    Ручное наблюдение проверяется, только если с прошлой проверки прошло 6 часов (`_due`)."""

    from app.services import tender_event_service

    try:
        enroll_tracked_tenders(db)
    except Exception as exc:  # noqa: BLE001 - без новых закупок проверка остальных всё равно нужна
        db.rollback()
        logger.warning(f"Постановка разобранных и выгруженных закупок под наблюдение не удалась: {exc}")
    monitors = list(db.scalars(select(TenderMonitor).where(TenderMonitor.enabled.is_(True))))
    checked = new_events = failed = finished = 0
    started = False
    processed: set[uuid.UUID] = set()
    for monitor in monitors:
        if not _due(monitor, datetime.now(timezone.utc)):
            continue
        tender = db.get(Tender, monitor.tender_id)
        if tender is None:
            continue
        if started:
            time.sleep(delay)
        started = True
        check_succeeded = False
        try:
            new_events += len(check_tender(db, tender))
            checked += 1
            check_succeeded = True
        except Exception as exc:  # noqa: BLE001 - одна закупка не должна останавливать остальные
            db.rollback()
            failed += 1
            logger.warning(f"Проверка закупки {tender.external_id} не удалась: {exc}")
        try:
            tender_event_service.send_pending(db, tender)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.warning(f"Отправка событий {tender.external_id} не удалась: {exc}")
        processed.add(tender.id)
        if check_succeeded and not monitor.enabled:
            # Закрытую закупку `check_tender` уже остановил; события отправлены выше.
            finished += 1
        elif check_succeeded and monitor.auto and _auto_finished(db, monitor, tender, datetime.now(timezone.utc)):
            # Без финального статуса: срок подачи прошёл давно. «Кэш» закупки — её сохранённые
            # карточка, разбор и события; ручной монитор по давности не снимаем.
            monitor.enabled = False
            db.add(monitor)
            db.commit()
            finished += 1
    _send_leftovers(db, done=processed)
    return {"checked": checked, "events": new_events, "failed": failed, "finished": finished}


def _send_leftovers(db: Session, *, done: set[uuid.UUID]) -> int:
    """Очередь событий закупок, которые плановый проход уже не проверяет (02.12.2026, раздел 150).

    Отправка шла только внутри цикла по включённым мониторам. Закрытая закупка останавливает
    наблюдение (раздел 143) — и всё, что осталось у неё в очереди (возвращённое миграцией после
    отказа портала, неотправленное из-за сбоя), не уходило никогда: сделка 2058 — пять событий в
    `pending` с 27.11. Здесь такие закупки отправляются без новой проверки площадки."""

    from app.services import tender_event_service

    waiting = db.scalars(
        select(TenderEvent.tender_id)
        .where(TenderEvent.delivery == EventDelivery.PENDING.value)
        .distinct()
    ).all()
    sent = 0
    for tender_id in waiting:
        if tender_id in done:
            continue
        tender = db.get(Tender, tender_id)
        if tender is None:
            continue
        try:
            sent += (tender_event_service.send_pending(db, tender) or {}).get("sent", 0)
        except Exception as exc:  # noqa: BLE001 - одна закупка не должна останавливать остальные
            db.rollback()
            logger.warning(f"Отправка событий {tender.external_id} не удалась: {exc}")
    return sent
