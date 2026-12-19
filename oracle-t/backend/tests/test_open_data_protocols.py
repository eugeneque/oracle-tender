"""Протоколы и победители из открытых данных ЕИС через Госплан (16.12.2026, раздел 199).

Образцы — настоящие ответы Госплана (урезаны и обезличены): закупка 44-ФЗ 0818500000826003930
и её контракт 2230807719026000052, закупка 223-ФЗ 32615819388 и её договор
55260200603260018390000 (поставщика в открытых данных у договоров 223-ФЗ нет — сверено на 13
договорах пяти закупок).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.adapters import eis_file_list, eis_open_data
from app.adapters.base import DocumentRef
from app.models.source import Source
from app.models.tender import Tender
from app.models.tender_document import DocumentClass, ParseStatus, TenderDocument
from app.models.tender_event import TenderEvent
from app.models.tender_winner import WinnerSource
from app.services import document_service, eis_card_tables, tender_event_service, tender_winner_service
from app.services.tender_monitor_service import diff_snapshots
from tests.test_eis_open_data import _adapter, _load, _payload, _snap

FINAL_44 = "Протокол подведения итогов определения поставщика (подрядчика, исполнителя) №ИЭОК1"
FINAL_44_URL = "https://zakupki.gov.ru/44fz/filestore/public/1.0/download/priz/file.html?uid=72B7D5A21A084E4D922C9F43D45414F4"
FINAL_223 = "Протокол заседания комиссии по подведению итогов №32615819388-04"


# --- файлы протоколов ------------------------------------------------------------------------


def test_44_protocol_print_form_is_a_protocol_document():
    """Печатная форма протокола 44-ФЗ — файл площадки в хранилище ЕИС; имени у неё в данных нет,
    оно берётся из названия протокола, как в карточке, а класс — «Протокол»."""

    refs = eis_file_list.gosplan_44_protocols(_load("fz44_0818500000826003930.json"))
    assert refs == [DocumentRef(file_name=f"{FINAL_44}.docx", url=FINAL_44_URL, document_class="protocol")]


def test_44_ministry_print_page_is_not_a_file():
    """Печатная форма ЕИС (`printFormInfo`) — страница сайта за проверкой браузера: не берём."""

    doc = {"doc_type": "epProtocolEF2020Final", "source": {
        "commonInfo": {"docNumber": "ИЭА1"},
        "printFormInfo": {"url": "https://zakupki.gov.ru/epz/order/notice/printForm/view.html?regNumber=1"},
        "attachmentsInfo": {"attachmentInfo": {"publishedContentId": "ABC", "fileName": "Приложение 1.pdf"}},
    }}
    refs = eis_file_list.protocol_files_44(doc, eis_open_data.protocol_name_44(doc))
    assert [(r.file_name, r.document_class) for r in refs] == [("Приложение 1.pdf", "protocol")]
    assert refs[0].url.endswith("uid=ABC")


def test_adapter_44_documents_include_protocols(monkeypatch):
    data = _load("fz44_0818500000826003930.json")
    adapter = _adapter(monkeypatch, {f"/fz44/purchases/{data['purchase_number']}": data}, [])
    refs = adapter.document_refs(data["purchase_number"])
    assert refs[-1].url == FINAL_44_URL and refs[-1].document_class == "protocol"
    assert all(ref.document_class is None for ref in refs[:-1])  # файлы извещения — по имени


def test_223_protocol_files_are_protocols_whatever_the_name():
    refs = eis_file_list.gosplan_223_attachments(_load("fz223_32615819388.json"))
    protocols = [ref.file_name for ref in refs if ref.document_class == "protocol"]
    assert protocols == [
        "0040-ЦП-26-1 Протокол заседания - 1.docx",
        "0040-ЦП-26-2 Протокол заседания - 2.docx",
        "0040-ЦП-26-3 Протокол заседания - 3.docx",
        "0040-ЦП-26-4 Протокол заседания - 4.docx",
    ]
    assert all(ref.document_class is None for ref in refs if ref.file_name not in protocols)


def test_card_knows_files_of_each_protocol():
    payload44 = _payload(eis_open_data.card_44(_load("fz44_0818500000826003930.json")))
    assert eis_card_tables.file_owners(payload44, "protocols") == {FINAL_44_URL: FINAL_44}

    payload223 = _payload(eis_open_data.card_223(_load("fz223_32615819388.json")))
    owners = eis_card_tables.file_owners(payload223, "protocols")
    assert len(owners) == 4 and set(owners.values()) <= set(eis_card_tables.documents_map(payload223, "protocols"))
    assert FINAL_223 in owners.values()


# --- отслеживание: один протокол — одно событие ------------------------------------------------


def _with_protocol(snapshot: dict, name: str, url: str, *, file_listed: bool = True) -> dict:
    out = json.loads(json.dumps(snapshot))
    out["card_protocols"][name] = {"name": name, "revision": "1", "status": "Действующая", "placed": "2026-06-30T18:07+03:00"}
    out["protocol_files"] = {**out.get("protocol_files", {}), url: name}
    if file_listed:
        out["documents"][url] = {"name": f"{name}.docx", "class": "protocol"}
    return out


def test_file_of_known_protocol_is_not_news():
    """С 16.12.2026 в документы 44-ФЗ попадают печатные формы протоколов: файл протокола, который
    карточка уже знала, не даёт «Опубликован протокол» второй раз."""

    old = _with_protocol(_snap("gosplan"), FINAL_44, FINAL_44_URL, file_listed=False)
    new = _with_protocol(_snap("gosplan"), FINAL_44, FINAL_44_URL)
    assert diff_snapshots(old, new) == []


def test_new_protocol_is_one_event_with_its_file():
    old = _snap("gosplan", protocol_files={})
    new = _with_protocol(_snap("gosplan"), FINAL_44, FINAL_44_URL)
    changes = diff_snapshots(old, new)
    assert [(c["event_type"], c["field_key"]) for c in changes] == [("PROTOCOL_PUBLISHED", f"card-protocol:{FINAL_44}")]
    assert changes[0]["source_url"] == FINAL_44_URL
    assert changes[0]["data"]["is_final"] is True


def test_new_protocol_whose_file_comes_later_is_still_one_event():
    old = _snap("gosplan", protocol_files={})
    card_only = _with_protocol(_snap("gosplan"), FINAL_44, FINAL_44_URL, file_listed=False)
    first = diff_snapshots(old, card_only)
    assert [c["event_type"] for c in first] == ["PROTOCOL_PUBLISHED"] and "source_url" not in first[0]
    assert diff_snapshots(card_only, _with_protocol(_snap("gosplan"), FINAL_44, FINAL_44_URL)) == []


def test_protocol_files_on_source_switch_are_rebaseline():
    old = _snap("eis")
    new = _with_protocol(_snap("gosplan"), FINAL_44, FINAL_44_URL)
    assert diff_snapshots(old, new) == []


def test_other_new_files_still_reported():
    """Файл не из таблицы протоколов (новое ТЗ, разъяснение) — событие, как раньше; и файл
    протокола у слепка без таблицы протоколов (снят до раздела 113) — тоже."""

    old = _snap("gosplan")
    new = _with_protocol(_snap("gosplan"), FINAL_44, FINAL_44_URL)
    new["documents"]["https://zakupki.gov.ru/x?uid=TZ"] = {"name": "ТЗ (изм.).docx", "class": "tz_description"}
    types = sorted(c["event_type"] for c in diff_snapshots(old, new))
    assert types == ["PROTOCOL_PUBLISHED", "TECHNICAL_REQUIREMENT_CHANGED"]

    legacy = {key: value for key, value in _snap("gosplan").items() if key != "card_protocols"}
    keys = [c["field_key"] for c in diff_snapshots(legacy, new)]
    assert f"doc:{FINAL_44_URL}" in keys


def _tender(db, number: str = "0818500000826003930") -> Tender:
    source = Source(key=f"odp_{uuid.uuid4().hex[:8]}", name="ЕИС", url="https://example.test", type="eis")
    db.add(source)
    db.flush()
    tender = Tender(
        source_id=source.id, external_id=number, registry_number=number, title="Содержание дорог",
        currency="RUB", source_url=f"https://zakupki.gov.ru/epz/order/notice/ok20/view/common-info.html?regNumber={number}",
    )
    db.add(tender)
    db.flush()
    return tender


def test_card_protocol_event_carries_document_row(db_session):
    """Строка документа уходит в Bitrix24 и с событием карточки, если у него ссылка на файл."""

    tender = _tender(db_session)
    db_session.add(TenderDocument(
        tender_id=tender.id, file_name=f"{FINAL_44}.docx", file_type=".docx", source_url=FINAL_44_URL,
        document_class="protocol", parse_status=ParseStatus.SUCCESS.value,
    ))
    db_session.flush()
    with_file = TenderEvent(
        tender_id=tender.id, event_id="e1", event_type="PROTOCOL_PUBLISHED", field_key=f"card-protocol:{FINAL_44}",
        title="x", source_url=FINAL_44_URL, effective_at=datetime(2026, 6, 30, 15, 7, tzinfo=timezone.utc),
    )
    without_file = TenderEvent(
        tender_id=tender.id, event_id="e2", event_type="PROTOCOL_PUBLISHED", field_key="card-protocol:Другой",
        title="x", source_url=tender.source_url,
    )
    rows = tender_event_service.event_document_rows(db_session, tender, [with_file, without_file])
    assert len(rows) == 1


# --- класс уже сохранённых файлов ------------------------------------------------------------


def test_saved_protocol_files_get_protocol_class(db_session, monkeypatch, tmp_path):
    """Файл протокола 223-ФЗ, сохранённый раньше как «Прочее» (по имени), становится протоколом —
    его прочтёт разбор итогов; новые файлы сразу получают класс источника."""

    tender = _tender(db_session, "32616122042")
    old_url = "https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/file.html?uid=P1"
    new_url = "https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/file.html?uid=P3"
    db_session.add(TenderDocument(
        tender_id=tender.id, file_name="0089-КР-26-1_32616122042_общие ч.doc", file_type=".doc", source_url=old_url,
        document_class=document_service.classify_document("0089-КР-26-1_32616122042_общие ч.doc"),
        parse_status=ParseStatus.SUCCESS.value, storage_path="x",
    ))
    db_session.flush()
    monkeypatch.setattr(document_service, "list_document_refs", lambda t: [
        DocumentRef(file_name="0089-КР-26-1_32616122042_общие ч.doc", url=old_url, document_class="protocol"),
        DocumentRef(file_name="0089-КР-26-3_32616122042_итоговый.docx", url=new_url, document_class="protocol"),
    ])
    monkeypatch.setattr(document_service, "get_storage_root", lambda: tmp_path)
    monkeypatch.setattr(document_service, "DELAY_BETWEEN_DOCUMENTS_SECONDS", 0)
    monkeypatch.setattr(document_service, "_download_bytes", lambda url, attempts=None: "текст протокола".encode())

    assert document_service.refresh_tender_documents(db_session, tender, force=True) is None
    classes = {d.source_url: d.document_class for d in document_service.list_tender_documents(db_session, tender.id)}
    assert classes == {old_url: DocumentClass.PROTOCOL.value, new_url: DocumentClass.PROTOCOL.value}


# --- победитель по договору ------------------------------------------------------------------


def test_44_contract_gives_winner():
    item = _load("fz44_contracts_0818500000826003930.json")[0]
    found = eis_open_data.contract_winner(item, _load("fz44_contract_2230807719026000052.json"), law="44")
    assert found == {
        "number": "2230807719026000052",
        "supplier": 'НЕПУБЛИЧНОЕ АКЦИОНЕРНОЕ ОБЩЕСТВО "КАНЕВСКОЕ ДОРОЖНОЕ РЕМОНТНО-СТРОИТЕЛЬНОЕ УПРАВЛЕНИЕ"',
        "supplier_inn": "2334019678",
        "price": 351250519.54,
        "concluded": "13.07.2026",
        "url": "https://zakupki.gov.ru/epz/contract/contractCard/common-info.html?reestrNumber=2230807719026000052",
        "law": "44",
        "status": "Действующая",
        "contract_status": "Исполнение",
        "execution_end": "13.08.2027",
        "lot": None,
        "published": "13.07.2026 16:05 (МСК)",
    }


def test_223_contract_without_supplier_keeps_contract_facts():
    """У 223-ФЗ поставщика в открытых данных нет, но договор — факт: номер, дата, цена, срок
    исполнения уходят в «Итог закупки» и Bitrix24 (раздел 231, сделка 2092)."""

    item = _load("fz223_contracts_32615819388.json")[0]
    found = eis_open_data.contract_winner(item, _load("fz223_contract_55260200603260018390000.json"), law="223")
    assert found["supplier"] is None and found["supplier_inn"] is None
    assert found["number"] == "55260200603260018390000"
    assert (found["concluded"], found["execution_end"], found["contract_status"]) == ("04.05.2026", "31.12.2026", "Заключён")


def test_individual_supplier_name():
    card = {"docs": [{"doc_type": "contract", "source": {"versionNumber": "1", "suppliersInfo": {"supplierInfo": {
        "individualPersonRF": {"lastName": "Петров", "firstName": "Пётр", "middleName": "Петрович", "INN": "500100732259"}}}}}]}
    found = eis_open_data.contract_winner({"reg_num": "1", "price": 10}, card, law="44")
    assert (found["supplier"], found["supplier_inn"], found["price"]) == ("Петров Пётр Петрович", "500100732259", 10.0)


def test_adapter_prefers_our_contract_and_skips_annulled(monkeypatch):
    contract = _load("fz44_contract_2230807719026000052.json")
    number = "0818500000826003930"
    items = [
        {"reg_num": "1", "purchase_number": number, "stage": "IN", "suppliers": ["7700000000"], "published_at": "2026-07-01"},
        {"reg_num": "2", "purchase_number": number, "stage": "E", "suppliers": ["7711111111"], "published_at": "2026-07-02"},
        {"reg_num": "3", "purchase_number": number, "stage": "E", "suppliers": ["2334019678"], "published_at": "2026-07-03"},
    ]
    asked: list[str] = []
    adapter = _adapter(monkeypatch, {"/fz44/contracts": items, "/fz44/contracts/3": contract, "/fz44/contracts/2": {}}, asked)
    found = adapter.winner_contract(number, {"2334019678"})
    assert found["number"] == "3" and found["supplier_inn"] == "2334019678"
    assert asked == ["/fz44/contracts", "/fz44/contracts/3"]


def test_adapter_223_looks_at_one_card(monkeypatch):
    items = _load("fz223_contracts_32615819388.json")
    asked: list[str] = []
    adapter = _adapter(monkeypatch, {"/fz223/contracts": items}, asked)
    found = adapter.winner_contract("32615819388")
    # Первый по времени размещения из списка; карточки нет (404) — данные из списка.
    assert found["number"] == "55260200603260016780000" and found["supplier"] is None
    assert len(asked) == 2  # список и одна карточка (её нет — 404)


# --- раздел «Завершённые» --------------------------------------------------------------------


NOW = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)


@pytest.fixture()
def site(monkeypatch):
    """Сайт ЕИС: по умолчанию закрыт проверкой браузера; вызовы — в `calls`."""

    from app.adapters import eis_registries

    calls: list[str] = []

    def closed(number, law, known=None):
        calls.append(number)
        raise RuntimeError("Проверка браузера")

    monkeypatch.setattr(eis_registries, "fetch_winner_contract", closed)
    return calls


def _finished(db) -> Tender:
    tender = _tender(db)
    tender.status = "completed"
    tender.application_end = NOW - timedelta(days=30)
    db.flush()
    return tender


def test_winner_from_open_data_contract(db_session, monkeypatch, site):
    entry = eis_open_data.contract_winner(
        _load("fz44_contracts_0818500000826003930.json")[0], _load("fz44_contract_2230807719026000052.json"), law="44"
    )
    monkeypatch.setattr(tender_winner_service, "open_data_contract", lambda db, number: entry)
    row = tender_winner_service.check(db_session, _finished(db_session), now=NOW)
    assert row.source == WinnerSource.CONTRACT
    assert row.winner_inn == "2334019678" and row.contract_number == "2230807719026000052"
    assert str(row.concluded_on) == "2026-07-13" and row.last_error is None and row.next_check_at is None
    assert site == []


def test_no_contract_in_open_data_is_not_an_error(db_session, monkeypatch, site):
    """Госплан ответил «договора нет» — сайт ЕИС (за проверкой браузера) не спрашивается, и
    проверка не считается сбоем: повтор по обычному расписанию."""

    monkeypatch.setattr(tender_winner_service, "open_data_contract", lambda db, number: None)
    row = tender_winner_service.check(db_session, _finished(db_session), now=NOW)
    assert row.winner_name is None and row.last_error is None
    assert row.next_check_at == NOW + timedelta(days=1)
    assert site == []


def test_both_sources_down_is_an_error_with_both_reasons(db_session, site):
    # conftest: «Госплан не ответил»; сайт ЕИС — проверка браузера.
    row = tender_winner_service.check(db_session, _finished(db_session), now=NOW)
    assert "Госплан" in row.last_error and "Проверка браузера" in row.last_error
    assert site == ["0818500000826003930"]
