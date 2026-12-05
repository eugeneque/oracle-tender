"""Условия договора и обеспечения для Bitrix24 (11.11.2026, раздел 95 ARCHITECTURE.md).

Модель не вызывается: ответ подставляется, проверяется то, что делает код вокруг неё —
числа и проценты только из текста, вид дней, «не требуется» только с цитатой, повторы,
комиссия в `deal_fields` только прямо указанной суммой, строки `contract_condition` вместо
коротких «Условий договора».
"""

from __future__ import annotations

import uuid

from app.models.source import Source
from app.models.tender import Tender
from app.models.tender_card import TenderCard
from app.models.tender_contract_conditions import TenderContractConditions
from app.models.tender_document import TenderDocument
from app.services import bitrix_ai_service, contract_conditions_service as service
from app.services.contract_conditions_service import ConditionAnswer, ConditionsAnswer

CONTRACT_TEXT = """Проект договора
3.2. Аванс в размере 30 % от цены договора выплачивается в течение 10 рабочих дней.
7.1. За просрочку поставки поставщик уплачивает пеню 0,1 % за каждый день просрочки.
8.1. Обеспечение исполнения договора не требуется.
Прочий текст без отношения к делу.
""" + "\n".join(f"Строка {i}" for i in range(200))


def _tender(db) -> Tender:
    source = Source(key=f"cc_{uuid.uuid4().hex[:8]}", name="ЕИС", url="https://example.test", type="eis")
    db.add(source)
    db.flush()
    tender = Tender(
        source_id=source.id,
        external_id=f"3262{uuid.uuid4().int % 10**7:07d}",
        title="Поставка счётчиков",
        currency="RUB",
        source_url="https://zakupki.gov.ru/epz/order/notice/ea20/view/common-info.html?regNumber=1",
    )
    db.add(tender)
    db.flush()
    db.add(
        TenderDocument(
            tender_id=tender.id,
            file_name="Проект договора.docx",
            source_url="https://example.test/contract.docx",
            extracted_text=CONTRACT_TEXT,
            document_class="contract",
        )
    )
    db.flush()
    return tender


def _cond(**kw) -> ConditionAnswer:
    base = dict(
        kind="PREPAYMENT", presence="PRESENT", value="30 % от цены договора в течение 10 рабочих дней",
        amount="", percent="30", base="от цены договора", term="в течение 10 рабочих дней", day_type="",
        trigger_event="с даты заключения договора", payer="заказчик", allowed_forms="", obligation_model="",
        result="", obligated_party="", document_form="", recurrence="", recurrence_period="",
        base_type="", vat="", guarantee_validity="", guarantee_requirements="",
        lot="1", document="Проект договора.docx", page="п. 3.2", quote="Аванс в размере 30 % от цены договора",
    )
    return ConditionAnswer(**{**base, **kw})


def _answer(*items: ConditionAnswer) -> ConditionsAnswer:
    return ConditionsAnswer(conditions=list(items))


def test_text_for_model_has_condition_fragments(db_session, client):
    tender = _tender(db_session)
    text = service.fragments_text(db_session, tender, 5000, service._CONDITIONS_RE)
    assert "=== Проект договора.docx ===" in text and "Аванс" in text and "пеню" in text
    assert "Строка 150" not in text


def test_parse_number_and_percent():
    assert service.parse_number("1 250 000,50 руб.") == 1250000.5
    assert service.parse_number("150000.00") == 150000
    assert service.parse_number("от 1 до 5 %") is None  # два числа — выбирать нельзя
    assert service.parse_number("") is None
    data = service.normalize(_answer(_cond(percent="130"), _cond(kind="PENALTY", percent="0,1", value="пеня")))
    assert "percent" not in data["conditions"][0]  # 130 % — не процент
    assert data["conditions"][1]["percent"] == 0.1


def test_day_type_from_term_only_when_named():
    data = service.normalize(
        _answer(
            _cond(),
            _cond(kind="WARRANTY", value="24 месяца", term="24 месяца с даты ввода", percent=""),
            _cond(kind="SIGNING_DEADLINE", value="5 дней", term="в течение 5 дней", day_type="calendar", percent=""),
        )
    )
    by_kind = {c["kind"]: c for c in data["conditions"]}
    assert by_kind["PREPAYMENT"]["day_type"] == "WORKING"  # «10 рабочих дней» в самом сроке
    assert "day_type" not in by_kind["WARRANTY"]  # вид дней не назван — не «календарные»
    assert by_kind["SIGNING_DEADLINE"]["day_type"] == "CALENDAR"


