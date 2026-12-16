"""Незакрытые замечания тендерного специалиста по каталогу и разбору (сверка 10.12.2026, раздел 183).

* 20.11 «с РПП пока беда» — правила сопоставления доходят до записей о допуске сразу после
  обновления: по строкам прошлого опроса, без сети; запись на контрактного производителя
  объяснена в заметке.
* 20.11 габариты НАРТИС-Р1-С — вариант «шкафного / сплит-исполнения» выбирается по способу
  установки модели; «63 мм», записанное до правила 19.11, за ответ не выдаётся.
* 12.10 п.4 «СПОДЭС: —» у CE210 … SPDS — суффикс «SPDs» Энергомеры и есть СПОДЭС.
* 29.09 эталон «минимум информации» — «ПУ должны соответствовать СТО 34.01-5.1-009» узнаётся как
  требование ЗАК (параметр 38).
* 12.11 и 16.11 «чтобы каждый счётчик не исправлять» — правка предлагается соседям по серии.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest

from app.adapters.admission_registries import RegistryRow, RegistryUnavailable
from app.db.session import SessionLocal
from app.models.manufacturer import (
    Manufacturer,
    Product,
    ProductCharacteristic,
    ProductDataSource,
    SiType,
)
from app.models.registry_record import AdmissionRegistryPoll, ProductRegistryRecord
from app.seed.meter_parameters import detect_parameter
from app.services import (
    compliance_service,
    designation_facts,
    meter_parameter_card,
    product_catalog_service,
    product_form_factor,
    registry_polling,
)

GISP = "industrial_products"
DIMENSIONS = ("Технические характеристики", "Габаритные размеры")
NARTIS_R1 = (
    "шкафного исполнения: длина — 130 мм, ширина — 90 мм, глубина — 72 мм; "
    "сплит-исполнения: длина — 205 мм, ширина — 180 мм, глубина — 97 мм"
)


@pytest.fixture(autouse=True)
def _no_astra(monkeypatch):
    # Карточка модели спрашивает каталог «Ready for Astra» по сети — в тестах его нет.
    import app.adapters.astra_compatible as astra

    monkeypatch.setattr(astra, "load_catalog", lambda *args, **kwargs: None)


def _group_of(field_name: str) -> str:
    return meter_parameter_card._GROUP_OF_FIELD[field_name]


def _maker(db, brand: str) -> Manufacturer:
    tag = uuid.uuid4().hex[:6]
    manufacturer = Manufacturer(legal_name=f"ООО «{brand}{tag}»", brand_name=f"{brand}{tag}", is_mirtek=False)
    db.add(manufacturer)
    db.flush()
    return manufacturer


def _product(db, manufacturer, name: str, code: str | None = None, **extra) -> Product:
    product = Product(
        manufacturer_id=manufacturer.id,
        model_name=name,
        model_code=code,
        data_source=ProductDataSource.MANUFACTURER_SITE.value,
        **extra,
    )
    db.add(product)
    db.flush()
    return product


def _value(db, product, field_name: str, value: str, source: str = "user_manual", **extra) -> None:
    db.add(
        ProductCharacteristic(
            product_id=product.id,
            group_name=_group_of(field_name),
            field_name=field_name,
            value=value,
            source=source,
            **extra,
        )
    )
    db.flush()


def _dimensions_row(db, product) -> meter_parameter_card.ParameterField:
    rows = meter_parameter_card.product_parameters(db, product)
    return next(row for row in rows if row.no == 3).fields[0]


# --------------------------------------------------------------------------- габариты


def test_mounting_labels_pick_own_variant():
    assert product_form_factor.resolve_by_mounting(NARTIS_R1, "panel") == "длина — 130 мм, ширина — 90 мм, глубина — 72 мм"
    assert product_form_factor.resolve_by_mounting(NARTIS_R1, "split") == "длина — 205 мм, ширина — 180 мм, глубина — 97 мм"
    # Своего способа в перечне нет, способ неизвестен, варианты без подписи — выбирать не по чему.
    assert product_form_factor.resolve_by_mounting(NARTIS_R1, "din") is None
    assert product_form_factor.resolve_by_mounting(NARTIS_R1, None) is None
    assert product_form_factor.resolve_by_mounting("130×90×72 мм; 205×180×97 мм", "panel") is None


def test_nartis_r1_card_shows_cabinet_dimensions(db_session):
    """Замечание 20.11.2026: у НАРТИС-Р1-С «Размеры» показывали и шкафное, и сплит-исполнение.
    На сайте производителя у Р1 «Тип монтажа: в щитке, ВРУ, ТП…» — модель шкафная."""

    maker = _maker(db_session, "НАРТИС")
    product = _product(db_session, maker, "Счётчик электрической энергии однофазный интеллектуальный НАРТИС‑Р1-С", "НАРТИС‑Р1-С")
    _value(db_session, product, "Габаритные размеры", NARTIS_R1)
    _value(
        db_session, product, "Тип монтажа",
        "в щитке, в вводно-распределительном устройстве (ВРУ), трансформаторной подстанции (ТП)",
    )
    field = _dimensions_row(db_session, product)
    # С 16.12.2026 подписанные измерения показываются обычным значением «Ш×Д×В мм» (раздел 204).
    assert field.shown_value == "90×130×72 мм"
    assert not field.vague


def test_stale_single_number_dimensions_are_not_an_answer(db_session):
    """«63 мм» у НАРТИС-И100-W115 (20.11.2026): значение из одного числа записано до правила
    19.11 и не годится в габариты. Ручное значение — решение человека, оно остаётся."""

    maker = _maker(db_session, "НАРТИС")
    product = _product(db_session, maker, "Счётчик НАРТИС-И100-W115", "НАРТИС-И100-W115")
    _value(db_session, product, "Габаритные размеры", "63 мм")
    field = _dimensions_row(db_session, product)
    assert field.vague and field.shown_value is None
    models = compliance_service.catalog_models(db_session, maker)
    assert all("Габаритные размеры" not in model.values for model in models)

    manual = _product(db_session, maker, "Счётчик НАРТИС-И100-W113", "НАРТИС-И100-W113")
    _value(db_session, manual, "Габаритные размеры", "63 мм", source="manual_entry", verified_by_user=True)
    assert not _dimensions_row(db_session, manual).vague


def test_family_dimensions_still_resolve_by_housing(db_session):
    """Прежнее правило не сломано: перечень корпусов серии → свой корпус по коду в обозначении."""

    maker = _maker(db_session, "НАРТИС")
    product = _product(db_session, maker, "Счётчик НАРТИС-И100-W115", "НАРТИС-И100-W115")
    _value(
        db_session, product, "Габаритные размеры",
        "150×105×62 мм для счётчика в корпусе типа W112; 110×89×63 мм для счётчика в корпусе типа W115",
        source="fgis_description_type",
    )
    assert _dimensions_row(db_session, product).shown_value == "110×89×63 мм"


# --------------------------------------------------------------------------- СПОДЭС у Энергомеры


def test_energomera_spds_suffix_means_spodes():
    assert designation_facts.designation_values("Энергомера", "Многофункциональный однофазный счетчик CE210 C10.746.B SPDS", None) == [
        ("Протоколы обмена", "СПОДЭС", designation_facts.SPODES_VALUE)
    ]
    assert designation_facts.designation_values("Энергомера", "CE307 R34.746.OG.QYUVLFZ NB02 spDS", None)
    # Чужой производитель и обозначение без суффикса — ничего не выводится.
    assert designation_facts.designation_values("Нартис", "НАРТИС-SPDS", None) == []
    assert designation_facts.designation_values("Энергомера", "CE208 R7.849.2.OR1.QYUVLFZ LR01", None) == []
    assert designation_facts.designation_values("Энергомера", "CE208 SPDSX", None) == []


# --------------------------------------------------------------------------- СТО Россетей


def test_rosseti_meter_standard_is_the_zak_parameter():
    assert detect_parameter("Технические характеристики ПУ должны соответствовать СТО 34.01-5.1-009-2024") == 38
    # Другие стандарты Россетей — не про приборы учёта (ПКУ, УСД), их ЗАК прибора не закрывает.
    assert detect_parameter("Технические характеристики ПКУ 6-20 кВ должны соответствовать СТО 34.01-5.1-008-2018") is None
    assert detect_parameter("характеристики УСД должны соответствовать СТО 34.01-5.1-014-2025") is None
    # Прежние распознавания на месте.
    assert detect_parameter("Счётчик внесён в реестр ПП 719") == 35
    assert detect_parameter("ЗАКАЗЧИК вправе") is None


# --------------------------------------------------------------------------- реестры после обновления


def test_rules_reach_registry_records_right_after_update(monkeypatch):
    """Замечание 20.11.2026: исправление 17.11 не дошло до карточек — записи пересчитывались
    только следующим опросом. Теперь после запуска строки прошлого опроса раскладываются по
    новым правилам сразу; повторный запуск ничего не делает."""

    def no_network(registry, *, okpd2_codes):
        raise RegistryUnavailable("сеть в тестах не используется")

    monkeypatch.setattr(registry_polling, "_download", no_network)
    tag = uuid.uuid4().hex[:4].upper()
    with SessionLocal() as db:
        maker = Manufacturer(legal_name=f"ООО «Сверка{tag}»", brand_name=f"Сверка{tag}", is_mirtek=False)
        db.add(maker)
        db.flush()
        ours = _product(db, maker, f"Счётчик СВК{tag}-1", f"СВК{tag}-1")
        db.commit()
        ours_id = ours.id
        row = RegistryRow(
            record_number=f"77{tag}",
            product_name=f"Счётчик электрической энергии СВК{tag}-1 марки Сверка{tag}",
            organization="ООО «Контрактный завод»",
            valid_to=date(2031, 1, 1),
            score=114,
        )
        row.raw = f"{row.product_name} {row.organization}"
        snapshot = AdmissionRegistryPoll(
            registry=GISP,
            method="download",
            status="ok",
            file_name="ГИСП, ОКПД2 26.51.63",
            rows_total=1,
            rows_relevant=1,
            rows=[registry_polling._row_to_json(row)],
            rules_version=registry_polling.MATCH_RULES_VERSION - 1,
        )
        db.add(snapshot)
        db.commit()

    registry_polling.rematch_after_update()

    with SessionLocal() as db:
        last = (
            db.query(AdmissionRegistryPoll)
            .filter_by(registry=GISP, status="ok")
            .order_by(AdmissionRegistryPoll.started_at.desc())
            .first()
        )
        assert last.method == "rematch"
        assert last.rules_version == registry_polling.MATCH_RULES_VERSION
        assert "Пересопоставление после обновления" in last.message
        record = db.query(ProductRegistryRecord).filter_by(product_id=ours_id, registry=GISP).one()
        assert record.record_number == f"77{tag}"
        assert "контрактное производство" in record.note
        polls_before = db.query(AdmissionRegistryPoll).count()

    registry_polling.rematch_after_update()
    with SessionLocal() as db:
        assert db.query(AdmissionRegistryPoll).count() == polls_before


def test_snapshot_rows_survive_json_round_trip():
    row = RegistryRow(
        record_number="1", product_name="Счётчик", organization="ООО", okpd2="26.51.63.130",
        issued_at=date(2025, 1, 2), valid_to=None, raw="Счётчик ООО", url="https://x", details="баллов 114", score=114.0,
    )
    assert registry_polling._row_from_json(registry_polling._row_to_json(row)) == row


# --------------------------------------------------------------------------- правка соседям по серии


def test_correction_is_offered_to_same_type_and_housing_only(client, db_session, admin_user):
    maker = _maker(db_session, "МИРТЕК")
    si_type = SiType(manufacturer_id=maker.id, si_code=f"9{uuid.uuid4().hex[:5]}-26", notation="МИРТЕК-12-РУ")
    db_session.add(si_type)
    db_session.flush()
    edited = _product(db_session, maker, "МИРТЕК-12-РУ-D17", "МИРТЕК-12-РУ-D17", si_type_id=si_type.id)
    twin = _product(db_session, maker, "МИРТЕК-12-РУ-D17 (Умный учёт)", "МИРТЕК-12-РУ-D17", si_type_id=si_type.id)
    other_body = _product(db_session, maker, "МИРТЕК-12-РУ-SP17", "МИРТЕК-12-РУ-SP17", si_type_id=si_type.id)
    hand_made = _product(db_session, maker, "МИРТЕК-12-РУ-D17 исп. 2", "МИРТЕК-12-РУ-D17", si_type_id=si_type.id)
    for item in (edited, twin, other_body):
        _value(db_session, item, "Степень защиты", "IP51", source="fgis_description_type")
    _value(db_session, hand_made, "Степень защиты", "IP51", source="manual_entry", verified_by_user=True)

    field = ("Степень защиты", _group_of("Степень защиты"))
    product_catalog_service.upsert_characteristic_manually(
        db_session, edited, group_name=field[1], field_name=field[0], value="IP54", actor=admin_user
    )
    found = product_catalog_service.similar_models(
        db_session, edited, group_name=field[1], field_name=field[0], old_value="IP51"
    )
    assert [item.id for item, _ in found] == [twin.id]

    applied = product_catalog_service.apply_to_similar(
        db_session, edited, group_name=field[1], field_name=field[0], old_value="IP51", value="IP54",
        product_ids=[twin.id, other_body.id], actor=admin_user,
    )
    # Модель другого корпуса в запросе есть, но сервер её не предлагал — не тронута.
    assert applied == 1
    values = {
        item.product_id: item.value
        for item in db_session.query(ProductCharacteristic).filter(ProductCharacteristic.field_name == field[0])
    }
    assert values[twin.id] == "IP54"
    assert values[other_body.id] == "IP51"
    assert values[hand_made.id] == "IP51"


def test_similar_models_endpoint_lists_then_applies(client, admin_token):
    with SessionLocal() as db:
        maker = _maker(db, "Серия")
        si_type = SiType(manufacturer_id=maker.id, si_code=f"8{uuid.uuid4().hex[:5]}-26", notation="СЕРИЯ-1")
        db.add(si_type)
        db.flush()
        first = _product(db, maker, "Счётчик СЕРИЯ-1 исп. А", "СЕРИЯ-1", si_type_id=si_type.id)
        second = _product(db, maker, "Счётчик СЕРИЯ-1 исп. Б", "СЕРИЯ-1", si_type_id=si_type.id)
        db.commit()
        first_id, second_id = first.id, second.id

    headers = {"Authorization": f"Bearer {admin_token}"}
    group = _group_of("Степень защиты")
    body = {"group_name": group, "field_name": "Степень защиты", "old_value": None, "value": "IP54"}
    resp = client.put(f"/products/{first_id}/characteristics", json={"group_name": group, "field_name": "Степень защиты", "value": "IP54"}, headers=headers)
    assert resp.status_code == 200, resp.text
    resp = client.post(f"/products/{first_id}/characteristics/similar", json=body, headers=headers)
    assert resp.status_code == 200, resp.text
    assert [item["id"] for item in resp.json()["models"]] == [str(second_id)]
    resp = client.post(
        f"/products/{first_id}/characteristics/similar",
        json={**body, "apply": True, "product_ids": [str(second_id)]},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"models": [], "applied": 1}
