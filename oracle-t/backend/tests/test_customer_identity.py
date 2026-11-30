"""ИНН заказчика: карточка ЕИС, миграция и защита ручного значения (30.11.2026)."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

from app.adapters.base import PollOutcome, TenderSummary
from app.models.source import Source
from app.models.tender import Tender
from app.models.tender_card import TenderCard
from app.services.customer_identity_service import customer_inn_from_card
from app.services.tender_service import poll_source


def test_card_inn_prefers_customer_section_and_validates_length():
    payload = {
        "sections": [
            {"title": "Сведения об организаторе", "fields": [["ИНН", "7700000000"]]},
            {"title": "Сведения о заказчике", "fields": [["ИНН:", " 222 414 39 22 "]]},
        ]
    }
    assert customer_inn_from_card(payload) == "2224143922"
    assert customer_inn_from_card({"sections": [{"title": "Заказчик", "fields": [["ИНН", "123"]]}]}) is None


def test_migration_backfills_card_and_twin_without_overwriting(db_session, monkeypatch):
    path = Path(__file__).parents[1] / "alembic" / "versions" / "0121_tender_customer_inn.py"
    spec = importlib.util.spec_from_file_location("migration_0121_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.op, "add_column", lambda *args, **kwargs: None)
    monkeypatch.setattr(module.op, "get_bind", lambda: db_session.connection())

    source = Source(key=f"inn_{uuid.uuid4().hex[:8]}", name="ЕИС", url="https://example.test", type="eis")
    db_session.add(source)
    db_session.flush()
    primary = Tender(source_id=source.id, external_id="32610000001", title="Закупка", currency="RUB")
    twin = Tender(source_id=source.id, external_id="tp-1", title="Закупка", currency="RUB")
    manual = Tender(
        source_id=source.id, external_id="32610000002", title="Другая", currency="RUB", customer_inn="1111111111"
    )
    db_session.add_all([primary, twin, manual])
    db_session.flush()
    twin.analysis_tender_id = primary.id
    payload = {"sections": [{"title": "Сведения о заказчике", "fields": [["ИНН", "2224143922"]]}]}
    db_session.add_all([
        TenderCard(tender_id=primary.id, payload=payload),
        TenderCard(tender_id=manual.id, payload=payload),
    ])
    db_session.flush()

    module.upgrade()
    db_session.expire_all()

    assert primary.customer_inn == "2224143922"
    assert twin.customer_inn == "2224143922"
    assert manual.customer_inn == "1111111111"


class _InnAdapter:
    def __init__(self, inn: str):
        self.inn = inn
        self.on_batch = None

    def list_new_tenders(self, since):
        return PollOutcome(tenders=[TenderSummary(
            external_id="RAD260000001",
            title="Поставка приборов",
            source_url="https://example.test/RAD260000001",
            customer_name="Заказчик",
            customer_inn=self.inn,
        )])


def test_poll_does_not_overwrite_manual_inn(db_session, monkeypatch):
    source = Source(
        key=f"inn_poll_{uuid.uuid4().hex[:8]}", name="Площадка", url="https://example.test", type="eis",
        adapter_key="inn_test", adapter_status="implemented",
    )
    db_session.add(source)
    db_session.flush()
    adapter = _InnAdapter("2224143922")
    monkeypatch.setattr("app.services.tender_service.get_adapter", lambda *args, **kwargs: adapter)

    poll_source(db_session, source)
    tender = db_session.query(Tender).filter(Tender.external_id == "RAD260000001").one()
    assert tender.customer_inn == "2224143922"
    tender.customer_inn = "1111111111"
    db_session.flush()

    adapter.inn = "2224143922"
    poll_source(db_session, source)
    db_session.refresh(tender)
    assert tender.customer_inn == "1111111111"