def test_not_required_needs_quote_and_unknown_dropped():
    data = service.normalize(
        _answer(
            _cond(kind="CONTRACT_SECURITY", presence="NOT_REQUIRED", value="", percent="", quote="не требуется"),
            _cond(kind="APPLICATION_SECURITY", presence="NOT_REQUIRED", value="", percent="", quote=""),
            _cond(kind="UNKNOWN_KIND"),
            _cond(kind="POSTPAYMENT", value="", term="", percent="", amount=""),  # пустое условие
        )
    )
    assert [c["kind"] for c in data["conditions"]] == ["CONTRACT_SECURITY"]
    assert data["conditions"][0]["presence"] == "NOT_REQUIRED"


def test_single_kinds_deduped_multi_kept_and_order():
    data = service.normalize(
        _answer(
            _cond(kind="PENALTY", value="Пеня за просрочку поставки", percent="0.1"),
            _cond(),
            _cond(value="другая формулировка аванса"),  # второй аванс того же лота — повтор
            _cond(kind="PENALTY", value="Штраф за неисполнение", percent="10"),
            _cond(kind="PREPAYMENT", lot="2", value="аванс по лоту 2"),
            _cond(kind="CUSTOMER_OBLIGATION", value="лимит", obligation_model="limit_only", percent=""),
            _cond(kind="WARRANTY", value="12 месяцев", obligation_model="LIMIT_ONLY", percent=""),
        )
    )
    kinds = [(c["kind"], c["lot_number"]) for c in data["conditions"]]
    assert kinds == [  # порядок вкладки «Договор» — порядок KINDS
        ("WARRANTY", "1"), ("PREPAYMENT", "1"), ("PREPAYMENT", "2"), ("PENALTY", "1"), ("PENALTY", "1"),
        ("CUSTOMER_OBLIGATION", "1"),
    ]
    assert data["conditions"][-1]["obligation_model"] == "LIMIT_ONLY"
    assert "obligation_model" not in data["conditions"][0]  # модель обязательств — только у своего вида


def test_platform_commission_only_explicit_amount():
    tariff = service.normalize(_answer(_cond(kind="PLATFORM_COMMISSION", value="1 % от НМЦК", percent="1", amount="")))
    assert service.platform_commission(tariff["conditions"]) is None  # тариф не пересчитываем
    explicit = service.normalize(_answer(_cond(kind="PLATFORM_COMMISSION", value="2000 руб.", percent="", amount="2 000")))
    assert service.platform_commission(explicit["conditions"]) == 2000


def test_extract_replaces_previous_and_keeps_them_on_failure(db_session, client, monkeypatch):
    tender = _tender(db_session)
    monkeypatch.setattr(service, "run_structured", lambda *a, **k: _answer(_cond()))
    assert service.extract(db_session, tender) == {"conditions": 1}

    def boom(*a, **k):
        raise RuntimeError("модель недоступна")

    monkeypatch.setattr(service, "run_structured", boom)
    try:
        service.extract(db_session, tender)
    except RuntimeError:
        pass
    assert len(service.get_conditions(db_session, tender)["conditions"]) == 1  # прежнее осталось


