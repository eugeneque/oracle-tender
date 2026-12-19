"""Вопросы Bitrix24 по сделке 2092 (19.12.2026, раздел 231 ARCHITECTURE.md).

Без сети: Госплан, портал и проверка победителя не вызываются. Проверяется то, что исправлено:
наблюдение ждёт итогов после «завершена», договор без поставщика сохраняется и уходит событием,
время редакции строк согласовано с тем, что хранит портал, частичный приём виден, полный снимок —
только при полном комплекте документов, происхождение номера лота, правило «или аналог».
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx

from app.models.analysis import Requirement
from app.models.bitrix_deal import BitrixAiRequest, BitrixDealLink
from app.models.source import Source
from app.models.tender import Tender
from app.models.tender_document import TenderDocument, TenderDocumentCheck
from app.models.tender_event import TenderEvent, TenderMonitor
from app.models.tender_protocol_results import TenderProtocolResults
from app.models.tender_winner import TenderWinner, WinnerSource
from app.services import bitrix_ai_service as bx
from app.services import tender_monitor_service as monitor
from app.services import tender_winner_service as winners

NOW = datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc)


def _tender(db, **extra) -> Tender:
    source = Source(key=f"r231_{uuid.uuid4().hex[:8]}", name="ЕИС", url="https://example.test", type="eis")
    db.add(source)
    db.flush()
    number = f"3261{uuid.uuid4().int % 10**7:07d}"
    values = dict(
        source_id=source.id,
        external_id=number,
        registry_number=number,
        title="Поставка приборов учёта",
        currency="RUB",
        price=Decimal("5440782.18"),
        status="completed",
        application_end=NOW - timedelta(days=12),
    )
    values.update(extra)
    tender = Tender(**values)
    db.add(tender)
    db.flush()
    return tender


def _final_protocol(db, tender, *, winner="ООО «Счётмаш»", inn="7701234567", price=5440782.0):
    db.add(TenderProtocolResults(tender_id=tender.id, payload={"lots": [{
        "lot_number": "1", "final": True, "winner": winner, "winner_inn": inn, "winner_price": price,
        "protocol_date": "10.12.2026",
    }]}))
    db.flush()


# --- 1. наблюдение не останавливается до итогов ------------------------------------------------


def test_completed_without_results_keeps_monitoring(db_session):
    tender = _tender(db_session)
    assert monitor.awaiting_results(db_session, tender, {}, NOW) is True
    # Давно закончилась — не ждём; отмена — не ждём.
    old = _tender(db_session, application_end=NOW - timedelta(days=90))
    assert monitor.awaiting_results(db_session, old, {}, NOW) is False
    cancelled = _tender(db_session, status="cancelled")
    assert monitor.awaiting_results(db_session, cancelled, {}, NOW) is False


def test_results_known_by_protocol_contract_or_card(db_session):
    by_protocol = _tender(db_session)
    _final_protocol(db_session, by_protocol)
    assert monitor.results_known(db_session, by_protocol, {}) is True

    by_contract = _tender(db_session)
    db_session.add(TenderWinner(tender_id=by_contract.id, contract_number="59201519473260006370000",
                                source=WinnerSource.CONTRACT, attempts=1, is_ours=False))
    db_session.flush()
    assert monitor.results_known(db_session, by_contract, {}) is True

    by_card = _tender(db_session)
    assert monitor.results_known(db_session, by_card, {"card_contracts": {"Договор": {"revision": "1"}}}) is True
    # Договор есть, а протокол в карточке ещё не разобран — ждём протокол (сделка 2092).
    unread = {"card_contracts": {"Договор": {"revision": "1"}}, "card_protocols": {"Протокол №1": {"revision": "1"}}}
    assert monitor.results_known(db_session, by_card, unread) is False
    assert monitor.results_known(db_session, _tender(db_session), {"card_contracts": {}}) is False


def test_run_all_keeps_completed_until_results(db_session, monkeypatch):
    tender = _tender(db_session, application_end=datetime.now(timezone.utc) - timedelta(days=3))
    db_session.add(TenderMonitor(tender_id=tender.id, enabled=True, auto=True, snapshot={"card_contracts": {}}))
    db_session.flush()
    monkeypatch.setattr(monitor, "enroll_tracked_tenders", lambda db: 0)
    monkeypatch.setattr(monitor, "check_tender", lambda db, item: [])
    monkeypatch.setattr("app.services.tender_event_service.send_pending", lambda db, item: None)

    monitor.run_all(db_session, delay=0)
    assert monitor.get_monitor(db_session, tender.id).enabled is True

    _final_protocol(db_session, tender)
    monitor.run_all(db_session, delay=0)
    assert monitor.get_monitor(db_session, tender.id).enabled is False


def test_revived_monitor_reports_missed_protocols_and_contracts():
    old = {"card_source": "eis_page", "card_protocols": {"Протокол № 1577": {"revision": "1"}},
           "card_contracts": {}, "results_pending": True, "fields": {}}
    new = {"card_source": "open_data", "card_protocols": {"Протокол № 1577": {"revision": "1"}},
           "card_contracts": {"Договор № 59201519473260006370000": {"revision": "1"}}, "fields": {}}
    view = monitor._rebase_card(old, new)
    assert view["card_protocols"] == {} and view["card_contracts"] == {}
    # Без отметки смена источника, как и раньше, только запоминается.
    quiet = monitor._rebase_card({**old, "results_pending": False}, new)
    assert "card_protocols" not in quiet


# --- 2. договор без поставщика ------------------------------------------------------------------


def _contract_without_supplier(monkeypatch):
    entry = {
        "number": "59201519473260006370000", "supplier": None, "supplier_inn": None, "price": 100_000_000.0,
        "concluded": "16.12.2026", "contract_status": "Заключён", "execution_end": "31.12.2027",
        "url": "https://zakupki.gov.ru/epz/contractfz223/card/contract-info.html?id=1",
    }
    monkeypatch.setattr(winners, "_cached_contract", lambda db, t: None)
    monkeypatch.setattr(winners, "open_data_contract", lambda db, number: entry)


def test_contract_without_supplier_is_kept_and_named_by_protocol(db_session, monkeypatch):
    tender = _tender(db_session)
    _final_protocol(db_session, tender)
    _contract_without_supplier(monkeypatch)

    row = winners.check(db_session, tender, now=NOW)

    assert row.contract_number == "59201519473260006370000" and row.source == WinnerSource.CONTRACT
    assert row.contract_price == Decimal("100000000.00") and row.execution_end == date(2027, 12, 31)
    assert row.contract_status == "Заключён" and row.concluded_on == date(2026, 12, 16)
    # Наименование и цена заявки — из итогового протокола, с пометкой источника.
    assert row.winner_name == "ООО «Счётмаш»" and row.winner_source == WinnerSource.PROTOCOL
    assert row.winner_price == Decimal("5440782.00")
    out = winners.serialize(row)
    assert out["winner_source_label"] == "итоговый протокол" and out["contract_price"] == 100_000_000.0
    assert winners.is_finished(db_session, tender)


def test_contract_without_supplier_and_without_protocol_still_counts(db_session, monkeypatch):
    tender = _tender(db_session)
    _contract_without_supplier(monkeypatch)
    row = winners.check(db_session, tender, now=NOW)
    assert row.winner_name is None and row.contract_number and row.next_check_at is None
    assert winners.is_finished(db_session, tender)
    # Протокол пришёл позже — победитель дописывается, договор остаётся.
    _final_protocol(db_session, tender)
    row = winners.check(db_session, tender, fetch=False, now=NOW)
    assert row.winner_name == "ООО «Счётмаш»" and row.contract_number == "59201519473260006370000"


def test_new_contract_goes_to_bitrix_as_event(db_session, monkeypatch):
    tender = _tender(db_session)
    db_session.add(BitrixDealLink(tender_id=tender.id, deal_id=2092))
    db_session.flush()
    _contract_without_supplier(monkeypatch)
    sent: list = []
    monkeypatch.setattr("app.services.tender_event_service.send_pending", lambda db, item: sent.append(item.id))

    winners.check(db_session, tender, now=NOW)
    winners.check(db_session, tender, now=NOW)  # повтор — второго события нет

    (event,) = db_session.query(TenderEvent).filter(TenderEvent.tender_id == tender.id).all()
    assert event.event_type == "CONTRACT_CONCLUDED"
    assert event.data["contract_number"] == "59201519473260006370000"
    assert event.data["contract_price"] == 100_000_000.0 and event.data["execution_end"] == "2027-12-31"
    assert event.data["supplier"] is None and event.data["supplier_source"] is None
    assert sent == [tender.id]


def test_no_event_from_winner_check_while_monitor_is_on(db_session, monkeypatch):
    tender = _tender(db_session)
    db_session.add(BitrixDealLink(tender_id=tender.id, deal_id=2092))
    db_session.add(TenderMonitor(tender_id=tender.id, enabled=True, auto=True))
    db_session.flush()
    _contract_without_supplier(monkeypatch)
    winners.check(db_session, tender, now=NOW)
    assert db_session.query(TenderEvent).filter(TenderEvent.tender_id == tender.id).count() == 0


def test_monitor_contract_event_carries_contract_data(db_session, monkeypatch):
    tender = _tender(db_session)
    _final_protocol(db_session, tender)
    _contract_without_supplier(monkeypatch)
    changes = [{"event_type": "CONTRACT_CONCLUDED", "field_key": "card-contract:Договор",
                "title": "Договор", "new_value": "Договор № 59201519473260006370000"}]
    monitor.enrich_contract_changes(db_session, tender, changes, fetch=True)
    data = changes[0]["data"]
    assert data["contract_number"] == "59201519473260006370000"
    assert data["supplier"] == "ООО «Счётмаш»" and data["supplier_source"] == "итоговый протокол"


# --- 3. время редакции строк -------------------------------------------------------------------


def _accepted(db, tender, sections, *, generated, warnings=None):
    body = {"generated_at": generated, "deal_fields": {"record_type": "SINGLE"}, "lookup": {}, "sections": sections}
    result = {"accepted": True}
    if warnings:
        result |= {"partial_acceptance": True, "items_received": 3, "items_accepted": 3 - len(warnings),
                   "item_warnings": warnings}
    record = BitrixAiRequest(
        tender_id=tender.id, request_id=f"sova-{uuid.uuid4()}", analysis_id="a", body=json.dumps(body, ensure_ascii=False),
        accepted=True, response_body=json.dumps({"result": result}), items_count=3,
    )
    db.add(record)
    db.flush()
    return record


def _row(key, status, stamp):
    return {"key": key, "type": "manufacturer_match", "title": key, "status": status, "data": {},
            "evidence": [], "source_updated_at": stamp, "sort": 1}


def test_stamp_rows_follows_what_portal_keeps(db_session):
    tender = _tender(db_session)
    t0, t1 = "2026-12-01T10:00:00+03:00", "2026-12-04T14:46:00+03:00"
    _accepted(db_session, tender, {"manufacturers": [_row("mirtek", "OK", t0), _row("energomera", "OK", t0),
                                                     _row("incotex", "OK", t0)]},
              generated="2026-12-17T10:35:46+03:00")
    sections = {"manufacturers": [
        _row("mirtek", "OK", t1),        # то же содержимое, новое время источника → прежнее время
        _row("energomera", "RISK", t0),  # новое содержимое при том же времени → время сборки
        _row("incotex", "RISK", t1),     # новое содержимое, время источника позже → время источника
        _row("nartis", "OK", None),      # новая строка без времени → время сборки
    ]}
    bx.stamp_rows(db_session, tender, sections, lot_number=None, now=NOW)
    stamps = {row["key"]: row["source_updated_at"] for row in sections["manufacturers"]}
    built = bx._iso(NOW)
    assert stamps == {"mirtek": t0, "energomera": built, "incotex": t1, "nartis": built}


def test_rejected_row_is_restamped(db_session):
    tender = _tender(db_session)
    t0 = "2026-12-01T10:00:00+03:00"
    warning = {"section": "manufacturers", "type": "manufacturer_match", "key": "mirtek", "code": "ITEM_SOURCE_CONFLICT"}
    _accepted(db_session, tender, {"manufacturers": [_row("mirtek", "RISK", t0)]},
              generated="2026-12-17T10:35:46+03:00", warnings=[warning])
    sections = {"manufacturers": [_row("mirtek", "RISK", t0)]}
    bx.stamp_rows(db_session, tender, sections, lot_number=None, now=NOW)
    assert sections["manufacturers"][0]["source_updated_at"] == bx._iso(NOW)


# --- 4. частичный приём ------------------------------------------------------------------------


def test_partial_acceptance_lists_rejected_rows(db_session):
    tender = _tender(db_session)
    warning = {"section": "manufacturers", "type": "manufacturer_match", "key": "mirtek", "code": "ITEM_SOURCE_CONFLICT"}
    record = _accepted(db_session, tender, {"manufacturers": [_row("mirtek", "RISK", None)]},
                       generated="2026-12-17T10:35:46+03:00", warnings=[warning])
    out = bx.partial_acceptance(record)
    assert out["partial"] is True and out["items_received"] == 3 and out["items_accepted"] == 2
    (item,) = out["rejected_items"]
    assert item["title"] == "mirtek" and item["code"] == "ITEM_SOURCE_CONFLICT"
    assert "другое содержимое" in item["reason"]
    plain = _accepted(db_session, tender, {}, generated="2026-12-17T10:35:46+03:00")
    assert bx.partial_acceptance(plain)["partial"] is False


# --- 7. полный снимок только при полном комплекте ----------------------------------------------


def test_snapshot_blockers(db_session):
    tender = _tender(db_session)
    assert bx.snapshot_blockers(db_session, tender) == ["документов закупки нет"]
    db_session.add(TenderDocument(tender_id=tender.id, file_name="ТЗ.docx", source_url="https://example.test/1",
                                  parse_status="success"))
    db_session.flush()
    assert bx.snapshot_blockers(db_session, tender) == []
    db_session.add(TenderDocument(tender_id=tender.id, file_name="Проект договора.rar",
                                  source_url="https://example.test/2", parse_status="error"))
    db_session.add(TenderDocumentCheck(tender_id=tender.id, checked_at=NOW, error="площадка не ответила"))
    db_session.flush()
    reasons = bx.snapshot_blockers(db_session, tender)
    assert any("Проект договора.rar" in reason for reason in reasons)
    assert any("перечень файлов" in reason for reason in reasons)


# --- 6. происхождение номера лота --------------------------------------------------------------


def test_lot_number_source(db_session):
    tender = _tender(db_session)
    assert bx.lot_number_source(db_session, tender, None, multi=False) == "ASSUMED"
    assert bx.lot_number_source(db_session, tender, {"lot_number": "2"}, multi=True) == "SOURCE"
    assert bx.lot_number_source(db_session, tender, None, multi=True) is None


# --- 5. «или аналог» ---------------------------------------------------------------------------


def test_or_analog_in_requirement_allows_equivalent():
    """Сделка 2092: «Модель прибора: МИР С-07… или аналог» у конкурентов объяснялась «допустим
    ли эквивалент, документация не говорит — проверить» — оговорка в самом требовании главнее."""

    from app.models.manufacturer import Manufacturer
    from app.services.compliance_service import RequirementVerdict, apply_reference_rules
    from app.services.tz_reference import TzReference

    mir = Manufacturer(id=uuid.uuid4(), brand_name="МИР", legal_name="АО «ПО «МИР»")
    rival = Manufacturer(id=uuid.uuid4(), brand_name="МИРТЕК", legal_name="ООО «МИРТЕК»", is_mirtek=True)

    def verdict_for(text, allowed):
        requirement = Requirement(text=text, normalized_text=text, kind="product", criticality="critical",
                                  vendor=None, vendor_exclusive=False)
        verdicts = {1: RequirementVerdict(number=1, status="no_data", source="catalog", explanation="", confidence=0.5)}
        reference = TzReference(manufacturer=mir, designations=["МИР С-07"], equivalent_allowed=allowed)
        apply_reference_rules(rival, [requirement], verdicts, reference, [mir, rival])
        return verdicts[1]

    stated = verdict_for("Модель прибора: МИР С-07.05Т-230-5(80)-PZ1BL или аналог", None)
    assert stated.status == "partial" and "эквивалент допускается" in stated.explanation
    assert stated.confidence == 0.7
    silent = verdict_for("Модель прибора: МИР С-07.05Т-230-5(80)-PZ1BL", None)
    assert "документация не говорит" in silent.explanation
    # Явный запрет эквивалента в документации по-прежнему главнее.
    assert verdict_for("Модель прибора: МИР С-07", False).status == "not_meets"


# --- 8. история заказчика и жалобы без страниц ЕИС --------------------------------------------


def _gosplan(monkeypatch, routes, asked):
    from tests.test_eis_open_data import _adapter

    return _adapter(monkeypatch, routes, asked)


def test_customer_history_from_open_data(monkeypatch):
    purchases_223 = [
        {"purchase_number": "32616651940", "object_info": "Поставка приборов учёта электроэнергии", "stage": 3,
         "max_price": 5605640.64, "published_at": "2026-11-20T07:00:00", "okpd2": ["26.51.63.130"]},
        {"purchase_number": "32616000002", "object_info": "Поставка счётчиков", "stage": 1,
         "max_price": 100000, "published_at": "2026-12-01T07:00:00", "okpd2": ["26.51.63.130"]},
    ]
    contracts_223 = [{"reg_num": "59201519473260006370000", "purchase_number": "32616651940", "price": 100_000_000,
                      "suppliers": [], "stage": "E", "published_at": "2026-12-16T10:00:00"}]
    asked: list[str] = []
    adapter = _gosplan(monkeypatch, {"/fz223/purchases": purchases_223, "/fz223/contracts": contracts_223,
                                     "/fz44/purchases": []}, asked)
    rows = adapter.customer_history("9201519473", since=date(2025, 12, 19), until=date(2026, 12, 19), classifier="26.51.63")
    assert asked == ["/fz223/purchases", "/fz223/contracts", "/fz44/purchases"]  # без договоров 44-ФЗ — закупок нет
    first = next(row for row in rows if row["number"] == "32616651940")
    assert first["status"] == "Закупка завершена" and first["final_price"] == 100_000_000.0
    assert first["contract_numbers"] == ["59201519473260006370000"] and first["winner_inn"] is None
    assert first["published"] == "2026-11-20" and first["okpd2"] == "26.51.63.130"
    try:
        adapter.customer_history("500100732259", since=date(2025, 12, 19), until=date(2026, 12, 19), classifier=None)
    except ValueError as exc:
        assert "10 цифр" in str(exc)
    else:
        raise AssertionError("ИНН предпринимателя Госплан не ищет")


def test_customer_history_reports_completeness(db_session, monkeypatch):
    from app.adapters.gosplan import GosplanAdapter
    from app.services import eis_registry_service

    rows = [{"number": f"3261600000{i}", "law": "223", "title": "Поставка счётчиков электроэнергии", "status": "Закупка завершена",
             "stage": 3, "price": 1000.0, "published": "2026-11-01", "url": "https://example.test", "okpd2": "26.51.63.130",
             "final_price": None, "winner": None, "winner_inn": None, "contract_numbers": [], "truncated": i == 0}
            for i in range(10)]
    monkeypatch.setattr(GosplanAdapter, "with_stored_key", classmethod(lambda cls: cls(sleep=lambda s: None)))
    monkeypatch.setattr(GosplanAdapter, "customer_history", lambda self, inn, **kw: [dict(r) for r in rows])
    monkeypatch.setattr(eis_registry_service, "_document_qualification", lambda number, url: ([], "документы не опубликованы"))
    result = eis_registry_service.customer_history_for(
        db_session, customer_inn="9201519473", okpd2_code="26.51.63.130", title="Поставка счётчиков",
        as_of=date(2026, 12, 19), fetch_qualification_documents=True, completed_only=True,
    )
    assert len(result["items"]) == 10 and result["complete"] is False
    assert any("100 закупок" in reason for reason in result["incomplete_reasons"])
    assert any("квалификация не извлекалась у 2" in reason for reason in result["incomplete_reasons"])
    assert result["sources"][0]["source"] == "EIS_OPEN_DATA" and result["sources"][0]["status"] == "OK"
    assert result["items"][0]["outcome_note"].startswith("Договор в открытых данных ЕИС не найден")

    def down(self, inn, **kw):
        raise httpx.ConnectError("нет связи")

    monkeypatch.setattr(GosplanAdapter, "customer_history", down)
    try:
        eis_registry_service.customer_history_for(db_session, customer_inn="9201519473", okpd2_code="26.51.63.130")
    except eis_registry_service.CustomerHistoryUnavailable as exc:
        assert "Госплан" in str(exc)
    else:
        raise AssertionError("сбой источника — не пустая история")


def test_complaints_44_from_open_data_and_223_from_site(monkeypatch):
    from app.adapters import eis_registries
    from app.adapters.gosplan import GosplanAdapter
    from app.services import eis_registry_service

    number44 = "0373100000126000001"
    asked: list[str] = []
    _gosplan(monkeypatch, {f"/fz44/purchases/{number44}/complaints": [
        {"reg_number": "202600151012345", "purchase_number": number44, "state": 1, "published_at": "2026-12-10T09:00:00"}
    ]}, asked)
    monkeypatch.setattr(GosplanAdapter, "with_stored_key", classmethod(lambda cls: cls(sleep=lambda s: None)))
    site: list[str] = []

    def blocked(number):
        site.append(number)
        raise RuntimeError("страница ЕИС закрыта «Проверкой браузера»")

    monkeypatch.setattr(eis_registries, "fetch_complaints", blocked)
    (entry,) = eis_registry_service.fetch_complaints(number44, "44")
    assert entry["number"] == "202600151012345" and entry["placed"] == "2026-12-10"
    # Код состояния не расшифровывается по догадке — строка уйдёт на проверку человеку.
    assert entry["status"] is None and entry["state_code"] == 1
    assert site == []
    try:
        eis_registry_service.fetch_complaints("32616651940", "223")
    except RuntimeError as exc:
        assert "223-ФЗ в открытых данных ЕИС не публикуются" in str(exc)
    assert site == ["32616651940"]
    # Прочитанное раньше с сайта не стирается пустым значением из открытых данных.
    merged = eis_registry_service._merge_complaints(
        [{"number": "202600151012345", "hearing_at": "2026-12-15T10:00"}], [entry])
    assert merged[0]["hearing_at"] == "2026-12-15T10:00" and merged[0]["state_code"] == 1
