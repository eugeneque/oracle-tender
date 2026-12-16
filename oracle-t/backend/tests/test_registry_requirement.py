"""Требование «запись в реестре допуска есть» — к производителю, а не к одной модели
(16.12.2026, закупка 32616712092: трёхфазные ПУ прямого включения).

На сервере: у МИРТЕК-32-РУ-W32 запись ГИСП № 10362901 истекла 18.12.2025 (61 балл), у
МИРТЕК-32-РУ-D37 № 10935913 и -SP37 № 10857885 действуют до 2031 года (114 баллов). Модель ИИ
получила записи всех моделей по алфавиту и поставила МИРТЕК «не соответствует» по W32 — по
критичному требованию, итог «не проходит». А эталону ТЗ (КПЗ) то же требование «соответствовало
по эталону» без единой записи в справочнике."""

from __future__ import annotations

import uuid
from datetime import date

from app.models.analysis import ComplianceStatus, Requirement
from app.models.manufacturer import Manufacturer, Product, ProductCharacteristic
from app.models.registry_record import ProductRegistryRecord
from app.models.source import Source
from app.models.tender import Tender
from app.services import registry_records_service as service
from app.services.compliance_service import (
    RequirementVerdict,
    apply_reference_rules,
    apply_registry_records,
)
from app.services.tz_reference import TzReference

REGISTRY_TEXT = "Наличие в реестре: обязательное наличие номера реестровой записи из реестра российской промышленной продукции"
GOST_TEXT = (
    "Соответствие стандартам: товар изготовлен по ГОСТ 31818.11-2012 и включён в реестр промышленной "
    "продукции ПП 719"
)


def _manufacturer(db, *, is_mirtek: bool = False) -> Manufacturer:
    brand = f"МИРТЕК{uuid.uuid4().hex[:6].upper()}" if is_mirtek else f"КПЗ{uuid.uuid4().hex[:6].upper()}"
    manufacturer = Manufacturer(legal_name=f"ООО «{brand}»", brand_name=brand, is_mirtek=is_mirtek)
    db.add(manufacturer)
    db.flush()
    return manufacturer


def _model(db, manufacturer, name: str, phases: str, *, status: str = "active") -> Product:
    product = Product(manufacturer_id=manufacturer.id, model_name=name, model_code=name, status=status)
    db.add(product)
    db.flush()
    db.add_all(
        [
            ProductCharacteristic(
                product_id=product.id, group_name="Электрические характеристики", field_name="Количество фаз",
                value=phases, source="manufacturer_site",
            ),
            ProductCharacteristic(
                product_id=product.id, group_name="Электрические характеристики", field_name="Номинальный ток",
                value="5(100) А" if phases == "3" else "5(80) А", source="manufacturer_site",
            ),
        ]
    )
    db.flush()
    return product


def _record(db, product, number: str, valid_to: date, score: float) -> None:
    db.add(
        ProductRegistryRecord(
            product_id=product.id, registry="industrial_products", presence="present",
            record_number=number, valid_to=valid_to, score=score,
        )
    )
    db.flush()


def _tender(db, texts: list[str]) -> tuple[Tender, list[Requirement]]:
    suffix = uuid.uuid4().hex[:8]
    source = Source(key=f"reg_req_{suffix}", name="Источник", url=f"https://example.test/{suffix}", type="eis")
    db.add(source)
    db.flush()
    tender = Tender(
        source_id=source.id, external_id=f"32616712092-{suffix}",
        title="Поставка трехфазных многотарифных счетчиков учета электроэнергии прямого включения",
        meter_kinds=["3ph_direct_din"],
    )
    db.add(tender)
    db.flush()
    requirements = []
    for text in texts:
        subject, _, value = text.partition(":")
        requirements.append(
            Requirement(tender_id=tender.id, text=value.strip() or text, normalized_text=text, criticality="critical")
        )
    db.add_all(requirements)
    db.commit()
    return tender, requirements


def _mirtek_as_on_server(db) -> Manufacturer:
    mirtek = _manufacturer(db, is_mirtek=True)
    w32 = _model(db, mirtek, "МИРТЕК-32-РУ-W32", "3")
    d37 = _model(db, mirtek, "МИРТЕК-32-РУ-D37", "3")
    d17 = _model(db, mirtek, "МИРТЕК-12-РУ-D17", "1")
    d33 = _model(db, mirtek, "МИРТЕК-32-РУ-D33", "3", status="discontinued")
    _record(db, w32, "10362901", date(2025, 12, 18), 61)
    _record(db, d37, "10935913", date(2031, 10, 15), 114)
    _record(db, d17, "10935911", date(2031, 10, 15), 114)
    _record(db, d33, "99999999", date(2031, 1, 1), 114)
    db.commit()
    return mirtek


def _not_meets(number: int, explanation: str, source: str = "registry") -> RequirementVerdict:
    return RequirementVerdict(
        number=number, status=ComplianceStatus.NOT_MEETS.value, source=source,
        explanation=explanation, confidence=0.95,
    )


