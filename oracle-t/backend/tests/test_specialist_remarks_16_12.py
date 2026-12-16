"""Замечания тендерного специалиста 16.12.2026 (раздел 204 ARCHITECTURE.md): каталог (ПП 719,
габариты и класс точности НАРТИС, руководство i-PROM, включение МИРТЕК-32-РУ-SP31/D37) и
тендеры (тепловые узлы, ИТП и счётчики посетителей, копии Тендерплана, эталон КПЗ)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select

from app.adapters.mirtek_catalog import CatalogProductDetails, DocumentLink
from app.models import Manufacturer, Product, Tender
from app.models.manufacturer import ProductCharacteristic
from app.models.registry_record import ProductRegistryRecord
from app.services import characteristic_values, manual_documents, meter_kind
from app.services.ai_relevance_service import rule_answer
from app.services.catalog_site_sync import _document_values
from app.services.meter_parameter_card import ParameterField, _foreign_housings
from app.services.registry_polling import AUTO_NOTE_PREFIX, is_auto_record

# --- Класс точности (замечание №3) ----------------------------------------------------------


def test_accuracy_class_by_standards_and_codes():
    norm = characteristic_values.normalise_accuracy_class
    # NP71: в поле — номера стандартов, а не классы.
    assert norm("31819.21/31819.23") is None
    assert norm("1 по ГОСТ 31819.21-2012, 2 по ГОСТ 31819.23-2012") == "1/2"
    # НАРТИС-И300-W133: «5S/1» — класс 0,5S по активной, 1 по реактивной.
    assert norm("5S/1") == "0,5S/1"
    assert norm("A5SR1") == "0,5S/1"
    assert norm("1") == "1"
    assert characteristic_values.accuracy_class_is_valid("0,5S/1")


# --- Габариты (замечание №2) ------------------------------------------------------------------


def test_dimensions_are_plain_values():
    norm = characteristic_values.normalise_dimensions
    assert norm("длина: 266 мм, ширина: 170 мм, глубина: 89 мм") == "170×266×89 мм"
    keyed = norm(
        "длина: 225 мм (W111), 150 мм (W112); ширина: 132 мм (W111), 105 мм (W112); "
        "высота: 75 мм (W111), 62 мм (W112)"
    )
    assert keyed == "132×225×75 мм (W111); 105×150×62 мм (W112)"


def test_sizes_of_other_housings_are_not_shown_for_w113():
    product = Product(id=uuid.uuid4(), model_name="НАРТИС-И100-W113", model_code="НАРТИС-И100-W113")
    item = ParameterField(
        group_name="Конструкция",
        field_name="Габаритные размеры",
        variants=[{"keys": ["W111"], "value": "132×225×75 мм"}, {"keys": ["W112"], "value": "105×150×62 мм"}],
        shown_value="132×225×75 мм",
    )
    assert _foreign_housings(product, item)
    assert item.variants == [] and item.shown_value is None and item.vague


# --- Руководство i-PROM (замечание №5) --------------------------------------------------------


def test_operator_manual_of_configurator_is_not_device_manual():
    assert not manual_documents.is_device_manual("Руководство оператора", "https://x/i-prom-configurator-ro.pdf")
    assert not manual_documents.is_device_manual("Описание типа", "https://x/i-prom3z-ot.pdf")
    assert manual_documents.manual_rank("Руководство по эксплуатации", "https://x/re.pdf") > manual_documents.manual_rank(
        "Руководство пользователя", "https://x/rp.pdf"
    )

    details = CatalogProductDetails(
        url="https://i-prom.test/1",
        documents=[
            DocumentLink(group="docs", title="Руководство оператора конфигуратора", url="https://i-prom.test/ro.pdf"),
            DocumentLink(group="docs", title="Руководство по эксплуатации", url="https://i-prom.test/re.pdf"),
        ],
    )
    links = {field: value for _group, field, value in _document_values(details)}
    assert links["Ссылка на руководство"] == "https://i-prom.test/re.pdf"


def test_wrong_manual_link_is_removed_with_its_values(db_session):
    from app.services.product_manual_ingest import repair_wrong_manual_links

    manufacturer = Manufacturer(legal_name=f"ООО «Тест {uuid.uuid4().hex[:6]}»", brand_name="Тест")
    db_session.add(manufacturer)
    db_session.flush()
    product = Product(manufacturer_id=manufacturer.id, model_name="i-PROM.1 тест", model_code="i-PROM.1")
    db_session.add(product)
    db_session.flush()
    product.manual_read_url = "https://i-prom.test/Руководство_оператора.pdf"
    db_session.add_all(
        [
            ProductCharacteristic(
                product_id=product.id, group_name="Документация", field_name="Ссылка на руководство",
                value="https://i-prom.test/Руководство_оператора.pdf", source="manufacturer_site",
            ),
            ProductCharacteristic(
                product_id=product.id, group_name="Электрические", field_name="Номинальный ток",
                value="10", source="user_manual",
            ),
        ]
    )
    db_session.flush()

    assert repair_wrong_manual_links(db_session) >= 1
    left = db_session.scalars(
        select(ProductCharacteristic.field_name).where(ProductCharacteristic.product_id == product.id)
    ).all()
    assert left == []
    assert product.manual_read_url is None
    assert repair_wrong_manual_links(db_session) == 0


# --- Включение по обозначению (замечания №7, №8) ----------------------------------------------


def test_connection_from_designation():
    assert meter_kind.connection_from_designation("МИРТЕК-32-РУ-SP31-A1R1-230-5-100A") == meter_kind.CONNECTION_DIRECT
    assert meter_kind.connection_from_designation("НАРТИС-И300-W133-57-5-10A") == meter_kind.CONNECTION_INDIRECT
    assert meter_kind.connection_from_designation("МИРТЕК-32-РУ-D37") is None


def test_split_without_connection_is_direct():
    facets = meter_kind.product_facets(
        model_name="МИРТЕК-32-РУ-SP31",
        model_code="МИРТЕК-32-РУ-SP31",
        device_type=None,
        characteristics={"Количество фаз": "3", "Тип монтажа": "на опору ЛЭП (сплит)"},
    )
    assert meter_kind.CONNECTION_DIRECT in facets.connections


# --- ПП 719: автозапись реестра (замечание №1) ------------------------------------------------


def test_auto_record_saved_by_form_stays_automatic():
    record = ProductRegistryRecord(
        registry="pp719", auto_found_at=None, verified_by_user=False,
        note=f"{AUTO_NOTE_PREFIX} 12.11.2026: запись ГИСП «МИРТЕК-12-РУ-D17-2»",
    )
    assert is_auto_record(record)
    record.verified_by_user = True
    assert not is_auto_record(record)
    own = ProductRegistryRecord(registry="pp719", auto_found_at=None, verified_by_user=False, note="сверено с ГИСП")
    assert not is_auto_record(own)


# --- Отбор тендеров (замечание №12) ----------------------------------------------------------


def test_heat_points_and_people_counters_are_not_ours(db_session):
    from app.models import RelevanceProfile
    from app.seed.search_profile_data import WORK_EXCLUSIONS
    from app.services import relevance_service

    profile = RelevanceProfile(
        name="ОКПД тест", keywords=["счетчик*", "прибор* учет*"], exclusion_keywords=WORK_EXCLUSIONS,
        okpd2_codes=[], match_mode="any", okpd2_mode="either", is_default=True,
    )

    def passes(title: str) -> bool:
        tokens = relevance_service.tokenize(title)
        return relevance_service.match_profile(tokens, profile, None, exclusion_tokens=tokens).matched

    assert not passes("Оказание услуг по обслуживанию приборов учета тепловых узлов и чистке каналов")
    assert not passes("Оказание услуг по обслуживанию приборов учета ИТП для нужд АУ «МФЦ»")
    assert not passes("Счетчик подсчета посетителей iFLow F-IC-5921MS(PJ) или аналог")
    assert passes("Поставка счётчиков электроэнергии для МУП «Тепловые сети»")  # «ё» = «е»
    assert passes("Поставка счётчиков электрической энергии")

    assert rule_answer(Tender(title="Счетчик подсчета посетителей iFLow F-IC-5921MS(PJ)")).is_relevant is False
    assert rule_answer(Tender(title="Обслуживание приборов учета ИТП")).is_relevant is False


# --- Копия Тендерплана в «Всех» (замечание №12) -----------------------------------------------


def test_exact_copy_on_same_platform_is_one_card():
    import app.services.tender_service as tender_service_module
    from app.db.session import SessionLocal
    from app.models import Source

    marker = uuid.uuid4().hex[:10]
    title = f"Оказание услуг по обслуживанию счётчиков {marker}"
    db = SessionLocal()
    try:
        source = Source(
            key=f"stub_tp_{marker}", name="Тестовый Тендерплан", url="https://example.test", type="etp",
            adapter_key="stub", adapter_status="implemented",
        )
        db.add(source)
        db.flush()
        deadline = datetime(2026, 12, 17, 11, 42, tzinfo=timezone.utc)

        def tender(n: int, price: str | None, end=deadline, lot_no=None):
            row = Tender(
                source_id=source.id, external_id=f"tp-{marker}-{n}", registry_number=None, title=title,
                customer_name='МАОУ "ЦЕНТР ОБРАЗОВАНИЯ"', publish_date=date(2026, 12, 15),
                price=Decimal(price) if price else None, application_end=end, lot_no=lot_no,
                source_url="https://example.test/p", created_at=datetime(2026, 12, 15, 10, n, tzinfo=timezone.utc),
            )
            db.add(row)
            db.flush()
            return row

        first = tender(1, "182600")
        tender(2, "182600")  # та же закупка под другим `_id`
        other_lot = tender(3, "90000")  # другая сумма — другой лот
        no_price = tender(4, None)
        no_price_twin = tender(5, None)
        db.commit()

        shown = set(
            db.scalars(
                select(Tender.id).where(
                    Tender.title == title,
                    *tender_service_module._build_conditions(tender_service_module.TenderFilters(feed="all")),
                )
            )
        )
        assert shown == {first.id, other_lot.id, no_price.id, no_price_twin.id}
    finally:
        db.rollback()
        db.query(Tender).filter(Tender.title == title).delete()
        db.query(Source).filter(Source.key == f"stub_tp_{marker}").delete()
        db.commit()
        db.close()
