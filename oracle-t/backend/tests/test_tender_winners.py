"""Раздел «Завершённые»: завершённые закупки и их победители (01.12.2026, раздел 148).

ЕИС не вызывается: адаптер договоров подменяется. Проверяется то, что делает код вокруг него —
какие закупки попадают в раздел и в проверку, порядок источников (договор главнее протокола),
повтор без договора, наш ИНН, общий итог у записей одной закупки и поле `winner` в списке.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.adapters import eis_registries
from app.models.company_profile import CompanyProfile
from app.models.source import Source
from app.models.tender import Tender
from app.models.tender_protocol_results import TenderProtocolResults
from app.models.tender_winner import TenderWinner, WinnerSource
from app.services import tender_winner_service as service
from app.services.analysis_service import attach_analysis_fields
from app.services.tender_service import TenderFilters, list_tenders

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
OURS = "6154125635"


def _source(db) -> Source:
    source = Source(key=f"tw_{uuid.uuid4().hex[:8]}", name="ЕИС", url="https://example.test", type="eis")
    db.add(source)
    db.flush()
    return source


def _tender(db, source: Source, **kw) -> Tender:
    number = kw.pop("registry_number", f"0373100{uuid.uuid4().int % 10**12:012d}")
    values = dict(
        source_id=source.id,
        external_id=number,
        registry_number=number,
        title="Поставка счётчиков электроэнергии",
        currency="RUB",
        price=1_000_000,
        status="evaluation",
        application_end=NOW - timedelta(days=20),
        passed_relevance_filter=True,
    )
    values.update(kw)
    tender = Tender(**values)
    db.add(tender)
    db.flush()
    return tender


def _contract(supplier="ООО «Энергоучёт»", inn="7701234567", price=950_000.0, number="2770123456726000001"):
    return {
        "number": number,
        "status": "Исполнение",
        "price": price,
        "concluded": "15.11.2026",
        "url": f"https://zakupki.gov.ru/epz/contract/contractCard/common-info.html?reestrNumber={number}",
        "supplier": supplier,
        "supplier_inn": inn,
    }


@pytest.fixture()
def eis(monkeypatch):
    calls: list[tuple] = []
    answer: dict = {"value": None}

    def fake(number, law, known=None):
        calls.append((number, law, tuple(known or ())))
        if isinstance(answer["value"], Exception):
            raise answer["value"]
        return answer["value"]

    monkeypatch.setattr(eis_registries, "fetch_winner_contract", fake)
    # Запасной путь 44-ФЗ — вкладка результатов извещения; по умолчанию победителя там нет.
    from app.adapters import eis_results

    outcome = {"winner": None}

    def fake_outcome(number):
        return eis_results.PurchaseOutcome(
            registry_number=number,
            winner_name=outcome["winner"],
            contract_value=None,
            contract_registry_number=None,
            source_url=f"https://zakupki.gov.ru/results?regNumber={number}",
        )

    monkeypatch.setattr(eis_results, "fetch_outcome", fake_outcome)
    return type("Eis", (), {"calls": calls, "answer": answer, "outcome": outcome})


def test_contract_winner_is_recorded_and_closes_the_tender(db_session, eis):
    """Договор в реестре — победитель, ИНН, цена; закупка становится «Завершено», в раздел
    попадает и повторно не проверяется."""

    source = _source(db_session)
    tender = _tender(db_session, source)
    eis.answer["value"] = _contract()

    row = service.check(db_session, tender, now=NOW)

    assert eis.calls == [(tender.registry_number, "44", ())]
    assert row.winner_name == "ООО «Энергоучёт»"
    assert row.winner_inn == "7701234567"
    assert float(row.winner_price) == 950_000.0
    assert row.source == WinnerSource.CONTRACT
    assert row.concluded_on == date(2026, 11, 15)
    assert row.next_check_at is None
    assert row.is_ours is False
    assert tender.status == "completed"

    finished = list_tenders(db_session, filters=TenderFilters(source_keys=[source.key], marked="finished"))
    assert [item.id for item in finished] == [tender.id]
    later = service.candidates(db_session, limit=10_000, now=NOW + timedelta(days=30))
    assert tender.id not in {t.id for t in later}


def test_finished_section_lists_completed_and_known_winners_only(db_session, eis):
    source = _source(db_session)
    completed = _tender(db_session, source, status="completed")
    open_ = _tender(db_session, source, status="collecting_bids", application_end=NOW + timedelta(days=5))
    evaluated = _tender(db_session, source)
    db_session.add(TenderWinner(tender_id=evaluated.id, winner_name="АО «Счётмаш»", source=WinnerSource.PROTOCOL))
    db_session.flush()

    ids = {item.id for item in list_tenders(db_session, filters=TenderFilters(source_keys=[source.key], marked="finished"))}

    assert ids == {completed.id, evaluated.id}
    assert open_.id not in ids


def test_no_contract_falls_back_to_final_protocol_and_keeps_checking(db_session, eis):
    """Договора ещё нет — победитель из итогового протокола, проверка через сутки; следующий
    найденный договор заменяет протокол."""

    source = _source(db_session)
    tender = _tender(db_session, source)
    db_session.add(
        TenderProtocolResults(
            tender_id=tender.id,
            payload={"lots": [{"lot_number": "1", "winner": "ООО «Ромашка»", "winner_inn": "7701234567", "winner_price": 900000}]},
        )
    )
    db_session.flush()

    row = service.check(db_session, tender, now=NOW)
    assert row.winner_name == "ООО «Ромашка»"
    assert row.source == WinnerSource.PROTOCOL
    assert row.attempts == 1
    assert row.next_check_at == NOW + timedelta(days=1)
    assert tender.status == "evaluation"

    eis.answer["value"] = _contract(supplier="ООО «Ромашка»", price=890_000.0)
    row = service.check(db_session, tender, now=NOW + timedelta(days=1))
    assert row.source == WinnerSource.CONTRACT
    assert float(row.winner_price) == 890_000.0
    assert row.next_check_at is None


def test_eis_failure_is_recorded_and_retried(db_session, eis):
    source = _source(db_session)
    tender = _tender(db_session, source)
    eis.answer["value"] = eis_registries.EisRegistryError("ЕИС ответил HTTP 503")

    row = service.check(db_session, tender, now=NOW)

    assert row.winner_name is None
    assert "503" in row.last_error
    assert row.next_check_at == NOW + timedelta(days=1)


def test_our_inn_marks_the_win(db_session, eis):
    if not db_session.query(CompanyProfile).filter_by(inn=OURS).first():
        db_session.add(CompanyProfile(legal_name="ООО «МИРТЕК»", inn=OURS, is_primary=True))
        db_session.flush()
    tender = _tender(db_session, _source(db_session))
    eis.answer["value"] = _contract(supplier="ООО «МИРТЕК»", inn=OURS)

    assert service.check(db_session, tender, now=NOW).is_ours is True


def test_candidates_skip_foreign_cancelled_open_and_non_eis(db_session, eis):
    """В проверку идут только наши (отбор/модель/человек) закупки с номером ЕИС, у которых срок
    подачи прошёл; отменённые, открытые, отвергнутые моделью и коммерческие — нет."""

    source = _source(db_session)
    due = _tender(db_session, source)
    human = _tender(db_session, source, passed_relevance_filter=False, stage="under_review")
    foreign = _tender(db_session, source, passed_relevance_filter=False)
    ai_rejected = _tender(db_session, source, ai_relevant=False)
    cancelled = _tender(db_session, source, status="cancelled")
    still_open = _tender(db_session, source, application_end=NOW + timedelta(days=2))
    commercial = _tender(db_session, source, registry_number=None, external_id=f"SBR-{uuid.uuid4().hex[:6]}")
    too_old = _tender(db_session, source, application_end=NOW - timedelta(days=400))

    ids = {t.id for t in service.candidates(db_session, limit=10_000, now=NOW)}

    assert {due.id, human.id, too_old.id} <= ids
    assert not ids & {foreign.id, ai_rejected.id, cancelled.id, still_open.id, commercial.id}

    # Старая закупка проверяется один раз: без договора повторов нет.
    service.check(db_session, too_old, now=NOW)
    later = {t.id for t in service.candidates(db_session, limit=10_000, now=NOW + timedelta(days=30))}
    assert too_old.id not in later


def test_tenders_with_contract_in_card_go_first(db_session, eis):
    """Первыми проверяются закупки, у которых в карточке ЕИС уже есть договор, потом
    «Завершено», потом просто с прошедшим сроком: свежие без договора — в конце."""

    from app.models.tender_card import TenderCard

    source = _source(db_session)
    fresh = _tender(db_session, source, application_end=NOW - timedelta(days=4))
    completed = _tender(db_session, source, status="completed", application_end=NOW - timedelta(days=200))
    with_contract = _tender(db_session, source, registry_number="32616540101", application_end=NOW - timedelta(days=300))
    db_session.add(
        TenderCard(
            tender_id=with_contract.id,
            payload={"tables": {"contracts": {"rows": [["Договор №52702032110260001340000", "1", "Действующая", ""]]}}},
        )
    )
    db_session.flush()

    order = [t.id for t in service.candidates(db_session, limit=10_000, now=NOW)]

    assert order.index(with_contract.id) < order.index(completed.id) < order.index(fresh.id)


def test_old_tender_is_retried_after_eis_failure(db_session, eis):
    source = _source(db_session)
    old = _tender(db_session, source, status="completed", application_end=NOW - timedelta(days=300))
    eis.answer["value"] = eis_registries.EisRegistryError("ЕИС ответил HTTP 503")

    row = service.check(db_session, old, now=NOW)

    assert row.next_check_at == NOW + timedelta(days=1)
    assert old.id in {t.id for t in service.candidates(db_session, limit=10_000, now=NOW + timedelta(days=1))}


def test_twin_records_share_the_winner_in_the_list(db_session, eis):
    """Итог хранится у основной записи группы: запись той же закупки из другого канала
    показывает того же победителя."""

    source = _source(db_session)
    primary = _tender(db_session, source, registry_number="32616540099")
    other_channel = _source(db_session)
    twin = _tender(db_session, other_channel, registry_number="32616540099", analysis_tender_id=primary.id)
    db_session.add(
        TenderWinner(tender_id=primary.id, winner_name="ООО «Энергоучёт»", winner_inn="7701234567", source=WinnerSource.CONTRACT)
    )
    db_session.flush()

    data = {item["id"]: item for item in attach_analysis_fields(db_session, [primary, twin])}

    assert data[twin.id]["winner"]["name"] == "ООО «Энергоучёт»"
    assert data[twin.id]["winner"]["source_label"] == "договор в реестре ЕИС"
    ids = {
        item.id
        for item in list_tenders(
            db_session, filters=TenderFilters(source_keys=[source.key, other_channel.key], marked="finished")
        )
    }
    assert ids == {primary.id, twin.id}


def test_223_contract_numbers_come_from_the_tender_card(db_session, eis, monkeypatch):
    """223-ФЗ: реестр договоров по номеру закупки не ищет — номера договоров из карточки."""

    from app.services import eis_registry_service

    source = _source(db_session)
    tender = _tender(db_session, source, registry_number="32616540100")
    monkeypatch.setattr(eis_registry_service, "_known_contracts", lambda db, t: ["56154125635260001230000"])
    eis.answer["value"] = _contract(number="56154125635260001230000")

    row = service.check(db_session, tender, now=NOW)

    assert eis.calls == [("32616540100", "223", ("56154125635260001230000",))]
    assert row.contract_number == "56154125635260001230000"


def test_finished_tender_cannot_be_reviewed_again(client, admin_token):
    """Завершённая закупка: прошлый разбор читается, новый не запускается (409 с понятным
    текстом); у незавершённой запуск по-прежнему доступен."""

    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        source = _source(db)
        finished = _tender(db, source, status="completed")
        db.commit()
        finished_id = finished.id
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {admin_token}"}
    for path in ("review", "analyze", "evaluate", "ai-score", "extra-sections"):
        response = client.post(f"/tenders/{finished_id}/{path}", headers=headers)
        assert response.status_code == 409, (path, response.text)
        assert "Закупка завершена" in response.json()["detail"]
    response = client.post(
        f"/tenders/{finished_id}/ai-score/feedback", headers=headers, json={"kind": "disagree", "text": "не так"}
    )
    assert response.status_code == 409
    assert client.get(f"/tenders/{finished_id}/ai-score", headers=headers).status_code == 200


def test_44_falls_back_to_results_tab(db_session, eis):
    """44-ФЗ: реестр контрактов по номеру закупки ничего не дал — победитель с вкладки
    «Результаты определения поставщика» извещения."""

    tender = _tender(db_session, _source(db_session))
    eis.outcome["winner"] = "ООО «Энергоучёт»"

    row = service.check(db_session, tender, now=NOW)

    assert row.winner_name == "ООО «Энергоучёт»"
    assert row.source == WinnerSource.CONTRACT


def test_finished_section_sorts_by_result_date_winners_first(db_session, eis):
    """«Завершённые» — по дате итогов (договор, затем окончание подачи), свежие сверху;
    закупки с известным победителем — первыми."""

    source = _source(db_session)
    no_winner_recent = _tender(db_session, source, status="completed", application_end=NOW - timedelta(days=1))
    winner_old = _tender(db_session, source, status="completed", application_end=NOW - timedelta(days=90))
    winner_new = _tender(db_session, source, status="completed", application_end=NOW - timedelta(days=60))
    db_session.add_all([
        TenderWinner(tender_id=winner_old.id, winner_name="А", source=WinnerSource.CONTRACT, concluded_on=date(2026, 9, 1)),
        TenderWinner(tender_id=winner_new.id, winner_name="Б", source=WinnerSource.CONTRACT, concluded_on=date(2026, 11, 1)),
    ])
    db_session.flush()

    order = [
        t.id
        for t in list_tenders(
            db_session, filters=TenderFilters(source_keys=[source.key], marked="finished"), sort_by="result_date"
        )
    ]

    assert order == [winner_new.id, winner_old.id, no_winner_recent.id]
