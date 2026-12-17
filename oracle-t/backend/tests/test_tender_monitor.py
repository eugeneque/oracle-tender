"""Отслеживание изменений по закупкам и события для Bitrix24 (05.11.2026).

Сеть не используется: сравнение слепков — чистая функция, проверка закупки идёт с
`refresh=False` (площадки не опрашиваются), портал играет `httpx.MockTransport`.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy import select

from app.models.bitrix_deal import BitrixDealLink
from app.models.source import Source
from app.models.tender import Tender
from app.models.tender_document import TenderDocument
from app.models.tender_event import EventDelivery, TenderEvent
from app.services import bitrix_ai_service, tender_event_service, tender_monitor_service as monitor
from app.services.tender_monitor_service import diff_snapshots

URL = "https://b24.example.test/local/tools/tender_ai_analysis/integration/receive.php"
SECRET = "test-secret-0123456789abcdef"


def _snap(**fields):
    base = {
        "fields": {
            "application_end": "2026-11-20T10:00+03:00",
            "auction_date": None,
            "rebid_date": None,
            "result_date": None,
            "price": "1000000.00",
            "status": "collecting_bids",
        },
        "security": {},
        "documents": {},
    }
    for key, value in fields.pop("fields", {}).items():
        base["fields"][key] = value
    base.update(fields)
    return base


def _types(changes):
    return [c["event_type"] for c in changes]


def test_no_changes_no_events():
    assert diff_snapshots(_snap(), _snap()) == []


def test_deadline_change_compares_instants_not_strings():
    same_instant = _snap(fields={"application_end": "2026-11-20T07:00+00:00"})
    assert diff_snapshots(_snap(), same_instant) == []
    moved = diff_snapshots(_snap(), _snap(fields={"application_end": "2026-11-25T10:00+03:00"}))
    assert _types(moved) == ["APPLICATION_END_CHANGED"]
    assert moved[0]["old_value"] == "2026-11-20T10:00+03:00"
    assert moved[0]["new_value"] == "2026-11-25T10:00+03:00"
    assert "effective_at" not in moved[0]  # дату торгов вместо неё не подставляем


def test_auction_first_scheduled_then_moved_use_one_code():
    first = diff_snapshots(_snap(), _snap(fields={"auction_date": "2026-11-27T11:00+03:00"}))
    assert _types(first) == ["AUCTION_DATE_CHANGED"] and first[0]["old_value"] is None
    assert first[0]["note"]  # старого значения нет — причина в note
    moved = diff_snapshots(
        _snap(fields={"auction_date": "2026-11-27T11:00+03:00"}),
        _snap(fields={"auction_date": "2026-11-28T11:00+03:00"}),
    )
    assert _types(moved) == ["AUCTION_DATE_CHANGED"] and moved[0]["old_value"]


def test_vanished_date_is_not_an_event():
    old = _snap(fields={"auction_date": "2026-11-27T11:00+03:00"})
    assert diff_snapshots(old, _snap()) == []


def test_rebid_price_status_and_security():
    changes = diff_snapshots(
        _snap(),
        _snap(
            fields={"rebid_date": "2026-12-01T09:00+03:00", "price": "900000.00", "status": "cancelled", "currency": "RUB"},
            security={"Размер обеспечения заявки": "5%", "Размер обеспечения исполнения контракта": "10%"},
        ),
    )
    assert sorted(_types(changes)) == [
        "AMOUNT_CHANGED",
        "PROCEDURE_CANCELLED",
        "REBID_DATE_CHANGED",
        "SECURITY_CHANGED",
        "SECURITY_CHANGED",
    ]
    kinds = {c["data"]["security_kind"] for c in changes if c["event_type"] == "SECURITY_CHANGED"}
    assert kinds == {"APPLICATION", "CONTRACT"}  # заявка и контракт — отдельными событиями
    assert next(c for c in changes if c["event_type"] == "AMOUNT_CHANGED")["data"] == {"currency": "RUB"}
    # Число в другом написании — не изменение.
    assert diff_snapshots(_snap(), _snap(fields={"price": "1000000"})) == []


def test_other_status_is_general_status_event():
    changes = diff_snapshots(_snap(), _snap(fields={"status": "evaluation"}))
    assert _types(changes) == ["PROCEDURE_STATUS_CHANGED"]


def test_documents_classified_by_kind():
    old = _snap(
        documents={
            "u/contract1": {"name": "Проект контракта.docx", "class": "contract"},
            "u/tz1": {"name": "ТЗ.docx", "class": "tz_description"},
        }
    )
    new = _snap(
        documents={
            **old["documents"],
            "u/contract2": {"name": "Проект контракта (ред.2).docx", "class": "contract"},
            "u/tz2": {"name": "ТЗ.docx", "class": "tz_description"},
            "u/prot": {"name": "Протокол подведения итогов.pdf", "class": "protocol"},
            "u/prot2": {"name": "Протокол рассмотрения заявок.pdf", "class": "protocol"},
            "u/clar": {"name": "Разъяснения положений документации.docx", "class": "other"},
            "u/other": {"name": "Приложение 5.xlsx", "class": "other"},
            "u/same": {"name": "Приложение 5.xlsx", "class": "other"},
        }
    )
    by_url = {c["source_url"]: c for c in diff_snapshots(old, new)}
    assert by_url["u/contract2"]["event_type"] == "CONTRACT_CHANGED"
    assert by_url["u/tz2"]["event_type"] == "TECHNICAL_REQUIREMENT_CHANGED"
    assert by_url["u/tz2"]["note"] and "редакция" in by_url["u/tz2"]["note"]
    assert by_url["u/prot"]["event_type"] == "PROTOCOL_PUBLISHED"
    assert by_url["u/prot"]["data"]["is_final"] is True
    assert by_url["u/prot2"]["data"]["is_final"] is None  # итоговость по названию не определить
    assert by_url["u/clar"]["event_type"] == "CLARIFICATION_PUBLISHED"
    assert by_url["u/clar"]["old_value"] is None
    assert by_url["u/other"]["event_type"] == "DOCUMENT_ADDED"
    assert "u/contract1" not in by_url


def test_first_contract_is_added_document_not_new_edition():
    new = _snap(documents={"u/c": {"name": "Проект контракта.docx", "class": "contract"}})
    assert _types(diff_snapshots(_snap(), new)) == ["DOCUMENT_ADDED"]


def test_replaced_document_with_same_name():
    old = _snap(documents={"u/a": {"name": "Приложение.xlsx", "class": "other"}})
    new = _snap(documents={**old["documents"], "u/b": {"name": "Приложение.xlsx", "class": "other"}})
    (change,) = diff_snapshots(old, new)
    assert change["event_type"] == "DOCUMENT_REPLACED" and change["old_value"] == "Приложение.xlsx"


def test_disappeared_document_is_not_reported():
    old = _snap(documents={"u/a": {"name": "a.docx", "class": "other"}})
    assert diff_snapshots(old, _snap()) == []
    assert diff_snapshots(old, _snap(documents={"u/b": {"name": "b.docx", "class": "other"}})) == [
        c for c in diff_snapshots(old, _snap(documents={"u/b": {"name": "b.docx", "class": "other"}}))
        if c["event_type"] == "DOCUMENT_ADDED"
    ]


# --- с базой -----------------------------------------------------------------------------------


def _tender(db) -> Tender:
    source = Source(key=f"mon_{uuid.uuid4().hex[:8]}", name="ЕИС", url="https://example.test", type="eis")
    db.add(source)
    db.flush()
    tender = Tender(
        source_id=source.id,
        external_id=f"3261{uuid.uuid4().int % 10**7:07d}",
        title="Поставка счётчиков",
        currency="RUB",
        price=Decimal("1000000"),
        status="collecting_bids",
    )
    db.add(tender)
    db.flush()
    return tender


def test_baseline_then_changes_become_events_with_chain(db_session, client, admin_user):
    tender = _tender(db_session)
    db_session.add(monitor.TenderMonitor(tender_id=tender.id))
    db_session.flush()

    assert monitor.check_tender(db_session, tender, refresh=False) == []  # исходный слепок
    assert monitor.get_monitor(db_session, tender.id).snapshot_at is not None

    tender.price = Decimal("900000")
    db_session.add(
        TenderDocument(
            tender_id=tender.id,
            file_name="Разъяснения.docx",
            source_url="https://example.test/clar.docx",
            document_class="other",
        )
    )
    db_session.flush()
    events = monitor.check_tender(db_session, tender, refresh=False)
    by_type = {e.event_type: e for e in events}
    assert set(by_type) == {"AMOUNT_CHANGED", "CLARIFICATION_PUBLISHED"}
    assert all(e.delivery == EventDelivery.PENDING.value for e in events)
    assert monitor.check_tender(db_session, tender, refresh=False) == []  # повтор — без дублей

    tender.price = Decimal("800000")
    db_session.flush()
    again = monitor.check_tender(db_session, tender, refresh=False)
    assert again[0].supersedes_event_id == by_type["AMOUNT_CHANGED"].event_id
    assert again[0].event_id != by_type["AMOUNT_CHANGED"].event_id


class _Receiver:
    def __init__(self, status_code: int = 202) -> None:
        self.bodies: list[dict] = []
        self.status_code = status_code

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        if self.status_code >= 400:
            return httpx.Response(self.status_code, json={"ok": False, "error": {"message": "плохо"}})
        return httpx.Response(self.status_code, json={"ok": True, "result": {"deal_id": 1984}})


def _ready(db, admin, tender, *, with_deal: bool = True):
    bitrix_ai_service.update_settings(
        db, {"receiver_url": URL, "secret": SECRET, "push_enabled": True}, actor=admin
    )
    if with_deal:
        db.add(BitrixDealLink(tender_id=tender.id, deal_id=1984))
    db.add(monitor.TenderMonitor(tender_id=tender.id))
    db.flush()
    monitor.check_tender(db, tender, refresh=False)
    tender.application_end = None
    tender.price = Decimal("900000")
    db.add(
        TenderDocument(
            tender_id=tender.id,
            file_name="Протокол.pdf",
            source_url="https://example.test/p.pdf",
            document_class="protocol",
        )
    )
    db.flush()
    return monitor.check_tender(db, tender, refresh=False)


def test_send_payload_matches_portal_profile(db_session, client, admin_user):
    tender = _tender(db_session)
    tender.application_end = datetime(2026, 11, 20, 7, 0, tzinfo=timezone.utc)
    _ready(db_session, admin_user, tender)
    receiver = _Receiver()

    result = tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))

    assert result["status"] == "sent" and result["sent"] == 2
    body = receiver.bodies[0]
    assert body["deal_id"] == 1984 and body["schema_version"] == 2
    # Раздел документов — только по событию о документе (протокол); анализ не трогается.
    assert list(body["sections"]) == ["documents"]
    (doc_row,) = body["sections"]["documents"]
    assert doc_row["type"] == "procurement_document" and doc_row["data"]["file_name"] == "Протокол.pdf"
    assert body["full_snapshot"] is False
    events = {e["event_type"]: e for e in body["events"]}
    assert set(events) == {"AMOUNT_CHANGED", "PROTOCOL_PUBLISHED"}
    amount = events["AMOUNT_CHANGED"]
    # НМЦК — числом, оба значения присутствуют, валюта в data; дата — с секундами и поясом.
    assert amount["old_value"] == 1000000 and amount["new_value"] == 900000
    assert amount["data"] == {"currency": "RUB"} and amount["scope"] == "PROCEDURE"
    protocol = events["PROTOCOL_PUBLISHED"]
    assert protocol["old_value"] is None and "old_value" in protocol
    assert protocol["new_value"] == "Протокол.pdf" and protocol["source_url"] == "https://example.test/p.pdf"
    assert "lot_number" not in protocol and "effective_at" not in protocol
    assert protocol["event_id"].startswith("sova-evt-")
    # В сделку — только поля самих событий: сумма и валюта, а с протоколом — статус процедуры
    # (раздел 151); результат заявки и прочее не трогаются.
    assert set(body["deal_fields"]) == {"amount", "currency", "procedure_status"}
    assert body["deal_fields"]["amount"] == 900000
    assert {e.delivery for e in db_session.query(TenderEvent).filter_by(tender_id=tender.id)} == {"sent"}
    assert tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))["status"] == "empty"
    assert len(receiver.bodies) == 1


def test_dates_are_rfc3339_with_seconds():
    from app.services.tender_event_service import _typed

    assert _typed("AUCTION_DATE_CHANGED", "2026-11-27T11:00+03:00") == "2026-11-27T11:00:00+03:00"
    assert _typed("AMOUNT_CHANGED", "12500000.50") == 12500000.5
    assert _typed("AMOUNT_CHANGED", None) is None
    assert _typed("SECURITY_CHANGED", "5%") == "5%"


def test_amount_not_sent_to_deal_after_win(db_session, client, admin_user, monkeypatch):
    tender = _tender(db_session)
    _ready(db_session, admin_user, tender)
    monkeypatch.setattr(bitrix_ai_service, "_result_status", lambda db, t: "WIN")
    receiver = _Receiver()

    tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))

    body = receiver.bodies[0]
    assert "amount" not in body["deal_fields"] and "currency" not in body["deal_fields"]
    assert any(e["event_type"] == "AMOUNT_CHANGED" for e in body["events"])  # журнал остаётся


def test_unagreed_event_is_held_until_type_agreed(db_session, client, admin_user, monkeypatch):
    tender = _tender(db_session)
    monkeypatch.setitem(monitor.EVENT_TYPES, "AMOUNT_CHANGED", False)
    _ready(db_session, admin_user, tender)
    receiver = _Receiver()

    tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))
    states = {e.event_type: e.delivery for e in db_session.query(TenderEvent).filter_by(tender_id=tender.id)}
    assert states == {"PROTOCOL_PUBLISHED": "sent", "AMOUNT_CHANGED": "held"}

    monkeypatch.setitem(monitor.EVENT_TYPES, "AMOUNT_CHANGED", True)
    result = tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))
    assert result["sent"] == 1
    assert receiver.bodies[1]["events"][0]["event_type"] == "AMOUNT_CHANGED"


def test_resend_keeps_event_content_identical(db_session, client, admin_user):
    """Тот же event_id с другим содержимым портал отклоняет (409): повтор не должен менять тело."""

    tender = _tender(db_session)
    _ready(db_session, admin_user, tender)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("нет связи")

    tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(down))
    receiver = _Receiver()
    tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))
    first = {e.event_id: e for e in db_session.query(TenderEvent).filter_by(tender_id=tender.id)}
    sent = {e["event_id"]: e for e in receiver.bodies[0]["events"]}
    for event_id, payload in sent.items():
        assert payload == tender_event_service.event_out(first[event_id])


def test_no_send_without_deal_or_when_disabled(db_session, client, admin_user):
    tender = _tender(db_session)
    _ready(db_session, admin_user, tender, with_deal=False)
    receiver = _Receiver()
    result = tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))
    assert result["status"] == "skipped" and "Загрузить в Битрикс" in result["detail"]
    assert receiver.bodies == []

    bitrix_ai_service.update_settings(db_session, {"push_enabled": False}, actor=admin_user)
    db_session.add(BitrixDealLink(tender_id=tender.id, deal_id=1984))
    db_session.flush()
    result = tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))
    assert result["status"] == "skipped" and "выключена" in result["detail"]


def test_portal_rejection_is_not_retried_automatically(db_session, client, admin_user):
    tender = _tender(db_session)
    _ready(db_session, admin_user, tender)
    receiver = _Receiver(400)

    result = tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))
    assert result["status"] == "error"
    event = db_session.query(TenderEvent).filter_by(tender_id=tender.id, event_type="PROTOCOL_PUBLISHED").one()
    assert event.delivery == EventDelivery.ERROR.value and "HTTP 400" in event.error
    assert tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))["status"] == "empty"

    assert tender_event_service.retry_errors(db_session, tender) == 2


def test_network_failure_keeps_events_queued(db_session, client, admin_user):
    tender = _tender(db_session)
    _ready(db_session, admin_user, tender)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("нет связи")

    result = tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(down))
    assert result["status"] == "error"
    event = db_session.query(TenderEvent).filter_by(tender_id=tender.id, event_type="PROTOCOL_PUBLISHED").one()
    assert event.delivery == EventDelivery.PENDING.value


def test_api_state_and_guard(client, admin_token, db_session):
    headers = {"Authorization": f"Bearer {admin_token}"}
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        tender = _tender(db)
        db.commit()
        tender_id = str(tender.id)
    state = client.get(f"/tenders/{tender_id}/monitoring", headers=headers)
    assert state.status_code == 200
    assert state.json()["enabled"] is False and state.json()["events"] == []
    # Проверка закупки, не поставленной под наблюдение, — понятный отказ, а не 500.
    assert client.post(f"/tenders/{tender_id}/monitoring/check", headers=headers).status_code == 409
    assert client.get(f"/tenders/{uuid.uuid4()}/monitoring", headers=headers).status_code == 404
    assert client.get("/monitoring", headers=headers).status_code == 200


# --- файл «изменения в ТТ» и пересчёт разбора (раздел 118) ---------------------------------------


def test_tz_change_file_is_classified_and_reported_as_tz_edition():
    from app.services.document_service import classify_document

    name = "ДоЗ_34001_ИЗМ_внесение изменений в ТТ.zip"
    assert classify_document(name) == "tz_description"
    assert classify_document("Изменения в ТЗ.docx") == "tz_description"
    assert classify_document("Уведомление об изменении №1.pdf") == "other"
    assert classify_document("Ответ на запрос №3.zip") == "other"

    new = _snap(documents={"u/izm": {"name": name, "class": "tz_description"}})
    (change,) = diff_snapshots(_snap(), new)
    assert change["event_type"] == "TECHNICAL_REQUIREMENT_CHANGED"


def test_new_documents_queue_full_review_and_bitrix_push(db_session, monkeypatch):
    tender = _tender(db_session)
    db_session.add(BitrixDealLink(tender_id=tender.id, deal_id=1984))
    db_session.flush()
    queued: list[dict] = []
    monkeypatch.setattr("app.core.jobs.enqueue", lambda db, **kw: queued.append(kw))
    monkeypatch.setattr(monitor, "analysis_outdated_events", lambda db, t, among=None: list(among or []))

    def event(kind):
        return TenderEvent(
            tender_id=tender.id, event_id=f"e-{uuid.uuid4().hex}", event_type=kind, field_key="doc:x",
            title="t", detected_at=datetime.now(timezone.utc),
        )

    monitor._schedule_reanalysis(db_session, tender, [event("AMOUNT_CHANGED")])
    assert len(queued) == 1  # п. 96: при изменении цены перечитываем НДС и пакет
    monitor._schedule_reanalysis(db_session, tender, [event("TECHNICAL_REQUIREMENT_CHANGED")])
    assert len(queued) == 2
    assert queued[0]["kind"].value == "tender_full_review" and queued[0]["actor"] is None
    assert queued[0]["payload"]["push_bitrix_tender_id"] == str(tender.id)

    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "monitor_auto_reanalyze", False)
    monitor._schedule_reanalysis(db_session, tender, [event("DOCUMENT_ADDED")])
    assert len(queued) == 2  # выключено настройкой


def test_positions_relabelled_by_new_review_are_not_a_change():
    """Раздел 225 (32616607415): повторный разбор разложил те же позиции по лотам и
    перенумеровал — это не изменение спецификации. Другое количество — изменение."""

    old = {
        "1. Трансформатор тока (коэффициент трансформации 30/5)": "48",
        "1. Прибор учета электрической энергии однофазный 5-80А": "52585",
        "1. Прибор учета электрической энергии трехфазный 5-10А": "1242",
    }
    new = {
        "1. Прибор учета электрической энергии однофазный 5-80А": "52585",
        "1. Прибор учёта электрической энергии трехфазный 5-10А (лот 3)": "1242",
        "2. Трансформатор тока (коэффициент трансформации 30/5) (лот 4)": "48",
    }
    assert diff_snapshots(_snap(positions=old), _snap(positions=new)) == []
    changed = {**new, "2. Трансформатор тока (коэффициент трансформации 30/5) (лот 4)": "50"}
    (change,) = diff_snapshots(_snap(positions=old), _snap(positions=changed))
    assert change["event_type"] == "TECHNICAL_REQUIREMENT_CHANGED"


def test_positions_event_does_not_queue_another_review(db_session, monkeypatch):
    """Позиции — итог разбора: их изменение не ставит следующий разбор (петля, раздел 225)."""

    tender = _tender(db_session)
    db_session.add(BitrixDealLink(tender_id=tender.id, deal_id=1985))
    db_session.flush()
    queued: list[dict] = []
    monkeypatch.setattr("app.core.jobs.enqueue", lambda db, **kw: queued.append(kw))
    monkeypatch.setattr(monitor, "analysis_outdated_events", lambda db, t, among=None: list(among or []))
    event = TenderEvent(
        tender_id=tender.id, event_id=f"e-{uuid.uuid4().hex}", event_type="TECHNICAL_REQUIREMENT_CHANGED",
        field_key="positions", title="Изменился состав или количество позиций", detected_at=datetime.now(timezone.utc),
    )
    monitor._schedule_reanalysis(db_session, tender, [event])
    assert queued == []


def test_push_after_review_sends_full_snapshot_as_deal_owner(db_session, admin_user, monkeypatch):
    tender = _tender(db_session)
    db_session.add(BitrixDealLink(tender_id=tender.id, deal_id=1984, pushed_by_id=admin_user.id))
    db_session.flush()
    calls: list[dict] = []
    monkeypatch.setattr(bitrix_ai_service, "send", lambda db, t, **kw: calls.append(kw) or {})
    assert "отправлена" in monitor.push_after_review(db_session, tender.id)
    assert calls[0]["full_snapshot"] is True and calls[0]["actor"].id == admin_user.id


def test_lot_events_go_to_lot_deal_package(db_session, client, admin_user):
    """23.11.2026: событие одного лота многолотовой закупки — отдельным пакетом на сделку лота
    (deal_id 0 + lookup.lot_number); событие процедуры — на общую карточку."""

    from app.models.tender_card import TenderCard
    from app.models.tender_event import TenderEvent

    tender = _tender(db_session)
    _ready(db_session, admin_user, tender)
    card = db_session.get(TenderCard, tender.id) or TenderCard(tender_id=tender.id, payload={})
    card.payload = {
        **(card.payload or {}),
        "tables": {"lots": {"headers": ["Номер, наименование лота"], "rows": [
            ["1 Лот один", "Нет", "Цена: 1 ₽"], ["2 Лот два", "Нет", "Цена: 2 ₽"]]}},
    }
    db_session.merge(card)
    db_session.add(TenderEvent(
        tender_id=tender.id, event_id="sova-evt-lot2", event_type="TECHNICAL_REQUIREMENT_CHANGED",
        field_key="positions", title="Изменилось количество в лоте 2", scope="LOT", lot_number="2",
        detected_at=datetime(2026, 11, 23, 7, 0, tzinfo=timezone.utc), delivery="pending",
    ))
    db_session.flush()
    receiver = _Receiver()

    result = tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))

    assert result["status"] == "sent"
    lot_bodies = [b for b in receiver.bodies if b["lookup"].get("lot_number") == "2"]
    (lot_body,) = lot_bodies
    assert lot_body["deal_id"] == 0 and lot_body["deal_fields"] == {}
    assert [e["event_id"] for e in lot_body["events"]] == ["sova-evt-lot2"]
    common = [b for b in receiver.bodies if b is not lot_body]
    assert common and all("lot_number" not in b["lookup"] and b["deal_id"] == 1984 for b in common)
    assert all(e["event_id"] != "sova-evt-lot2" for b in common for e in b["events"])


def test_single_card_deal_gets_all_events_even_if_tender_turned_multi_lot(db_session, client, admin_user):
    """01.12.2026, сделка 2058: заведена одиночной карточкой (до лотовых сделок), а закупка
    многолотовая. Портал отклонял события, адресованные общей карточке процедуры
    (IDENTITY_EVENT_SCOPE_CONFLICT). Теперь все события — на эту карточку как на SINGLE."""

    import json

    from app.models.bitrix_deal import BitrixAiRequest
    from app.models.tender_card import TenderCard
    from app.models.tender_event import TenderEvent

    tender = _tender(db_session)
    _ready(db_session, admin_user, tender)
    db_session.add(BitrixAiRequest(
        tender_id=tender.id, request_id=f"sova-{uuid.uuid4()}", analysis_id="a", deal_id_sent=0,
        full_snapshot=True, body=json.dumps({"deal_fields": {"lot_number": "1"}}), accepted=True,
        deal_id=1984, sent_at=datetime(2026, 11, 20, tzinfo=timezone.utc),
    ))
    card = db_session.get(TenderCard, tender.id) or TenderCard(tender_id=tender.id, payload={})
    card.payload = {
        **(card.payload or {}),
        "tables": {"lots": {"headers": ["Номер, наименование лота"], "rows": [
            ["1 Лот один", "Нет", "Цена: 1 ₽"], ["2 Лот два", "Нет", "Цена: 2 ₽"]]}},
    }
    db_session.merge(card)
    db_session.add(TenderEvent(
        tender_id=tender.id, event_id="sova-evt-lot2-single", event_type="TECHNICAL_REQUIREMENT_CHANGED",
        field_key="positions", title="Изменилось количество в лоте 2", scope="LOT", lot_number="2",
        detected_at=datetime(2026, 11, 23, 7, 0, tzinfo=timezone.utc), delivery="pending",
    ))
    db_session.flush()
    receiver = _Receiver()

    result = tender_event_service.send_pending(db_session, tender, transport=httpx.MockTransport(receiver))

    assert result["status"] == "sent"
    (body,) = receiver.bodies
    assert body["deal_id"] == 1984 and body["lookup"]["lot_number"] == "1"
    lot_event = next(e for e in body["events"] if e["event_id"] == "sova-evt-lot2-single")
    assert lot_event["scope"] == "PROCEDURE" and "lot_number" not in lot_event


def test_twin_events_go_to_deal_as_its_owner_without_duplicates(db_session, client, admin_user):
    """02.12.2026, сделка 2018 (раздел 150): сделка заведена с записи ЭТП ГПБ, а изменения нашла
    запись Тендерплана той же закупки. Пакет уходил с `lookup` двойника (адрес ЕИС) — портал
    отвечал IDENTITY_SOURCE_MISMATCH. Теперь адресат и реквизиты — от хозяйки сделки, а перенос
    срока, уже доставленный событием хозяйки, второй раз не отправляется."""

    from app.models.bitrix_deal import BitrixAiRequest

    owner = _tender(db_session)
    owner.source_url = "https://etp.gpb.ru/#com/procedure/view/procedure/1301944"
    twin = _tender(db_session)
    twin.source_url = "https://zakupki.gov.ru/223/purchase/public/purchase/info/common-info.html?regNumber=1"
    twin.analysis_tender_id = owner.id
    bitrix_ai_service.update_settings(
        db_session, {"receiver_url": URL, "secret": SECRET, "push_enabled": True}, actor=admin_user
    )
    db_session.add(BitrixDealLink(tender_id=owner.id, deal_id=2018))
    db_session.add(BitrixAiRequest(
        tender_id=owner.id, request_id=f"sova-{uuid.uuid4()}", analysis_id="a", deal_id_sent=0,
        full_snapshot=True, body=json.dumps({"deal_fields": {"record_type": "SINGLE"}}), accepted=True,
        deal_id=2018, sent_at=datetime(2026, 10, 23, tzinfo=timezone.utc),
    ))
    at = datetime(2026, 11, 12, 12, 52, tzinfo=timezone.utc)
    db_session.add(TenderEvent(
        tender_id=owner.id, event_id="sova-evt-owner-deadline", event_type="APPLICATION_END_CHANGED",
        field_key="application_end", title="Изменился срок", new_value="2026-11-06T10:00+07:00",
        detected_at=at, delivery="sent",
    ))
    db_session.add(TenderEvent(
        tender_id=twin.id, event_id="sova-evt-twin-deadline", event_type="APPLICATION_END_CHANGED",
        field_key="application_end", title="Изменился срок", new_value="2026-11-06T03:00:00+00:00",
        detected_at=at, delivery="error", error="IDENTITY_SOURCE_MISMATCH",
    ))
    db_session.add(TenderEvent(
        tender_id=twin.id, event_id="sova-evt-twin-status", event_type="PROCEDURE_STATUS_CHANGED",
        field_key="status", title="Изменился статус процедуры", old_value="приём заявок",
        new_value="завершена", detected_at=at, delivery="pending",
    ))
    db_session.flush()
    assert tender_event_service.retry_errors(db_session, twin) == 1
    receiver = _Receiver()

    result = tender_event_service.send_pending(db_session, twin, transport=httpx.MockTransport(receiver))

    assert result["status"] == "sent" and result["sent"] == 1
    (body,) = receiver.bodies
    assert body["deal_id"] == 2018
    assert body["lookup"]["procedure_url"] == owner.source_url
    assert [e["event_id"] for e in body["events"]] == ["sova-evt-twin-status"]
    statuses = {e.event_id: e.delivery for e in db_session.scalars(
        select(TenderEvent).where(TenderEvent.tender_id == twin.id))}
    assert statuses == {"sova-evt-twin-deadline": "duplicate", "sova-evt-twin-status": "sent"}
    assert db_session.get(BitrixDealLink, twin.id) is None  # у двойника своей «сделки» не появилось


def test_pending_events_of_stopped_monitor_are_still_sent(db_session, monkeypatch):
    """02.12.2026, сделка 2058 (раздел 150): закрытая закупка остановила наблюдение, и события,
    возвращённые в очередь после отказа портала, не уходили — отправка шла только в цикле по
    включённым мониторам. Теперь плановый проход отправляет и такую очередь, без проверки площадки."""

    tender = _tender(db_session)
    db_session.add(BitrixDealLink(tender_id=tender.id, deal_id=2058))
    db_session.add(monitor.TenderMonitor(tender_id=tender.id, enabled=False, auto=True, snapshot={}))
    db_session.add(TenderEvent(
        tender_id=tender.id, event_id=f"sova-evt-{uuid.uuid4().hex}", event_type="PROTOCOL_PUBLISHED",
        field_key="card-protocol:Протокол", title="Опубликован протокол", detected_at=datetime.now(timezone.utc),
        delivery="pending",
    ))
    db_session.flush()
    checked, sent = [], []
    monkeypatch.setattr(monitor, "check_tender", lambda db, item: checked.append(item.id) or [])
    monkeypatch.setattr(
        "app.services.tender_event_service.send_pending",
        lambda db, item: sent.append(item.id) or {"sent": 1},
    )

    monitor.run_all(db_session, delay=0)

    assert tender.id not in checked
    assert sent.count(tender.id) == 1
