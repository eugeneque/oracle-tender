"""Замечания Акулова 17.12.2026 (раздел 227): записи ПП 719 по корпусу и организации, тип СИ по
виду букв, класс точности по коду обозначения, титул «руководства», записи «серия + корпус» и
отбор конкурентов по ПП 719. Обозначения и номера — боевые, из его сообщений."""

from __future__ import annotations

import uuid
from datetime import date

from app.adapters.admission_registries import RegistryRow
from app.models.manufacturer import Manufacturer, Product, SiType, SiTypeSource
from app.models.registry_record import ProductRegistryRecord
from app.services import manual_documents, product_family, registry_polling, registry_records_service
from app.services.characteristic_values import accuracy_code_table, normalise_accuracy_class
from app.services.fgis_description_ingest import decode_accuracy_codes
from app.services.si_type_linking import pick_si_type_for_product


class _KeysDB:
    def __init__(self, data):
        self.data = data

    def scalars(self, stmt):
        return self.data[stmt.column_descriptions[0]["entity"]]


def _rows(*items: tuple[str, str, str]):
    prepared = []
    for number, name, organization in items:
        row = RegistryRow(
            record_number=number, product_name=name, organization=organization, valid_to=date(2030, 1, 1), score=113
        )
        row.raw = f"{name} {organization}"
        prepared.append((row, registry_polling._fold(row.raw), registry_polling._fold(organization)))
    return prepared


def _keys(manufacturer: Manufacturer, notation: str, *names: str):
    si_type = SiType(id=uuid.uuid4(), notation=notation)
    products = [
        Product(id=uuid.uuid4(), manufacturer_id=manufacturer.id, si_type_id=si_type.id, model_name=name, model_code=name)
        for name in names
    ]
    keys = registry_polling._product_keys(_KeysDB({Manufacturer: [manufacturer], SiType: [si_type], Product: products}))
    return {item.product.model_name: item for item in keys}


ENERGOMERA = Manufacturer(id=uuid.uuid4(), legal_name="АО «Энергомера»", brand_name="Энергомера")
MIRTEK = Manufacturer(id=uuid.uuid4(), legal_name="ООО «МИРТЕК»", brand_name="МИРТЕК", is_mirtek=True)


def test_energomera_record_of_another_corpus_is_not_taken():
    """CE207 R10.749.2.OA.QUVLF получал запись CE207 R7 (№10446049), CE208 C4 — CE208 S7."""

    keys = _keys(ENERGOMERA, "CE207", "CE207 R10.749.2.OA.QUVLF", "CE207 R7.849.2.OG.QUVLFX")
    only_r7 = _rows(("10446049", "Счетчик электрической энергии однофазный многофункциональный CE207 R7", "АО «Энергомера»"))
    assert registry_polling._best_row(keys["CE207 R10.749.2.OA.QUVLF"], only_r7) is None
    assert registry_polling._best_row(keys["CE207 R7.849.2.OG.QUVLFX"], only_r7) is only_r7[0][0]

    keys = _keys(ENERGOMERA, "CE208", "CE208 C4.846.2.OPR1.QYUVFLZ")
    both = _rows(
        ("10348369", "Счетчик электрической энергии трехфазный CE208 S7", "АО «Энергомера»"),
        ("10348370", "Счетчик электрической энергии трехфазный CE208 C4", "АО «Энергомера»"),
    )
    assert registry_polling._best_row(keys["CE208 C4.846.2.OPR1.QYUVFLZ"], both).record_number == "10348370"


def test_own_organization_record_beats_contract_manufacturer():
    """МИРТЕК-32-РУ-D37 получал запись ООО «РИМ-РУС» (№10935913), хотя есть своя — ООО «МИРТЕК»."""

    keys = _keys(MIRTEK, "МИРТЕК-32-РУ", "МИРТЕК-32-РУ-D37")
    rows = _rows(
        ("10935913", "Счетчики электрической энергии трехфазные МИРТЕК-32-РУ-D37-2", 'ООО "РИМ-РУС"'),
        ("10634655", "Счетчики электрической энергии трехфазные МИРТЕК-32-РУ-D37-2", 'ООО "МИРТЕК"'),
    )
    assert registry_polling._best_row(keys["МИРТЕК-32-РУ-D37"], rows).record_number == "10634655"


