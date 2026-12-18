"""Базовые модели каталога из выписки ГИСП (созвон 17.12.2026, раздел 230).

«Берём за базу те модификации, которые указаны в выписке, и запихиваем их в каталог» (Холодов). На копии
боевой базы 18.12 без модели в каталоге — 16 годных записей производителей справочника: CE210 R10,
CE310 R30, НАРТИС-И500-…-6КВ/-10КВ, ПУЛЬСАР 3/1МК…, РиМ 384.01/2, Меркурий 150Х/350U/238ARTX…"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from app.adapters.admission_registries import RegistryRow
from app.models.manufacturer import Manufacturer, Product, ReviewStatus
from app.models.registry_record import AdmissionRegistryPoll, ProductRegistryRecord
from app.services import gisp_catalog, registry_polling

TODAY = date(2026, 12, 18)


def test_base_designation_from_gisp_names():
    cases = {
        "Счетчики электрической энергии трехфазные многофункциональные МИРТЕК-32-РУ-D37-2 (5-100)": "МИРТЕК-32-РУ-D37-2",
        "Счетчики электрической энергии трехфазные многофункциональные МИРТЕК-32-РУ-D37-2-A1R1-230-5-100A": "МИРТЕК-32-РУ-D37-2",
        'Высоковольтные приборы учета электрической энергии трехфазные многофункциональные "МИРТЕК-135-РУ"': "МИРТЕК-135-РУ",
        "Интеллектуальные приборы учета электроэнергии РиМ 384.01/2": "РиМ 384.01/2",
        "Прибор учета электрической энергии высоковольтный интеллектуальный НАРТИС-И500-К1Б1-А5SR1-10КВ НРДЛ.687254.500ТУ":
            "НАРТИС-И500-К1Б1-А5SR1-10КВ",
        "Счетчик электрической энергии статический «Милур 107» ТСКЯ.411152.006-07 (корпус 7мТН35)": "Милур 107",
        "Счетчик электрической энергии статический однофазный ФОБОС 1 230В 5(100)А IQOLSM(1)-C 4G(LTE)": "ФОБОС 1",
        "Счетчик электрической энергии типа МИР С-05  (модификаций МИР С-05.10-230-5(80)-X- KNQW-E-D, где": "МИР С-05",
        "Счетчик электрической энергии Меркурий 238ART, ТУ 26.51.63-068-74537069-2024": "Меркурий 238ART",
        'Счетчики электрической энергии трехфазные многофункциональные "МИРТЕК-32-РУ". Корпус W32.': "МИРТЕК-32-РУ",
        "Счетчик электрической энергии постоянного тока i-PROM.DC. ДНРТ.411152.030ТУ": "i-PROM.DC",
    }
    for name, expected in cases.items():
        assert gisp_catalog.base_designation(name) == expected, name


def _maker(db) -> tuple[Manufacturer, str]:
    suffix = uuid.uuid4().hex[:5].upper()
    maker = Manufacturer(legal_name=f"АО «Каскад{suffix}»", brand_name=f"Каскад{suffix}", is_mirtek=False)
    db.add(maker)
    db.flush()
    return maker, f"КАСКАД{suffix}"


def _row(number: str, name: str, brand: str, *, score: float | None = 114, valid_to: date | None = date(2031, 5, 25),
         organization: str | None = None) -> RegistryRow:
    product_name = name.replace("{B}", brand)
    org = organization or f'АКЦИОНЕРНОЕ ОБЩЕСТВО "{brand}"'
    return RegistryRow(record_number=number, product_name=product_name, organization=org,
                       raw=f"{product_name} {org}", valid_to=valid_to, score=score)


def _products(db, maker) -> list[Product]:
    return list(db.scalars(select(Product).where(Product.manufacturer_id == maker.id).order_by(Product.model_code)))


def test_sync_creates_one_base_per_designation_and_is_idempotent(db_session):
    maker, brand = _maker(db_session)
    rows = [
        _row("1", "Счетчики электрической энергии трехфазные многофункциональные {B}-32-МТ-D37-2", brand, score=113),
        _row("2", "Счетчики электрической энергии трехфазные многофункциональные {B}-32-МТ-D37-2-A1R1-230-5-100A", brand),
        _row("3", "Счетчики электрической энергии трехфазные многофункциональные {B}-32-МТ-D37-2 (5-100)", brand),
        _row("4", "Счетчики электрической энергии однофазные многофункциональные {B}-12-МТ-SP17-2", brand),
        # Истекла, мало баллов — в каталог не идут.
        _row("5", "Счетчики электрической энергии трехфазные {B}-32-МТ-W32", brand, valid_to=date(2025, 1, 1)),
        _row("6", "Счетчики электрической энергии трехфазные {B}-32-МТ-D37-1", brand, score=105),
    ]

    outcome = gisp_catalog.sync(db_session, rows, today=TODAY)

    products = _products(db_session, maker)
    assert [p.model_code for p in products] == [f"{brand}-12-МТ-SP17-2", f"{brand}-32-МТ-D37-2"]
    d37 = products[1]
    assert d37.data_source == gisp_catalog.DATA_SOURCE
    assert d37.review_status == ReviewStatus.NEEDS_REVIEW.value
    assert "№ 1, 2, 3" in d37.review_reason and "114 балл." in d37.review_reason
    assert d37.device_type == "Трёхфазный счётчик электроэнергии"
    assert d37.model_name == f"Счетчики электрической энергии трехфазные многофункциональные {brand}-32-МТ-D37-2"
    assert len(outcome.created) == 2

    again = gisp_catalog.sync(db_session, rows, today=TODAY)
    assert again.created == [] and len(_products(db_session, maker)) == 2


def test_rows_covered_by_existing_models_are_not_added(db_session):
    maker, brand = _maker(db_session)
    db_session.add_all(
        [
            # Корпус модели и уровень локализации «-2» в строке — та же модель (правило опроса).
            Product(manufacturer_id=maker.id, model_name=f"Счетчик {brand}-12-МТ-SP17", model_code=f"{brand}-12-МТ-SP17"),
            # Перечень в наименовании модели.
            Product(manufacturer_id=maker.id, model_name=f"Счетчики {brand} 489.23, {brand} 489.34",
                    model_code=f"{brand} 489.23, {brand} 489.34"),
            # Семейство с джокером.
            Product(manufacturer_id=maker.id, model_name=f"{brand} 189.4X", model_code=f"{brand} 189.4X"),
            # Убрана в архив человеком — заново не заводится.
            Product(manufacturer_id=maker.id, model_name=f"{brand} 238 ART", model_code=f"{brand} 238 ART",
                    status="archived"),
        ]
    )
    db_session.flush()
    rows = [
        _row("11", "Счетчики электрической энергии однофазные {B}-12-МТ-SP17-2", brand),
        _row("12", "Счетчики электрической энергии трехфазные {B} 489.34", brand),
        _row("13", "Счетчики электрической энергии однофазные {B} 189.46", brand),
        _row("14", "Счетчик электрической энергии {B} 238ART, ТУ 26.51.63-068-74537069-2024", brand),
        _row("15", "Счетчик электрической энергии {B} 238ARTX, ТУ 26.51.63-068-74537069-2024", brand),
    ]

    outcome = gisp_catalog.sync(db_session, rows, today=TODAY)

    assert outcome.created == [f"{maker.brand_name}: {brand} 238ARTX"]
    assert outcome.covered == 4


def test_unknown_organization_gets_no_manufacturer_or_models(db_session):
    suffix = uuid.uuid4().hex[:5].upper()
    rows = [
        _row("21", "Счетчики электрической энергии однофазные НЕИЗВ{S}-1-SP17-2".replace("{S}", suffix), "",
             organization=f'АКЦИОНЕРНОЕ ОБЩЕСТВО "НЕИЗВЕСТНЫЙ ЗАВОД {suffix}"'),
    ]
    before = db_session.scalar(select(Manufacturer.id).where(Manufacturer.legal_name.ilike(f"%{suffix}%")))

    outcome = gisp_catalog.sync(db_session, rows, today=TODAY)

    assert before is None and outcome.created == [] and outcome.unknown_maker_rows == 1
    assert db_session.scalar(select(Product.id).where(Product.model_code.ilike(f"%{suffix}%"))) is None


def test_poll_rematch_adds_base_and_links_its_record(db_session):
    """Опрос заводит базу до раскладки строк — и новая модель сразу получает свою запись ГИСП."""

    maker, brand = _maker(db_session)
    rows = [
        _row("10837174", "Счетчики электрической энергии трехфазные многофункциональные {B}-32-МТ-SP37-2", brand,
             valid_to=date.today() + timedelta(days=1000)),
    ]
    source = AdmissionRegistryPoll(
        registry="industrial_products", method="download", status="ok",
        started_at=datetime.now(timezone.utc) + timedelta(days=1), rows_total=1, rows_relevant=1,
        rows=[{**asdict(row), "issued_at": None, "valid_to": row.valid_to.isoformat()} for row in rows],
    )
    db_session.add(source)
    db_session.flush()

    poll = registry_polling.rematch_from_snapshot(db_session, source)

    assert "из выписки заведено моделей 1" in poll.message
    product = _products(db_session, maker)[0]
    record = db_session.scalar(select(ProductRegistryRecord).where(ProductRegistryRecord.product_id == product.id))
    assert record is not None and record.record_number == "10837174" and record.score == 114


def test_site_sync_adopts_gisp_base_instead_of_duplicating(db_session):
    """Производитель выложил модель на сайт — обход забирает базу из выписки, а не заводит вторую."""

    from app.services.gisp_catalog import adopt_for_site

    maker, brand = _maker(db_session)
    gisp_catalog.sync(
        db_session,
        [_row("31", "Счетчики электрической энергии однофазные многофункциональные {B}-12-МТ-SP17-2", brand)],
        today=TODAY,
    )
    base = _products(db_session, maker)[0]

    adopted = adopt_for_site(db_session, maker.id, f"{brand} 12 МТ SP17 2")

    assert adopted is base and base.review_status == ReviewStatus.OK.value and base.review_reason is None
    assert adopt_for_site(db_session, maker.id, f"{brand}-12-МТ-SP17") is None