def test_bitrix_rows_replace_short_contract_terms(db_session, client, monkeypatch):
    tender = _tender(db_session)
    db_session.add(
        TenderCard(
            tender_id=tender.id,
            payload={"extra_sections": {"sections": {"contract_terms": ["Аванс 30 %"], "special_conditions": ["Шефмонтаж"]}}},
        )
    )
    db_session.flush()

    # Без структурного разбора — прежние короткие строки.
    sections = bitrix_ai_service.build_sections(db_session, tender)
    assert [r["title"] for r in sections["contract"] if r["type"] == "contract_condition" and r["key"] != "price-vat-22"] == ["Условие договора 1"]

    monkeypatch.setattr(
        service,
        "run_structured",
        lambda *a, **k: _answer(
            _cond(),
            _cond(kind="PENALTY", value="Пеня 0,1 % за день", percent="0,1"),
            _cond(kind="CONTRACT_SECURITY", presence="NOT_REQUIRED", value="", percent="", quote="не требуется"),
            _cond(kind="APPLICATION_SECURITY", value="1 % НМЦК", percent="1", quote=""),
            _cond(kind="PLATFORM_COMMISSION", value="2000 руб.", percent="", amount="2000"),
        ),
    )
    service.extract(db_session, tender)
    sections = bitrix_ai_service.build_sections(db_session, tender)
    rows = {r["data"]["condition_kind"]: r for r in sections["contract"] if r["type"] == "contract_condition" and r["key"] != "price-vat-22"}
    assert set(rows) == {"PREPAYMENT", "PENALTY", "CONTRACT_SECURITY", "PLATFORM_COMMISSION"}
    assert "Условие договора 1" not in [r["title"] for r in sections["contract"]]  # не дублируется
    assert [r["type"] for r in sections["contract"]].count("obligation") == 1  # особые условия остались

    prepayment = rows["PREPAYMENT"]
    assert prepayment["key"] == "contract-condition-prepayment-lot-1"
    assert prepayment["title"] == "Аванс (предоплата)" and prepayment["status"] == "extracted"
    assert prepayment["data"]["percent"] == 30 and prepayment["data"]["day_type"] == "рабочие"
    assert prepayment["evidence"] == [
        {"document": "Проект договора.docx", "page": "п. 3.2", "quote": "Аванс в размере 30 % от цены договора"}
    ]
    assert rows["PENALTY"]["status"] == "requires_review"  # санкции — всегда на проверку
    assert rows["CONTRACT_SECURITY"]["data"]["condition"].startswith("Не требуется")

    (security,) = [r for r in sections["preparation"] if r["title"] == "Обеспечение заявки"]
    assert security["type"] == "checklist" and security["status"] == "requires_review"  # без цитаты

    assert bitrix_ai_service.build_deal_fields(db_session, tender)["platform_commission"] == 2000

    again = bitrix_ai_service.build_sections(db_session, tender)
    assert [r["key"] for r in again["contract"]] == [r["key"] for r in sections["contract"]]


def test_contract_conditions_api(client, admin_token):
    from app.db.session import SessionLocal

    headers = {"Authorization": f"Bearer {admin_token}"}
    with SessionLocal() as db:
        tender = _tender(db)
        db.commit()
        tender_id = str(tender.id)
    response = client.get(f"/tenders/{tender_id}/contract-conditions", headers=headers)
    assert response.status_code == 200 and response.json() == {"conditions": [], "not_extracted": [], "extracted": False}
    assert client.get(f"/tenders/{uuid.uuid4()}/contract-conditions", headers=headers).status_code == 404


def test_supplier_obligation_has_party_form_and_recurrence(db_session, client, monkeypatch):
    tender = _tender(db_session)
    monkeypatch.setattr(
        service,
        "run_structured",
        lambda *a, **k: _answer(_cond(
            kind="SUPPLIER_OBLIGATION",
            value="Предоставлять отчёт о поставках",
            trigger_event="после каждой отгрузки",
            term="в течение 5 рабочих дней",
            result="отчёт с подписью заказчика",
            obligated_party="поставщик",
            document_form="форма по приложению № 4",
            recurrence="ежемесячно",
            recurrence_period="до окончания срока договора",
            page="п. 6.2",
        )),
    )
    service.extract(db_session, tender)
    sections = bitrix_ai_service.build_sections(db_session, tender)
    row = next(r for r in sections["contract"] if r["type"] == "obligation" and r["data"].get("action") == "Предоставлять отчёт о поставках")
    assert row["data"]["obligated_party"] == "поставщик"
    assert row["data"]["document_form"] == "форма по приложению № 4"
    assert row["data"]["recurrence"] == "ежемесячно"
    assert row["data"]["recurrence_period"] == "до окончания срока договора"
    assert row["data"]["result_form"] == "отчёт с подписью заказчика"
    assert row["evidence"][0]["page"] == "п. 6.2"

    # Записи, извлечённые до появления новых атрибутов, остаются совместимыми.
    payload = service.get_conditions(db_session, tender)["conditions"][0]
    payload.pop("recurrence")
    assert bitrix_ai_service.build_sections(db_session, tender)["contract"]