def test_latin_designation_prefers_type_that_looks_the_same():
    """M2M-1S привязывался к типу «M2M-1С» (кириллическая «С»: транслитерацией — тоже «s») и через
    него получал чужую запись ГИСП №10620478."""

    def si_type(code: str, notation: str) -> SiType:
        return SiType(
            manufacturer_id=uuid.uuid4(), si_code=code, notation=notation,
            type_name="Счетчики электрической энергии", source=SiTypeSource.AUTO_SEARCH.value,
        )

    old, new = si_type("79474-20", "М2М-1 и М2М-1S"), si_type("95882-25", "M2M-1С")
    product = Product(manufacturer_id=uuid.uuid4(), model_name="M2M-1S", model_code="M2M-1S")
    assert pick_si_type_for_product(product, [old, new]).si_type is old
    cyrillic = Product(manufacturer_id=uuid.uuid4(), model_name="M2M-1С", model_code="M2M-1С")
    assert pick_si_type_for_product(cyrillic, [old, new]).si_type is new


CE207_DESCRIPTION = """Структура условного обозначения счетчиков
Номинальное напряжение:
4 – 230 В.
Класс точности:
1 – 1 по активной энергии;
7– 1/1 по активной/реактивной энергии;
8 – 1/2 по активной/реактивной энергии.
Модификация компонентов:
n – символ, обозначающий наличие дополнительных функций"""


def test_accuracy_class_code_is_decoded_by_type_description():
    """CE207 R7.849.2… показывал класс «8», CE207 R10.749… — «7»: это коды обозначения."""

    assert accuracy_code_table(CE207_DESCRIPTION) == {"1": "1", "7": "1/1", "8": "1/2"}

    class Item:
        def __init__(self, field_name, value):
            self.field_name, self.value = field_name, value

    # Тот же код и у напряжения: «4» — «230 В».
    items = decode_accuracy_codes([Item("Класс точности", "8"), Item("Номинальное напряжение", "4")], CE207_DESCRIPTION)
    assert [i.value for i in items] == ["1/2", "230 В"]
    # Код без расшифровки в карточку классом не попадает.
    assert normalise_accuracy_class("8") is None
    assert normalise_accuracy_class("1") == "1"


def test_module_manual_is_not_meter_manual():
    """«Руководство по эксплуатации» CE207 R10 оказалось руководством на модуль GS01/GB01/GRP01."""

    module = "Коммуникационный интерфейс GS01, GB01, GRP01\nРуководство пользователя\nСАНТ.464514.004 РП"
    assert "модуле связи" in manual_documents.title_page_problem(module)
    meter = "Счетчик электрической энергии однофазный многофункциональный CE207\nРуководство по эксплуатации\nс модулем связи"
    assert manual_documents.title_page_problem(meter) is None


def test_family_is_series_and_corpus():
    products = [
        Product(id=uuid.uuid4(), model_name=name, model_code=name)
        for name in (
            "CE207 R7.849.2.OAG.QUVLF GS04 SPDs",
            "СЕ207 R7.849.2.OAG.QUVLF NB02 SPDs",
            "CE207 R10.749.2.OA.QUVLF",
            "МИРТЕК-12-РУ-D17",
        )
    ]
    keys = product_family.family_keys(products)
    assert keys[products[0].id] == keys[products[1].id] == "CE207 R7"
    # Одиночке запись не нужна.
    assert products[2].id not in keys and products[3].id not in keys


def test_pp719_threshold_and_record_state():
    today = date(2026, 12, 17)
    record = ProductRegistryRecord(
        registry=registry_records_service.AdmissionRegistry.INDUSTRIAL_PRODUCTS.value,
        presence="present", record_number="10348370", valid_to=date(2030, 1, 1), score=113,
    )
    assert registry_records_service.pp719_min_score(today) == 113
    assert registry_records_service.pp719_ok(record, today)
    record.score = 105
    assert not registry_records_service.pp719_ok(record, today)
    record.score, record.valid_to = 114, date(2025, 1, 1)
    assert not registry_records_service.pp719_ok(record, today)