def test_registry_facts_lead_with_summary_for_tender_kind(db_session):
    """Первая строка — итог по моделям типа закупки; действующие записи — первыми; снятая с
    производства модель в счёт не идёт."""

    mirtek = _mirtek_as_on_server(db_session)
    _, requirements = _tender(db_session, [REGISTRY_TEXT])

    facts = service.registry_facts(db_session, mirtek, requirements, {"3ph_direct"})
    assert facts[0].startswith("[registry] Итог — Реестр промпродукции")
    assert "действующая запись есть у 1" in facts[0] and "МИРТЕК-32-РУ-D37" in facts[0]
    assert "МИРТЕК-12-РУ-D17" not in facts[0]  # однофазная — не тот тип
    models = [line for line in facts[1:]]
    assert "МИРТЕК-32-РУ-D37" in models[0]
    assert "МИРТЕК-32-РУ-W32" in models[1] and "(истекла)" in models[1]
    assert not any("МИРТЕК-32-РУ-D33" in line for line in facts)


def test_expired_record_of_one_model_does_not_fail_manufacturer(db_session):
    mirtek = _mirtek_as_on_server(db_session)
    tender, requirements = _tender(db_session, [REGISTRY_TEXT, GOST_TEXT])
    verdicts = {
        1: _not_meets(1, "Запись в реестре промышленной продукции для модели МИРТЕК-32-РУ-W32 истекла."),
        2: _not_meets(2, "ГОСТ 31818.11-2012 в каталоге не подтверждён", source="catalog"),
    }

    apply_registry_records(db_session, tender, mirtek, requirements, verdicts)

    assert verdicts[1].status == ComplianceStatus.MEETS.value
    assert "МИРТЕК-32-РУ-D37" in verdicts[1].explanation and "10935913" in verdicts[1].explanation
    # Требование о ГОСТ с упоминанием реестра — не о записи: его вердикт не трогаем.
    assert verdicts[2].status == ComplianceStatus.NOT_MEETS.value


def test_no_usable_record_of_tender_kind_keeps_not_meets(db_session):
    """Действующая запись только у однофазной модели или с баллом ниже проходного — трёхфазной
    закупке не ответ; специалиста и правила кода проверка не переписывает."""

    mirtek = _manufacturer(db_session, is_mirtek=True)
    w32 = _model(db_session, mirtek, "МИРТЕК-32-РУ-W32", "3")
    w9 = _model(db_session, mirtek, "МИРТЕК-32-РУ-W9", "3")
    d17 = _model(db_session, mirtek, "МИРТЕК-12-РУ-D17", "1")
    _record(db_session, w32, "10362901", date(2025, 12, 18), 61)
    _record(db_session, w9, "10362902", date(2031, 1, 1), 68)  # действует, но 68 баллов
    _record(db_session, d17, "10935911", date(2031, 10, 15), 114)
    db_session.commit()
    tender, requirements = _tender(db_session, [REGISTRY_TEXT, REGISTRY_TEXT])
    verdicts = {1: _not_meets(1, "истекла"), 2: _not_meets(2, "исправлено специалистом", source="human")}

    apply_registry_records(db_session, tender, mirtek, requirements, verdicts)

    assert verdicts[1].status == ComplianceStatus.NOT_MEETS.value
    assert verdicts[2].status == ComplianceStatus.NOT_MEETS.value


def test_points_named_in_requirement_are_respected(db_session):
    mirtek = _mirtek_as_on_server(db_session)
    tender, requirements = _tender(
        db_session, ["Наличие в реестре: запись в реестре промышленной продукции не менее 120 баллов"]
    )
    verdicts = {1: _not_meets(1, "у D37 114 баллов")}

    apply_registry_records(db_session, tender, mirtek, requirements, verdicts)

    assert verdicts[1].status == ComplianceStatus.NOT_MEETS.value


def test_reference_manufacturer_is_not_filled_for_registry_record(db_session):
    """Эталон ТЗ не подтверждает запись в реестре допуска: «нет данных» остаётся, остальное
    без ответа каталога — «соответствует по эталону», как раньше."""

    kpz = _manufacturer(db_session)
    db_session.commit()
    _, requirements = _tender(db_session, [REGISTRY_TEXT, "Класс точности: 1/2"])
    verdicts = {
        index: RequirementVerdict(
            number=index, status=ComplianceStatus.NO_DATA.value, source="catalog", explanation="", confidence=0.5
        )
        for index in (1, 2)
    }
    reference = TzReference(manufacturer=kpz, designations=["M2M-3-1/2-100D-2G-A"], equivalent_allowed=True)

    apply_reference_rules(kpz, requirements, verdicts, reference, [kpz])

    assert verdicts[1].status == ComplianceStatus.NO_DATA.value
    assert verdicts[2].status == ComplianceStatus.MEETS.value
