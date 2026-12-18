"""ПП 719 по выписке ГИСП без модели в каталоге (созвон 17.12.2026, раздел 229).

У ОЭС, Каскада, НАРТИС-И100-SP1-2 действующие записи ГИСП с проходным баллом есть, а моделей в
каталоге нет: требование «наличие в реестре ПП 719» оставалось «нет данных». Теперь запись
производителя на прибор типа закупки даёт «соответствует» с номером и баллами."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone

from app.adapters.admission_registries import RegistryRow
from app.models.analysis import ComplianceStatus, Requirement
from app.models.manufacturer import Manufacturer
from app.models.registry_record import AdmissionRegistryPoll
from app.models.source import Source
from app.models.tender import Tender
from app.services import gisp_extract
from app.services.compliance_service import RequirementVerdict, apply_registry_records

REGISTRY_TEXT = "Наличие в реестре: обязательное наличие номера реестровой записи из реестра российской промышленной продукции"


def _maker(legal: str, brand: str) -> Manufacturer:
    return Manufacturer(id=uuid.uuid4(), legal_name=legal, brand_name=brand, is_mirtek=False)


def test_organization_is_matched_by_whole_name_or_abbreviation():
    mir = _maker("ООО «НПО \"МИР\"»", "МИР")
    mirtek = _maker("ООО «МИРТЕК»", "МИРТЕК")
    milur = _maker("ООО «МИЛУР Интеллектуальные Системы»", "Милур")
    kpz = _maker("ООО «КПЗ»", "КПЗ")
    energomera = _maker("АО «Энергомера»", "Энергомера")

    npo_mir = 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "НАУЧНО-ПРОИЗВОДСТВЕННОЕ ОБЪЕДИНЕНИЕ "МИР"'
    assert gisp_extract.org_is(mir, npo_mir)
    assert not gisp_extract.org_is(mirtek, npo_mir)
    assert not gisp_extract.org_is(mir, 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "МИРТЕК"')
    # «Системы» из названия Милура — не повод отдать ему запись ОЭС.
    assert not gisp_extract.org_is(milur, 'АКЦИОНЕРНОЕ ОБЩЕСТВО "ОБЪЕДИНЕННЫЕ ЭНЕРГЕТИЧЕСКИЕ СИСТЕМЫ"')
    assert gisp_extract.org_is(milur, 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "МИЛУР ИНТЕЛЛЕКТУАЛЬНЫЕ СИСТЕМЫ"')
    assert gisp_extract.org_is(kpz, 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "КУРГАНСКИЙ ПРИБОРОСТРОИТЕЛЬНЫЙ ЗАВОД"')
    assert gisp_extract.org_is(energomera, 'АКЦИОНЕРНОЕ ОБЩЕСТВО "ЭЛЕКТРОТЕХНИЧЕСКИЕ ЗАВОДЫ "ЭНЕРГОМЕРА"')


def test_brand_in_product_name_beats_contract_organization():
    """«МИРТЕК-32-РУ-SP37-2» на ООО «РИМ-РУС» — запись МИРТЕК, не РиМ."""

    mirtek = _maker("ООО «МИРТЕК»", "МИРТЕК")
    rim = _maker("АО «Радио и Микроэлектроника»", "РиМ")
    rimrus = _maker("ООО «РИМ-РУС»", "РИМ-РУС")
    owners = gisp_extract.Owners(
        (mirtek, rim, rimrus),
        tuple((m, p) for m in (mirtek, rim, rimrus) if (p := gisp_extract._brand_pattern(m)) is not None),
    )
    row = RegistryRow(
        record_number="10857885",
        product_name="Счетчики электрической энергии трехфазные многофункциональные МИРТЕК-32-РУ-SP37-2",
        organization='ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "РИМ-РУС"',
    )
    assert owners.of(row) == [mirtek]
    own = RegistryRow(record_number="1", product_name="Счетчик РиМ 489.48", organization='АО "РАДИО И МИКРОЭЛЕКТРОНИКА"')
    assert owners.of(own) == [rim]


def test_usable_needs_active_record_with_passing_score():
    today = date(2026, 12, 18)
    good = RegistryRow(record_number="1", product_name="x", valid_to=date(2031, 1, 1), score=114)
    assert gisp_extract.usable(good, today)
    assert not gisp_extract.usable(good, today, needed=120)
    assert not gisp_extract.usable(RegistryRow(record_number="2", product_name="x", valid_to=date(2025, 1, 1), score=117), today)
    assert not gisp_extract.usable(RegistryRow(record_number="3", product_name="x", valid_to=date(2031, 1, 1), score=105), today)
    # Старые записи без баллов — не в счёт: проходной балл по ним не проверить.
    assert not gisp_extract.usable(RegistryRow(record_number="4", product_name="x", valid_to=None, score=None), today)


def _setup(db, rows: list[RegistryRow]) -> tuple[Manufacturer, Tender, list[Requirement]]:
    suffix = uuid.uuid4().hex[:6].upper()
    maker = Manufacturer(legal_name=f"АО «Каскад{suffix}»", brand_name=f"Каскад{suffix}", is_mirtek=False)
    db.add(maker)
    db.add(
        AdmissionRegistryPoll(
            registry="industrial_products", method="download", status="ok",
            started_at=datetime.now(timezone.utc) + timedelta(days=1),
            rows_total=len(rows), rows_relevant=len(rows),
            rows=[
                {
                    **asdict(row),
                    "product_name": row.product_name.replace("{B}", f"КАСКАД{suffix}"),
                    "organization": f'АКЦИОНЕРНОЕ ОБЩЕСТВО "КАСКАД{suffix}"',
                    "issued_at": None,
                    "valid_to": row.valid_to.isoformat() if row.valid_to else None,
                }
                for row in rows
            ],
        )
    )
    source = Source(key=f"gisp_{suffix}", name="Источник", url=f"https://example.test/{suffix}", type="eis")
    db.add(source)
    db.flush()
    tender = Tender(
        source_id=source.id, external_id=f"gisp-{suffix}",
        title="Поставка трехфазных счетчиков электроэнергии прямого включения", meter_kinds=["3ph_direct_din"],
    )
    db.add(tender)
    db.flush()
    requirements = [
        Requirement(tender_id=tender.id, text=REGISTRY_TEXT.split(":", 1)[1].strip(), normalized_text=REGISTRY_TEXT,
                    criticality="critical"),
        Requirement(tender_id=tender.id, text="не менее 120 баллов",
                    normalized_text="Наличие в реестре: запись в реестре промышленной продукции не менее 120 баллов",
                    criticality="critical"),
    ]
    db.add_all(requirements)
    db.flush()
    return maker, tender, requirements


def _verdict(number: int, status: str, source: str = "registry") -> RequirementVerdict:
    return RequirementVerdict(number=number, status=status, source=source, explanation="", confidence=0.5)


def test_extract_record_of_tender_kind_meets_without_catalog_model(db_session):
    maker, tender, requirements = _setup(
        db_session,
        [
            RegistryRow(record_number="10837174", product_name="Счетчики электрической энергии трехфазные многофункциональные {B}-32-МТ-SP37-2",
                        valid_to=date(2031, 5, 25), score=114),
            RegistryRow(record_number="10000001", product_name="Счетчики электрической энергии трехфазные {B}-32-МТ-W32",
                        valid_to=date(2025, 5, 25), score=117),
        ],
    )
    verdicts = {1: _verdict(1, ComplianceStatus.NO_DATA.value), 2: _verdict(2, ComplianceStatus.NO_DATA.value)}

    apply_registry_records(db_session, tender, maker, requirements, verdicts)

    assert verdicts[1].status == ComplianceStatus.MEETS.value
    assert "10837174" in verdicts[1].explanation and "114" in verdicts[1].explanation
    assert verdicts[1].source == "registry" and "не привязана к модели" in verdicts[1].explanation
    assert "10000001" not in verdicts[1].explanation  # истекшая
    # В требовании названо 120 баллов — запись на 114 не ответ.
    assert verdicts[2].status == ComplianceStatus.NO_DATA.value


def test_extract_record_of_other_kind_or_human_verdict_is_not_used(db_session):
    maker, tender, requirements = _setup(
        db_session,
        [
            RegistryRow(record_number="10828355", product_name="Счетчики электрической энергии однофазные многофункциональные {B}-12-МТ-SP17-2",
                        valid_to=date(2031, 5, 13), score=114),
        ],
    )
    verdicts = {1: _verdict(1, ComplianceStatus.NOT_MEETS.value)}
    apply_registry_records(db_session, tender, maker, requirements[:1], verdicts)
    assert verdicts[1].status == ComplianceStatus.NOT_MEETS.value  # однофазная запись трёхфазной закупке не ответ

    tender.meter_kinds = ["1ph_direct_din"]
    verdicts = {1: _verdict(1, ComplianceStatus.NOT_MEETS.value, source="human")}
    apply_registry_records(db_session, tender, maker, requirements[:1], verdicts)
    assert verdicts[1].status == ComplianceStatus.NOT_MEETS.value  # исправление специалиста не трогается

    verdicts = {1: _verdict(1, ComplianceStatus.NOT_MEETS.value)}
    apply_registry_records(db_session, tender, maker, requirements[:1], verdicts)
    assert verdicts[1].status == ComplianceStatus.MEETS.value and "10828355" in verdicts[1].explanation


def test_other_registries_with_parameter_35_are_not_pp719():
    """Параметр 35 стоял и у Госреестра СИ, реестра ПО и реестра радиоэлектроники (копия боевой
    базы 18.12.2026) — запись ГИСП их не подтверждает."""

    from app.services.compliance_service import _admission_registry

    def requirement(text: str) -> Requirement:
        return Requirement(text=text, normalized_text=text, parameter_no=35)

    assert _admission_registry(requirement(REGISTRY_TEXT)) == "industrial_products"
    assert _admission_registry(requirement("Запись в реестре по ПП РФ № 719: да")) == "industrial_products"
    assert _admission_registry(requirement("Наличие в Государственном реестре средств измерений: да")) is None
    assert _admission_registry(requirement("Наличие в реестре российского программного обеспечения")) is None
    assert _admission_registry(
        requirement("Наличие реестровой записи, подтверждающей включение счётчика в единый реестр российской радиоэлектронной продукции")
    ) is None


def test_row_kind_comes_from_catalog_model_when_name_omits_it(db_session):
    """«Счетчик электрической энергии типа МИР С-04» — фазность не названа; у модели каталога под
    эту строку она есть (трёхфазная) — запись подходит трёхфазной закупке и не подходит однофазной."""

    from app.models.manufacturer import Product, ProductCharacteristic

    maker, tender, requirements = _setup(
        db_session,
        [RegistryRow(record_number="10817150", product_name="Счетчик электрической энергии типа {B} С-04",
                     valid_to=date(2031, 4, 15), score=115)],
    )
    product = Product(manufacturer_id=maker.id, model_name=f"Счетчик трехфазный {maker.brand_name.upper()} С-04",
                      model_code=f"{maker.brand_name.upper()} С-04", status="active")
    db_session.add(product)
    db_session.flush()
    db_session.add_all(
        [
            ProductCharacteristic(product_id=product.id, group_name="Электрические характеристики",
                                  field_name="Количество фаз", value="3", source="manufacturer_site"),
            ProductCharacteristic(product_id=product.id, group_name="Электрические характеристики",
                                  field_name="Номинальный ток", value="5(100) А", source="manufacturer_site"),
        ]
    )
    db_session.flush()

    verdicts = {1: _verdict(1, ComplianceStatus.NO_DATA.value)}
    apply_registry_records(db_session, tender, maker, requirements[:1], verdicts)
    assert verdicts[1].status == ComplianceStatus.MEETS.value and "10817150" in verdicts[1].explanation

    tender.meter_kinds = ["1ph_direct_din"]
    verdicts = {1: _verdict(1, ComplianceStatus.NO_DATA.value)}
    apply_registry_records(db_session, tender, maker, requirements[:1], verdicts)
    assert verdicts[1].status == ComplianceStatus.NO_DATA.value
