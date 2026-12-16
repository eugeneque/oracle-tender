"""Карточка закупки ЕИС из открытых данных ЕИС через Госплан (15.12.2026, раздел 196).

Образцы — настоящие ответы Госплана (урезаны и обезличены: контакты заменены). Сверка с
прежними HTML-карточками ЕИС тех же закупок, снятыми до 11.12.2026, дала совпадение сроков до
минуты и пояса, ИНН, заказчика, адреса, способа закупки, ОКПД2 и лотов — эти значения и
проверяются ниже.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.adapters import eis_open_data, gosplan
from app.adapters.eis_card import CardSection, CardTable, TenderCard
from app.adapters.gosplan import GosplanAdapter
from app.models.source import Source
from app.models.tender import Tender
from app.models.tender_card import TenderCard as TenderCardRow
from app.services import eis_card_dates, eis_card_tables, tender_card_service
from app.services import tender_monitor_service as monitor
from app.services.customer_identity_service import customer_inn_from_card
from app.services.tender_monitor_service import diff_snapshots

FIXTURES = Path(__file__).parent / "fixtures" / "gosplan"
MSK = timezone(timedelta(hours=3))


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _payload(card: TenderCard) -> dict:
    # Круг через JSON — как в базе: кортежи полей становятся списками.
    return json.loads(json.dumps({
        "sections": [asdict(s) for s in card.sections],
        "tables": {k: asdict(t) for k, t in card.tables.items()},
        "tab_urls": card.tab_urls,
        "source": card.source,
        **({"files": card.files} if card.files else {}),
    }, ensure_ascii=False))


def _field(payload: dict, name: str) -> str | None:
    for section in payload["sections"]:
        for label, value in section["fields"]:
            if label == name:
                return value
    return None


# --- 223-ФЗ ----------------------------------------------------------------------------------


def test_223_card_reads_latest_notice_edition():
    """32615819388: три редакции извещения — карточка по последней (дата итогов перенесена с
    22.04 на 15.04 в третьей редакции, как на сайте ЕИС)."""

    card = eis_open_data.card_223(_load("fz223_32615819388.json"))
    payload = _payload(card)
    assert card.source == "gosplan"
    assert _field(payload, "Редакция") == "3"
    assert _field(payload, "Причина внесения изменений") == "решение комиссии"
    assert _field(payload, "Дата размещения извещения") == "19.03.2026"
    assert eis_card_tables.official_stage(payload) == "Закупка завершена"

    dates = eis_card_dates.dates_from_payload(payload)
    assert dates["application_start"] == datetime(2026, 3, 19, tzinfo=MSK)
    assert dates["application_end"] == datetime(2026, 4, 6, 10, 0, tzinfo=MSK)
    assert dates["result_date"] == datetime(2026, 4, 15, tzinfo=MSK)


def test_223_deadline_keeps_customer_time_zone():
    """32616096332: «09:00» в XML — местное время заказчика (МСК+1), как на сайте ЕИС."""

    payload = _payload(eis_open_data.card_223(_load("fz223_32616096332.json")))
    assert _field(payload, "Дата и время окончания срока подачи заявок (по местному времени заказчика)") == "25.06.2026 09:00 (МСК+1)"
    assert _field(payload, "Дата начала срока подачи заявок") == "09.06.2026 (МСК+1)"
    end = eis_card_dates.dates_from_payload(payload)["application_end"]
    assert end == datetime(2026, 6, 25, 5, 0, tzinfo=timezone.utc)


def test_223_customer_lots_and_security_match_site_labels():
    payload = _payload(eis_open_data.card_223(_load("fz223_32615819388.json")))
    assert customer_inn_from_card(payload) == "5260200603"
    assert tender_card_service._find_field(payload, ("заказчик",), tender_card_service._ADDRESS_LABELS).startswith("603001, обл. Нижегородская")
    assert tender_card_service._okpd2_from_lots(payload) == "26.51.63.130"
    [lot] = eis_card_tables.lots(payload)
    assert lot["lot_number"] == "1" and lot["price"] == pytest.approx(2767437782.5)

    security = {name: value for name, value in eis_card_dates._fields(payload) if "обеспечени" in name}
    assert security["требуется обеспечение заявки"] == "Да"
    assert security["размер обеспечения заявки"] == "27 674 377,83 ₽"
    assert monitor._security_kind("Размер обеспечения заявки") == "APPLICATION"
    assert monitor._security_kind("Размер обеспечения исполнения договора") == "CONTRACT"


def test_223_protocols_changes_and_explanations():
    payload = _payload(eis_open_data.card_223(_load("fz223_32615819388.json")))
    protocols = eis_card_tables.documents_map(payload, "protocols")
    assert len(protocols) == 4
    assert not any("pID" in name for name in protocols)  # служебная приписка ЕИС убрана
    final = [name for name in protocols if "итог" in name.lower()]
    assert final == ["Протокол заседания комиссии по подведению итогов №32615819388-04"]
    assert protocols[final[0]]["placed"] == "2026-04-15T17:13+03:00"

    changes = eis_card_tables.documents_map(payload, "changes")
    notice = changes["Извещение о закупке № 32615819388"]
    assert notice["revision"] == "3" and notice["status"] == "Действующая"
    assert any(name.startswith("Разъяснения положений документации") for name in changes)


def test_223_contracts_table_only_when_read():
    """Договоры 223-ФЗ — настоящий ответ `/fz223/contracts` по 32615819388: редакция — число
    документов `contract`, время — последнего, как на сайте ЕИС («Редакция 2», 16:19 МСК)."""

    data = _load("fz223_32615819388.json")
    assert "contracts" not in eis_open_data.card_223(data).tables
    card = eis_open_data.card_223(data, _load("fz223_contracts_32615819388.json"))
    contracts = eis_card_tables.documents_map(_payload(card), "contracts")
    assert len(contracts) == 9
    assert contracts["Договор №55260200603260017820000"]["revision"] == "2"
    assert contracts["Договор №55260200603260017820000"]["placed"] == "2026-05-05T16:19+03:00"
    assert contracts["Договор №55260200603260018390000"] == {
        "name": "Договор №55260200603260018390000", "revision": "1", "status": "Действующая", "placed": "2026-05-06T17:47+03:00",
    }


# --- 44-ФЗ -----------------------------------------------------------------------------------


def test_44_contracts_from_contract_list():
    """Список контрактов Госплана: время публикации — UTC (16:05 МСК, как в документе контракта),
    редакции нет — столбец пустой, а не «1» (иначе отслеживание сравнивало бы выдуманное)."""

    card = eis_open_data.card_44(_load("fz44_0818500000826003930.json"), contracts=_load("fz44_contracts_0818500000826003930.json"))
    payload = _payload(card)
    contracts = eis_card_tables.documents_map(payload, "contracts")
    assert contracts == {"Контракт №2230807719026000052": {
        "name": "Контракт №2230807719026000052", "revision": None, "status": "Действующая", "placed": "2026-07-13T16:05+03:00",
    }}
    row = payload["tables"]["contracts"]["rows"][0]
    assert row[4] == "351 250 519,54 ₽" and row[5] == "2334019678"


def test_44_card_from_purchase_docs():
    """0818500000826003930: извещение и итоговый протокол — в `docs` ответа о закупке."""

    payload = _payload(eis_open_data.card_44(_load("fz44_0818500000826003930.json")))
    assert eis_card_tables.official_stage(payload) == "Определение поставщика завершено"
    dates = eis_card_dates.dates_from_payload(payload)
    assert dates["application_start"] == datetime(2026, 6, 11, 9, 13, tzinfo=MSK)
    assert dates["application_end"] == datetime(2026, 6, 29, 12, 0, tzinfo=MSK)
    assert dates["result_date"] == datetime(2026, 7, 2, tzinfo=MSK)
    # Заказчик один — ИНН из реестровых данных; адреса нет: размещало уполномоченное учреждение.
    assert customer_inn_from_card(payload) == "2308077190"
    assert tender_card_service._find_field(payload, ("заказчик",), tender_card_service._ADDRESS_LABELS) is None
    assert _field(payload, "Размещение осуществляет").startswith("Уполномоченное учреждение")

    protocols = eis_card_tables.documents_map(payload, "protocols")
    assert list(protocols) == ["Протокол подведения итогов определения поставщика (подрядчика, исполнителя) №ИЭОК1"]
    # Позиции — в своей таблице, не в «Списке лотов»: ОКПД2 закупки они не подменяют.
    assert "lots" not in payload["tables"] and payload["tables"]["objects"]["rows"]
    assert tender_card_service._okpd2_from_lots(payload) is None


def test_44_security_fields_use_site_labels():
    payload = _payload(eis_open_data.card_44(_load("fz44_0818500000826003930.json")))
    assert _field(payload, "Требуется обеспечение заявки") == "Да"
    assert _field(payload, "Размер обеспечения заявки") == "17 562 525,98 ₽ (5 %)"
    assert _field(payload, "Размер обеспечения исполнения контракта") == "35 125 051,95 ₽ (10 %)"
    assert _field(payload, "Реквизиты счета для учета операций со средствами, поступающими заказчику").startswith("p/c ")


def test_44_joint_purchase_does_not_guess_inn():
    data = _load("fz44_0818500000826003930.json")
    data["customers"] = ["2308077190", "2310000000"]
    payload = _payload(eis_open_data.card_44(data))
    assert customer_inn_from_card(payload) is None


def test_44_old_protocol_edition_is_inactive():
    data = _load("fz44_0818500000826003930.json")
    protocol = next(doc for doc in data["docs"] if "Protocol" in doc["doc_type"])
    newer = json.loads(json.dumps(protocol))
    newer["source"]["versionNumber"] = "2"
    newer["published_at"] = "2026-07-01T10:00:00"
    newer["source"]["commonInfo"]["publishDTInEIS"] = "2026-07-01T13:00:00+03:00"
    data["docs"].append(newer)
    rows = _payload(eis_open_data.card_44(data))["tables"]["protocols"]["rows"]
    assert [(row[2], row[3]) for row in rows] == [("1", "Недействующая"), ("2", "Действующая")]


def test_stamps():
    assert eis_open_data.local_stamp("2026-12-21T12:00:00", 4) == "21.12.2026 12:00 (МСК+4)"
    assert eis_open_data.local_stamp("2026-12-21T12:00:00", -1) == "21.12.2026 12:00 (МСК-1)"
    assert eis_open_data.local_stamp("2026-12-21T12:00:00", 0) == "21.12.2026 12:00 (МСК)"
    assert eis_open_data.local_stamp("2027-01-13T00:00:00", 2) == "13.01.2027"
    assert eis_open_data.zoned_stamp("2026-09-21T10:00:00+05:00") == "21.09.2026 08:00 (МСК)"
    assert eis_open_data.zoned_stamp("2026-09-23+03:00") == "23.09.2026"
    assert eis_card_dates.parse_card_datetime("21.12.2026 12:00 (МСК-1)") == datetime(2026, 12, 21, 12, 0, tzinfo=timezone(timedelta(hours=2)))


# --- адаптер Госплана ------------------------------------------------------------------------


def _adapter(monkeypatch, routes: dict[str, object], asked: list[str]) -> GosplanAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        body = routes.get(request.url.path)
        if isinstance(body, int):
            return httpx.Response(body, json={"detail": "x"})
        if body is None:
            return httpx.Response(404, json={"detail": "Документ не найден"})
        return httpx.Response(200, json=body)

    monkeypatch.setattr(
        GosplanAdapter, "_client",
        lambda self: httpx.Client(base_url="https://v2test.gosplan.info", transport=httpx.MockTransport(handler)),
    )
    return GosplanAdapter(sleep=lambda seconds: None)


def test_adapter_44_card_and_documents_share_one_request(monkeypatch):
    data = _load("fz44_0818500000826003930.json")
    number = data["purchase_number"]
    asked: list[str] = []
    adapter = _adapter(monkeypatch, {
        f"/fz44/purchases/{number}": data,
        f"/fz44/purchases/{number}/clarifications": [],
        "/fz44/contracts": [],
    }, asked)
    assert adapter.document_refs(number)  # файлы извещения — из того же ответа
    card = adapter.eis_card(number)
    assert card is not None and card.source == "gosplan"
    assert asked.count(f"/fz44/purchases/{number}") == 1  # второй раз — из памяти
    assert f"/fz44/purchases/{number}/notification" not in asked
    assert "/fz44/contracts" in asked  # этап 3 — договоры спрашиваются


def test_adapter_223_card_fails_whole_when_contracts_fail(monkeypatch):
    """Карточка без договоров из-за сбоя выглядела бы «договоров нет», следующая — «заключён»."""

    data = _load("fz223_32615819388.json")
    number = data["purchase_number"]
    asked: list[str] = []
    monkeypatch.setattr("app.adapters.http_utils.time.sleep", lambda seconds: None)
    adapter = _adapter(monkeypatch, {f"/fz223/purchases/{number}": data, "/fz223/contracts": 500}, asked)
    with pytest.raises(httpx.HTTPStatusError):
        adapter.eis_card(number)


def test_adapter_unknown_purchase_is_none(monkeypatch):
    asked: list[str] = []
    adapter = _adapter(monkeypatch, {}, asked)
    assert adapter.eis_card("32699999999") is None
    assert adapter.eis_card("0199999999999999999") is None
    assert adapter.purchase_details("32699999999") is None


def test_adapter_purchase_details_status(monkeypatch):
    data = _load("fz223_32615819388.json")
    asked: list[str] = []
    adapter = _adapter(monkeypatch, {f"/fz223/purchases/{data['purchase_number']}": data}, asked)
    details = adapter.purchase_details(data["purchase_number"])
    assert details.status == "completed" and details.price == Decimal("2767437782.50")


# --- отслеживание: смена источника карточки ----------------------------------------------------


def _snap(source, **extra):
    base = {
        "fields": {"application_end": "2026-04-06T10:00+03:00", "auction_date": None, "rebid_date": None,
                   "result_date": "2026-04-15T00:00+03:00", "price": "1.00", "status": "completed"},
        "security": {},
        "documents": {},
        "card_loaded": True,
        "card_source": source,
        "stage": None,
        "journal": {},
        "card_protocols": {},
        "card_contracts": {},
        "card_changes": {},
        "protocol_missing": False,
    }
    base.update(extra)
    return base


def test_switch_to_open_data_is_rebaseline_not_events():
    """Прежняя карточка (страница ЕИС, слепок без `card_source`) → открытые данные: другие
    названия протоколов, новые поля обеспечения и этап не становятся событиями в Bitrix24."""

    old = _snap(None, card_protocols={"Иной протокол №32615819388-01": {"revision": "1", "status": "Действующая"}})
    old.pop("card_source")
    payload = _payload(eis_open_data.card_223(_load("fz223_32615819388.json")))
    new = _snap(
        "gosplan",
        stage=eis_card_tables.official_stage(payload),
        card_protocols=eis_card_tables.documents_map(payload, "protocols"),
        card_changes=eis_card_tables.documents_map(payload, "changes"),
        security={name: value for name, value in eis_card_dates._fields(payload) if "обеспечени" in name},
        fields={**_snap(None)["fields"], "result_date": "2026-04-16T00:00+03:00"},
        protocol_missing=True,
    )
    assert diff_snapshots(old, new) == []
    # Следующая проверка на том же источнике сравнивает как обычно.
    newer = json.loads(json.dumps(new))
    newer["card_protocols"]["Протокол о заключении договора №32615819388-05"] = {"revision": "1", "status": "Действующая"}
    assert [c["event_type"] for c in diff_snapshots(new, newer)] == ["PROTOCOL_PUBLISHED"]


def test_switch_keeps_real_deadline_move():
    old = _snap("eis")
    moved = _snap("gosplan", fields={**_snap(None)["fields"], "application_end": "2026-04-13T10:00+03:00"})
    assert [c["event_type"] for c in diff_snapshots(old, moved)] == ["APPLICATION_END_CHANGED"]
    # Сдвиг на часы — это пояс, а не перенос.
    shifted = _snap("gosplan", fields={**_snap(None)["fields"], "application_end": "2026-04-06T11:00+03:00"})
    assert diff_snapshots(old, shifted) == []


def test_protocol_missing_waits_for_open_data_lag():
    fields = {"result_date": "2026-04-15T00:00:00+03:00"}
    now = datetime(2026, 4, 16, 12, 0, tzinfo=MSK)
    assert monitor._protocol_missing(fields, {}, {}, now=now) is True
    assert monitor._protocol_missing(fields, {}, {}, now=now, lag=monitor.OPEN_DATA_LAG) is False
    assert monitor._protocol_missing(fields, {}, {}, now=now + timedelta(days=1), lag=monitor.OPEN_DATA_LAG) is True


# --- sync_card --------------------------------------------------------------------------------


def _tender(db) -> Tender:
    source = Source(key=f"od_{uuid.uuid4().hex[:8]}", name="ЕИС", url="https://example.test", type="eis")
    db.add(source)
    db.flush()
    tender = Tender(source_id=source.id, external_id="32615819388", title="Поставка счётчиков", currency="RUB")
    db.add(tender)
    db.flush()
    return tender


def _card(stage: str) -> TenderCard:
    card = TenderCard(source="gosplan")
    card.sections = [
        CardSection("Сведения о закупке", [("Этап закупки", stage)]),
        CardSection("Сведения о заказчике", [("Наименование организации", "ПАО «Заказчик»"), ("ИНН", "5260200603")]),
    ]
    card.tables["protocols"] = CardTable("Протоколы", ["", "Наименование документа", "Редакция", "Статус", "Размещено"], [])
    return card


def _no_site(monkeypatch, asked: list[str]):
    def fail(client, url):
        asked.append(url)
        raise RuntimeError("Проверка браузера")

    monkeypatch.setattr(tender_card_service, "fetch_card", fail)


def test_sync_card_prefers_open_data(db_session, monkeypatch):
    tender = _tender(db_session)
    asked: list[str] = []
    _no_site(monkeypatch, asked)
    monkeypatch.setattr(tender_card_service, "open_data_card", lambda number: _card("Подача заявок"))
    record = tender_card_service.sync_card(db_session, tender, force=True)
    assert record.payload["source"] == "gosplan"
    assert asked == []  # сайт ЕИС не спрашивали
    assert tender.customer_inn == "5260200603"
    assert tender_card_service.card_source_of(record.payload) == "gosplan"


def test_sync_card_strict_reports_both_sources(db_session, monkeypatch):
    tender = _tender(db_session)
    asked: list[str] = []
    _no_site(monkeypatch, asked)

    def limit(number):
        raise RuntimeError("429 Too Many Requests")

    monkeypatch.setattr(tender_card_service, "open_data_card", limit)
    assert tender_card_service.sync_card(db_session, tender, force=True) is None
    with pytest.raises(tender_card_service.CardUnavailableError, match="Госплан.*429.*сайт ЕИС.*Проверка браузера"):
        tender_card_service.sync_card(db_session, tender, force=True, strict=True)


def test_sync_card_keeps_ai_sections_only_while_card_unchanged(db_session, monkeypatch):
    tender = _tender(db_session)
    _no_site(monkeypatch, [])
    monkeypatch.setattr(tender_card_service, "open_data_card", lambda number: _card("Подача заявок"))
    record = tender_card_service.sync_card(db_session, tender, force=True)
    record.payload = {**record.payload, "extra_sections": {"sections": {"x": ["y"]}}}
    db_session.commit()

    tender_card_service.sync_card(db_session, tender, force=True)
    assert db_session.get(TenderCardRow, tender.id).payload["extra_sections"] == {"sections": {"x": ["y"]}}

    monkeypatch.setattr(tender_card_service, "open_data_card", lambda number: _card("Работа комиссии"))
    tender_card_service.sync_card(db_session, tender, force=True)
    assert "extra_sections" not in db_session.get(TenderCardRow, tender.id).payload


def test_failed_open_data_does_not_swap_card_for_platform_one(db_session, monkeypatch):
    """Сбербанк-АСТ: сбой Госплана не заменяет карточку ЕИС беднее карточкой площадки."""

    tender = _tender(db_session)
    _no_site(monkeypatch, [])
    monkeypatch.setattr(tender_card_service, "open_data_card", lambda number: _card("Подача заявок"))
    tender_card_service.sync_card(db_session, tender, force=True)

    platform = TenderCard(source="sberbank_ast")
    platform.tables["events"] = CardTable("Журнал событий", ["Дата", "Событие"], [["01.12.2026", "Запрос разъяснений"]])
    monkeypatch.setattr(tender_card_service, "_platform_card", lambda tender: (platform, None))

    def limit(number):
        raise RuntimeError("429 Too Many Requests")

    monkeypatch.setattr(tender_card_service, "open_data_card", limit)
    record = tender_card_service.sync_card(db_session, tender, force=True)
    assert record.payload["source"] == "gosplan"
    with pytest.raises(tender_card_service.CardUnavailableError):
        tender_card_service.sync_card(db_session, tender, force=True, strict=True)


def test_old_card_without_source_counts_as_site():
    assert tender_card_service.card_source_of({"sections": [{"title": "x", "fields": []}]}) == "eis"
    assert tender_card_service.card_source_of({"extra_sections": {}}) is None
    assert tender_card_service.card_source_of(None) is None


@pytest.fixture(autouse=True)
def _fresh_gosplan_cache():
    gosplan._CACHE.clear()
    yield
    gosplan._CACHE.clear()
