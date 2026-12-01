"""Отправка событий «Журнала событий» в Bitrix24 (05.11.2026, раздел 84 ARCHITECTURE.md).

События уходят тем же подписанным каналом, что и пакет ИИ-анализа (`bitrix_ai_service`), но
отдельным пакетом: `sections: {}`, `events: [...]`, а актуальные значения — в `deal_fields`
(портал обновляет сделку и пишет историю в журнал). Сделку портал находит по `deal_id`, поэтому
события отправляются только по закупкам, уже выгруженным кнопкой «Загрузить в Битрикс».

Правила отправки:
* события с несогласованным типом (`held`) не отправляются, пока тип не станет согласованным
  в `tender_monitor_service.EVENT_TYPES` (сейчас все наши коды есть в документации Bitrix24 1.7.0);
* в `deal_fields` уходят только поля, которые меняет событие (даты, сумма с валютой, результат
  заявки при `RESULT_CHANGED`) — прочие поля сделки не трогаются;
* технический сбой (нет ответа, 5xx) оставляет события в очереди — уйдут при следующем проходе;
  отказ портала по данным (4xx) переводит события в `error` и сам не повторяется — нужен
  разбор и ручная повторная отправка;
* повторная доставка несёт те же `event_id`, поэтому дубля в журнале портала быть не должно.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.bitrix_deal import BitrixAiRequest, BitrixDealLink
from app.models.log import LogLevel
from app.models.tender import Tender
from app.models.tender_document import TenderDocument
from app.models.tender_event import EventDelivery, TenderEvent
from app.services import bitrix_ai_service as bitrix
from app.services.audit import log_action
from app.services.tender_monitor_service import EVENT_TYPES

# Сколько событий в одном пакете: пакет портала ограничен 5 МБ, а события короткие, но
# значения обеспечения и названия документов бывают длинными.
MAX_EVENTS_PER_PACKAGE = 100


def _z(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


_DATE_TYPES = {
    "APPLICATION_END_CHANGED",
    "AUCTION_DATE_CHANGED",
    "REBID_DATE_CHANGED",
    "RESULT_DATE_CHANGED",
}


def _typed(event_type: str, value: str | None) -> Any:
    """Значение в форме, которую просит Bitrix24: дата — RFC 3339 с секундами и поясом, НМЦК —
    число без пробелов и валюты, остальное — текст, неизвестное — JSON null (не «null», не 0)."""

    if value is None:
        return None
    if event_type in _DATE_TYPES:
        try:
            return datetime.fromisoformat(value).isoformat(timespec="seconds")
        except ValueError:
            return value
    if event_type == "AMOUNT_CHANGED":
        try:
            number = Decimal(value)
        except InvalidOperation:
            return None
        return int(number) if number == number.to_integral_value() else float(number)
    return value


def event_out(event: TenderEvent, *, single_card: bool = False) -> dict[str, Any]:
    """Событие в формате `events[]` портала. `old_value` и `new_value` передаются всегда (по
    договорённости обмена), `effective_at` — только если известен; остальные пустые поля
    опускаются. Содержимое не должно меняться между повторами: тот же `event_id` с другим
    телом портал отклоняет."""

    data = {
        "event_id": event.event_id,
        "event_type": event.event_type,
        "title": event.title,
        # Карточка `SINGLE` (заведена до лотовых сделок) — всё, и события лотов, относится к ней.
        "scope": "PROCEDURE" if single_card else event.scope,
        "lot_number": event.lot_number if event.scope == "LOT" and not single_card else None,
        "detected_at": _z(event.detected_at),
        "effective_at": event.effective_at.isoformat(timespec="seconds") if event.effective_at else None,
        "source_document": (event.source_document or None) and event.source_document[:500],
        "source_url": (event.source_url or None) and event.source_url[:2000],
        "source_version": event.source_version,
        "note": event.note,
        "data": event.data or None,
        "supersedes_event_id": event.supersedes_event_id,
    }
    out = {key: value for key, value in data.items() if value not in (None, "")}
    out["old_value"] = _typed(event.event_type, event.old_value)
    out["new_value"] = _typed(event.event_type, event.new_value)
    return out


# Поля сделки, которые обновляет событие: только свои. Прежде пакет нёс все `deal_fields`, и
# вместе с событием уходил бы, например, `result_status` — а он мог быть уже подтверждён
# сотрудником портала (Bitrix24: изменение статуса процедуры не должно стирать результат).
_EVENT_DEAL_FIELDS: dict[str, tuple[str, ...]] = {
    "APPLICATION_END_CHANGED": ("application_end",),
    "AUCTION_DATE_CHANGED": ("auction_date",),
    "REBID_DATE_CHANGED": ("rebid_date",),
    "RESULT_DATE_CHANGED": ("result_date",),
    "AMOUNT_CHANGED": ("amount", "currency"),
    # Результат нашей заявки — только своим событием (пример `events_06` Bitrix24, раздел 96).
    "RESULT_CHANGED": ("result_status",),
}


def event_deal_fields(db: Session, tender: Tender, events: list[TenderEvent]) -> dict[str, Any]:
    full = bitrix.build_deal_fields(db, tender)
    wanted = {name for event in events for name in _EVENT_DEAL_FIELDS.get(event.event_type, ())}
    fields = {name: full[name] for name in wanted if name in full}
    # После победы сумма сделки — договорная, НМЦК её затирать не должна: событие уходит, поле нет.
    if full.get("result_status") == "WIN":
        fields.pop("amount", None)
        fields.pop("currency", None)
    return fields


def event_document_rows(db: Session, tender: Tender, events: list[TenderEvent]) -> list[dict[str, Any]]:
    """Строки `procurement_document` для событий о документах: в примерах Bitrix24 (events_09)
    публикация протокола сопровождается строкой документа во вкладке «Документы». Строки
    обновляются по постоянному ключу, прежние редакции не пропадают (`full_snapshot: false`)."""

    urls = {e.field_key[4:] for e in events if e.field_key.startswith("doc:")}
    if not urls:
        return []
    docs = db.scalars(
        select(TenderDocument).where(TenderDocument.tender_id == tender.id, TenderDocument.source_url.in_(urls))
    )
    published = {e.field_key[4:]: e.effective_at for e in events if e.field_key.startswith("doc:")}
    return [bitrix.document_row(tender, doc, published.get(doc.source_url)) for doc in docs]


def event_sections(db: Session, tender: Tender, events: list[TenderEvent]) -> dict[str, Any]:
    sections: dict[str, Any] = {}
    if rows := event_document_rows(db, tender, events):
        sections["documents"] = rows
    # Изменение позиций/ТЗ: вместе с событием уходят актуальные строки позиций, чтобы портал
    # обновил данные, а не только журнал (23.11.2026). Строки обновляются по постоянному ключу
    # (номер позиции в спецификации); для события одного лота — только позиции этого лота.
    changed = [e for e in events if e.event_type == "TECHNICAL_REQUIREMENT_CHANGED" and e.field_key == "positions"]
    if changed:
        lots = {e.lot_number for e in changed if e.scope == "LOT"}
        scope_all = any(e.scope != "LOT" for e in changed)
        rows = bitrix.position_rows(db, tender)
        if not scope_all:
            rows = [r for r in rows if r["data"].get("lot_number") in lots]
        if rows:
            sections["technical_specification"] = rows
    if any(e.event_type in ("PROTOCOL_PUBLISHED", "RESULT_CHANGED") for e in events):
        result: dict[str, list[dict[str, Any]]] = {"participants_prices": []}
        if bitrix.protocol_rows(db, tender, result):
            sections["participants_prices"] = result["participants_prices"]
    if any((e.data or {}).get("decision_form") or (e.data or {}).get("relation") for e in events):
        # Полный текст решения ФАС и подтверждённая повторная закупка уходят сразу с событием,
        # не ждут следующего полного снимка анализа (пп. 42–43, 47).
        from app.services import bitrix_extra_rows

        extra: dict[str, list[dict[str, Any]]] = {"fas": [], "documents": []}
        bitrix_extra_rows.complaint_rows(db, tender, extra)
        for name, rows in extra.items():
            if rows:
                sections.setdefault(name, []).extend(rows)
    return sections


def build_events_payload(
    db: Session,
    tender: Tender,
    events: list[TenderEvent],
    *,
    request_id: str | None = None,
    lot: dict[str, Any] | None = None,
    card_type: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    if card_type is None and lot is None:
        card_type = bitrix.linked_record_type(db, tender)
    single_card = lot is None and card_type == "SINGLE"
    # Пакет событий лота (23.11.2026): сделку лота портал ищет по `lookup` (deal_id = 0), поля
    # сделки не трогаем — даты и сумма относятся к процедуре, а не к лоту.
    if lot is None and any(event.event_type == "AMOUNT_CHANGED" for event in events):
        # НДС перечитываем до суммы: полный повторный анализ ставится позже и не должен оставить
        # в событии прежний `price_vat` (п. 96).
        from app.services.price_vat_service import refresh

        refresh(db, tender)
    fields = {} if lot is not None else event_deal_fields(db, tender, events)
    payload = {
        "schema_version": bitrix.SCHEMA_VERSION,
        "request_id": request_id or f"sova-{uuid.uuid4()}",
        "deal_id": 0 if lot is not None else bitrix._deal_id(db, tender),  # noqa: SLF001
        "analysis_id": f"sova-evt-{tender.id.hex[:12]}-{now:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}",
        "generated_at": _z(now),
        "full_snapshot": False,
        "lookup": bitrix.build_lookup(db, tender, lot, card_type=card_type),
        "deal_fields": fields,
        # Для журнала без изменений анализа — пустые разделы; документы — только по событиям о
        # них, участники и итог — по событиям о протоколе и результате.
        "sections": event_sections(db, tender, events),
        "events": [event_out(event, single_card=single_card) for event in events],
    }
    # Цена закупки ушла в `amount` — вид цены и НДС идут с ней (API_CHANGE 17.11.2026, п. 4).
    if "amount" in fields:
        pricing = bitrix.build_pricing(tender)
        if pricing:
            payload["pricing"] = pricing
    return payload


def pending_events(db: Session, tender_id: uuid.UUID) -> list[TenderEvent]:
    """События к отправке: ждущие и задержанные, чей тип с тех пор стал согласованным."""

    rows = db.scalars(
        select(TenderEvent)
        .where(
            TenderEvent.tender_id == tender_id,
            TenderEvent.delivery.in_([EventDelivery.PENDING.value, EventDelivery.HELD.value]),
        )
        .order_by(TenderEvent.detected_at, TenderEvent.created_at)
    )
    return [event for event in rows if EVENT_TYPES.get(event.event_type, False)][:MAX_EVENTS_PER_PACKAGE]


def preview(db: Session, tender: Tender) -> dict[str, Any]:
    events = pending_events(db, tender.id)
    payload = build_events_payload(db, tender, events)
    return {"payload": payload, "events_count": len(events)}


def send_pending(
    db: Session,
    tender: Tender,
    *,
    actor_id: uuid.UUID | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Отправляет накопленные события закупки одним пакетом. Возвращает итог для интерфейса:
    `sent`/`skipped`/`error` и пояснение."""

    events = pending_events(db, tender.id)
    if not events:
        return {"status": "empty", "sent": 0, "detail": "Нет событий к отправке."}
    settings = bitrix._settings(db)  # noqa: SLF001
    if not settings.ai_push_enabled:
        return {
            "status": "skipped",
            "sent": 0,
            "detail": "Отправка в Bitrix24 выключена («Приложения → Bitrix24»). События накоплены.",
        }
    if bitrix._deal_id(db, tender) <= 0:  # noqa: SLF001
        return {
            "status": "skipped",
            "sent": 0,
            "detail": "Закупка ещё не выгружена в Bitrix24 — сначала «Загрузить в Битрикс».",
        }

    for event in events:  # задержанные с согласованным теперь типом возвращаются в очередь
        event.delivery = EventDelivery.PENDING.value
    # События отдельных лотов многолотовой закупки — своими пакетами на сделки лотов; события
    # процедуры и закупки с одним лотом — на общую карточку.
    # Сделка заведена одиночной карточкой (до лотовых сделок, 22.11.2026) — сделок лотов у неё
    # нет, и все события идут на неё: иначе портал отвечает IDENTITY_EVENT_SCOPE_CONFLICT.
    card_type = bitrix.linked_record_type(db, tender)
    all_lots = bitrix.procedure_lots(db, tender)
    lots = {item["lot_number"]: item for item in all_lots} if len(all_lots) > 1 and card_type != "SINGLE" else {}
    groups: list[tuple[dict[str, Any] | None, list[TenderEvent]]] = []
    common = [e for e in events if not (e.scope == "LOT" and e.lot_number in lots)]
    if common:
        groups.append((None, common))
    for number, lot in lots.items():
        mine = [e for e in events if e.scope == "LOT" and e.lot_number == number]
        if mine:
            groups.append((lot, mine))
    results = [_send_group(db, tender, group, lot, settings, actor_id, transport) for lot, group in groups]
    failed = [r for r in results if r["status"] != "sent"]
    sent = sum(r["sent"] for r in results)
    return {
        "status": "sent" if not failed else "error",
        "sent": sent,
        "detail": "; ".join(r["detail"] for r in failed if r.get("detail")) or None,
        "request_id": results[0].get("request_id") if results else None,
        "http_status": (failed or results)[0].get("http_status") if results else None,
    }