# --- раздел 156: обеспечение — база, НДС, гарантия, противоречия, «не удалось извлечь» -----------


def test_security_fields_and_advance_security(db_session):
    tender = _tender(db_session)
    service.save_answer(db_session, tender, _answer(
        _cond(kind="CONTRACT_SECURITY", value="10 % от НМЦК", percent="10", base="от НМЦК", base_type="nmck",
              vat="WITH_VAT", term="до заключения договора", allowed_forms="банковская гарантия, денежные средства",
              guarantee_validity="не менее срока действия договора плюс один месяц",
              guarantee_requirements="безотзывная, банк из перечня Минфина", lot=""),
        _cond(kind="ADVANCE_SECURITY", value="в размере аванса", percent="", base_type="ADVANCE_AMOUNT"),
        _cond(kind="PREPAYMENT", base_type="NMCK", vat="WITH_VAT"),
    ))
    by_kind = {c["kind"]: c for c in service.get_conditions(db_session, tender)["conditions"]}
    security = by_kind["CONTRACT_SECURITY"]
    assert security["base_type"] == "NMCK" and security["vat"] == "WITH_VAT"
    assert security["guarantee_validity"].startswith("не менее") and security["all_lots"] is True
    assert "base_type" not in by_kind["PREPAYMENT"]  # поля обеспечения — только у обеспечения
    sections = {name: [] for name in bitrix_ai_service.SECTIONS}
    bitrix_ai_service._contract_condition_rows(db_session, tender, sections)
    rows = {r["data"]["condition_kind"]: r for r in sections["contract"]}
    data = rows["CONTRACT_SECURITY"]["data"]
    assert data["calculation_base_type"] == "НМЦК" and data["vat"] == "С НДС" and data["presence"] == "Указано"
    assert data["guarantee_requirements"] == "безотзывная, банк из перечня Минфина"
    assert rows["ADVANCE_SECURITY"]["title"] == "Обеспечение возврата аванса"
    assert rows["ADVANCE_SECURITY"]["data"]["calculation_base_type"] == "Сумма аванса"


def test_conflicting_security_kept_with_both_sources(db_session):
    tender = _tender(db_session)
    data = service.normalize(_answer(
        _cond(kind="CONTRACT_SECURITY", value="5 %", percent="5", document="Извещение.pdf"),
        _cond(kind="CONTRACT_SECURITY", value="пять процентов", percent="5", document="Проект договора.docx"),
        _cond(kind="CONTRACT_SECURITY", value="10 %", percent="10", document="Проект договора.docx"),
        _cond(kind="APPLICATION_SECURITY", presence="NOT_REQUIRED", value="", percent="", quote="не требуется"),
        _cond(kind="APPLICATION_SECURITY", value="1 %", percent="1", document="Извещение.pdf"),
    ))
    security = [c for c in data["conditions"] if c["kind"] == "CONTRACT_SECURITY"]
    assert [c["percent"] for c in security] == [5, 10] and all(c["conflict"] for c in security)
    application = [c for c in data["conditions"] if c["kind"] == "APPLICATION_SECURITY"]
    assert [c["presence"] for c in application] == ["NOT_REQUIRED", "PRESENT"]

    db_session.add(TenderContractConditions(tender_id=tender.id, payload=data))
    db_session.flush()
    sections = {name: [] for name in bitrix_ai_service.SECTIONS}
    bitrix_ai_service._contract_condition_rows(db_session, tender, sections)
    rows = [r for r in sections["contract"] if r["data"]["condition_kind"] == "CONTRACT_SECURITY"]
    assert rows[0]["key"] == "contract-condition-contract-security-lot-1"  # первая — прежний ключ
    assert rows[1]["key"] != rows[0]["key"] and rows[1]["title"].endswith("вариант 2")
    assert all(r["status"] == bitrix_ai_service.STATUS_REVIEW and r["data"]["conflict"] == "Да" for r in rows)