def _send_group(
    db: Session,
    tender: Tender,
    events: list[TenderEvent],
    lot: dict[str, Any] | None,
    settings: Any,
    actor_id: uuid.UUID | None,
    transport: httpx.BaseTransport | None,
) -> dict[str, Any]:
    payload = build_events_payload(db, tender, events, lot=lot)
    body = bitrix.serialize(payload)
    if len(body) > bitrix.MAX_BODY_BYTES:
        return {"status": "error", "sent": 0, "detail": "Пакет событий больше предела портала 5 МБ."}

    record = BitrixAiRequest(
        tender_id=tender.id,
        request_id=payload["request_id"],
        analysis_id=payload["analysis_id"],
        deal_id_sent=payload["deal_id"],
        full_snapshot=False,
        items_count=len(events),
        body=body.decode("utf-8"),
        sent_by_id=actor_id,
    )
    db.add(record)
    bitrix._post(settings, record, transport)  # noqa: SLF001

    now = datetime.now(timezone.utc)
    if record.accepted:
        for event in events:
            event.delivery = EventDelivery.SENT.value
            event.request_id = record.request_id
            event.sent_at = now
            event.error = None
        if record.deal_id and lot is None:  # связь закупки — со сделкой общей карточки
            link = db.get(BitrixDealLink, tender.id) or BitrixDealLink(tender_id=tender.id)
            link.deal_id = record.deal_id
            link.pushed_at = record.sent_at
            link.last_error = None
            db.merge(link)
    else:
        # 4xx — ошибка данных: повтор тем же телом не поможет, автоматически не повторяем.
        data_error = record.http_status is not None and record.http_status < 500
        for event in events:
            event.delivery = EventDelivery.ERROR.value if data_error else EventDelivery.PENDING.value
            event.error = record.error
    log_action(
        db,
        component="monitoring",
        action=f"push_bitrix24_events:{tender.external_id}",
        result="success" if record.accepted else "error",
        level=LogLevel.INFO if record.accepted else LogLevel.WARNING,
        details=(
            f"request_id {record.request_id}, событий {len(events)}"
            + ("" if record.accepted else f": {record.error}")
        ),
        user_id=actor_id,
    )
    db.commit()
    return {
        "status": "sent" if record.accepted else "error",
        "sent": len(events) if record.accepted else 0,
        "detail": None if record.accepted else record.error,
        "request_id": record.request_id,
        "http_status": record.http_status,
    }


def retry_errors(db: Session, tender: Tender) -> int:
    """Возвращает отклонённые порталом события в очередь (после того как причину разобрали)."""

    rows = list(
        db.scalars(
            select(TenderEvent).where(
                TenderEvent.tender_id == tender.id, TenderEvent.delivery == EventDelivery.ERROR.value
            )
        )
    )
    for event in rows:
        event.delivery = EventDelivery.PENDING.value
    db.commit()
    return len(rows)