def test_mentioned_but_not_extracted_security(db_session):
    tender = _tender(db_session)
    db_session.add(TenderDocument(
        tender_id=tender.id, file_name="Извещение.pdf", source_url="https://example.test/notice.pdf",
        extracted_text="Размер обеспечения заявки указан в приложении 3.\nОбеспечение исполнения гарантийных обязательств: 1 %.",
        document_class="notice",
    ))
    db_session.flush()
    service.save_answer(db_session, tender, _answer(
        _cond(kind="WARRANTY_SECURITY", value="1 %", percent="1"),
        _cond(kind="CONTRACT_SECURITY", presence="NOT_REQUIRED", value="", percent="", quote="не требуется"),
    ))
    found = service.get_conditions(db_session, tender)
    assert found["not_extracted"] == [
        {"kind": "APPLICATION_SECURITY", "document": "Извещение.pdf", "quote": "Размер обеспечения заявки указан в приложении 3."}
    ]  # гарантийные разобраны, «исполнения гарантийных» — не обеспечение договора
    sections = {name: [] for name in bitrix_ai_service.SECTIONS}
    bitrix_ai_service._contract_condition_rows(db_session, tender, sections)
    (row,) = sections["preparation"]
    assert row["key"] == "contract-condition-application-security-lot-1"  # удачный разбор обновит её же
    assert row["data"]["presence"] == "Не удалось извлечь" and row["status"] == bitrix_ai_service.STATUS_REVIEW
    assert row["evidence"][0]["document"] == "Извещение.pdf"


def test_common_condition_goes_to_every_lot(db_session, monkeypatch):
    tender = _tender(db_session)
    service.save_answer(db_session, tender, _answer(
        _cond(kind="CONTRACT_SECURITY", value="5 %", percent="5", lot=""),
        _cond(kind="APPLICATION_SECURITY", value="1 %", percent="1", lot="2"),
    ))
    monkeypatch.setattr(bitrix_ai_service, "procedure_lots", lambda db, t: [{"lot_number": "1"}, {"lot_number": "2"}])
    sections = {name: [] for name in bitrix_ai_service.SECTIONS}
    bitrix_ai_service._contract_condition_rows(db_session, tender, sections)
    (common,) = sections["contract"]
    assert common["data"]["lot_numbers"] == ["1", "2"] and "lot_number" not in common["data"]
    assert bitrix_ai_service._lot_sections(sections, "2")["contract"][0]["data"]["lot_number"] == "2"
    assert "preparation" not in bitrix_ai_service._lot_sections(sections, "1")  # обеспечение заявки лота 2


def test_security_from_notice_reaches_model_despite_long_tz(db_session, monkeypatch):
    """Сделка 2092 (05.12.2026): длинное ТЗ с «сроками» и «гарантией» съедало окно, обеспечение
    из извещения (последний документ) до модели не доходило. Теперь у него своя доля окна."""

    tender = _tender(db_session)
    db_session.add(TenderDocument(
        tender_id=tender.id, file_name="ТЗ.docx", source_url="https://example.test/tz.docx", document_class="tz_description",
        extracted_text="\n".join(f"{i}. Гарантийный срок прибора {i} — 5 лет, срок поставки 30 дней." for i in range(3000)),
    ))
    db_session.add(TenderDocument(
        tender_id=tender.id, file_name="Извещение.doc", source_url="https://example.test/notice.doc", document_class="notice",
        extracted_text="Прочее\n" * 50 + "Размер обеспечения заявки: 1 % от НМЦД.\n" + "Прочее\n" * 50,
    ))
    db_session.flush()
    seen = {}

    def fake(db, **kw):
        seen["text"] = kw["user_text"]
        return _answer()

    monkeypatch.setattr(service, "fit_chars", lambda *a, **k: 20_000)
    monkeypatch.setattr(service, "run_structured", fake)
    service.extract(db_session, tender)
    assert "Размер обеспечения заявки: 1 % от НМЦД." in seen["text"]
    assert len(seen["text"]) < 21_000
    # модель обеспечение не вернула — «не удалось извлечь» с документом-источником
    kinds = {m["kind"]: m for m in service.get_conditions(db_session, tender)["not_extracted"]}
    assert kinds["APPLICATION_SECURITY"]["document"] == "Извещение.doc"
