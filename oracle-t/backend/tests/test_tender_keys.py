"""Хранимые ключи закупки и склейка канала «Все» на больших объёмах (09.12.2026, раздел 175).

`tenders.twin_key` и `tenders.search_text` пишет триггер `tenders_derived_keys`; запросы читают
столбцы вместо выражений по всей таблице. Тесты держат их равными прежним выражениям и проверяют,
что представитель закупки в «Всех» выбирается так же, как до ускорения."""

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.region import Region
from app.models.source import Source
from app.models.tender import Tender
from app.services import tender_service
from app.services.tender_service import (
    TenderFilters,
    _build_conditions,
    _search_text_expression,
    _twin_key_expression,
)


def _source(db, name):
    source = Source(
        key=f"stub_{name}_{uuid.uuid4().hex[:8]}",
        name=f"Тестовая площадка {name} {uuid.uuid4().hex[:6]}",
        url="https://example.test",
        type="etp",
        adapter_key="stub",
        adapter_status="implemented",
    )
    db.add(source)
    db.flush()
    return source


def _cleanup(db, sources):
    db.rollback()
    for source in sources:
        db.execute(Tender.__table__.delete().where(Tender.source_id == source.id))
        db.delete(source)
    db.commit()
    db.close()


def test_stored_keys_match_expressions():
    """Триггер пишет то же, что давали выражения, — при вставке и после правки; у записи с
    номером ЕИС ключа перепубликации нет; в строке поиска — регионы и площадка."""

    db = SessionLocal()
    source = _source(db, "keys")
    try:
        region = db.scalar(select(Region).limit(1))
        row = Tender(
            source_id=source.id,
            external_id=f"K-{uuid.uuid4().hex[:8]}",
            registry_number=None,
            title="Поставка счётчиков «Меркурий» 0,4 кВ",
            customer_name='АО "Энергосбыт"',
            customer_inn="7700000000",
            region_organizer_code=region.code if region else None,
            publish_date=date(2026, 1, 15),
            source_url="https://example.test/k",
        )
        eis = Tender(
            source_id=source.id,
            external_id=f"E-{uuid.uuid4().hex[:8]}",
            registry_number="32616666160",
            title="Поставка счётчиков",
            customer_name="ПАО Россети",
            source_url="https://example.test/e",
        )
        db.add_all([row, eis])
        db.commit()

        def check(tender):
            db.refresh(tender)
            twin, search = db.execute(
                select(_twin_key_expression(), _search_text_expression()).where(Tender.id == tender.id)
            ).one()
            assert tender.twin_key == twin
            assert tender.search_text == search
            return tender

        check(row)
        assert row.twin_key == "поставкасчетчиковмеркурий04кв|аоэнергосбыт|2026-01-15"
        assert "счетчиков" in row.search_text and source.name in row.search_text
        if region is not None:
            assert region.name.replace("ё", "е") in row.search_text
        assert check(eis).twin_key is None

        row.title = "Поставка трансформаторов"
        row.publish_date = None
        db.commit()
        check(row)
        assert row.twin_key.startswith("поставкатрансформаторов|аоэнергосбыт|")
    finally:
        _cleanup(db, [source])


def test_search_finds_by_region_and_platform_name():
    """Поиск по названию площадки и региона — как до хранимой строки."""

    db = SessionLocal()
    source = _source(db, "search")
    try:
        marker = uuid.uuid4().hex[:8]
        row = Tender(
            source_id=source.id,
            external_id=f"S-{marker}",
            title=f"Закупка {marker}",
            source_url="https://example.test/s",
        )
        db.add(row)
        db.commit()

        def found(word):
            return db.scalars(
                select(Tender.id).where(
                    Tender.source_id == source.id, *_build_conditions(TenderFilters(search=word))
                )
            ).all()

        assert found(marker) == [row.id]
        assert found(source.name.split()[-1]) == [row.id]
        assert found("несуществующееслово") == []
    finally:
        _cleanup(db, [source])


def test_all_feed_marked_record_stays_representative():
    """Решение человека главнее фильтра (16.11.2026) и после ускорения: отмеченная запись,
    не отвечающая фильтру, остаётся представителем — закупка не всплывает соседней записью;
    без отметки представителем становится запись, отвечающая фильтру."""

    db = SessionLocal()
    first, second = _source(db, "a"), _source(db, "b")
    try:
        number = f"3{uuid.uuid4().int % 10**10:010d}"
        marked = Tender(
            source_id=first.id,
            external_id=f"M-{number}",
            registry_number=number,
            title="Счётчики электроэнергии",
            price=100,
            relevance_marked_at=datetime.now(timezone.utc),
            source_url="https://example.test/m",
        )
        other = Tender(
            source_id=second.id,
            external_id=f"O-{number}",
            registry_number=number,
            title="Счётчики электроэнергии",
            price=5_000_000,
            source_url="https://example.test/o",
        )
        db.add_all([marked, other])
        db.commit()

        def shown(**extra):
            return set(
                db.scalars(
                    select(Tender.id).where(
                        Tender.registry_number == number,
                        *_build_conditions(TenderFilters(feed="all", **extra)),
                    )
                )
            )

        assert shown() == {marked.id}
        # Фильтр по цене проходит только соседняя запись — но представитель отмеченная.
        assert shown(price_min=1_000_000) == set()
        assert shown(price_max=1_000) == {marked.id}

        marked.relevance_marked_at = None
        db.commit()
        assert shown(price_min=1_000_000) == {other.id}
        assert tender_service.count_tenders(
            db, filters=TenderFilters(feed="all", price_min=1_000_000, search=number)
        ) == 1
    finally:
        _cleanup(db, [first, second])


def test_long_customer_name_is_cut_not_lost():
    """Тендерплан склеивает заказчиков совместной закупки в одну строку длиннее колонки
    (09.12.2026: 4 закупки 44-ФЗ 2024 года падали StringDataRightTruncation) — запись
    сохраняется с обрезанным наименованием, а не теряется."""

    db = SessionLocal()
    source = _source(db, "long")
    try:
        long_name = "; ".join(["САНКТ-ПЕТЕРБУРГСКИЙ УНИВЕРСИТЕТ ГПС МЧС РОССИИ"] * 20)
        row = Tender(
            source_id=source.id,
            external_id=f"L-{uuid.uuid4().hex[:8]}",
            title="Поставка расходомера-счетчика",
            customer_name=long_name,
            procurement_method="Запрос цен " * 40,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        assert len(row.customer_name) == 500
        assert row.customer_name.endswith("…")
        assert row.customer_name.startswith("САНКТ-ПЕТЕРБУРГСКИЙ")
        assert len(row.procurement_method) <= 255
        row.customer_name = "Короткое"
        assert row.customer_name == "Короткое"
    finally:
        _cleanup(db, [source])


def test_save_error_text_is_short():
    """В баннер опроса — номер закупки и первая строка ошибки базы, не весь INSERT."""

    from sqlalchemy.exc import DataError

    from app.adapters.base import TenderSummary
    from app.services.tender_service import _save_error_text

    class Orig(Exception):
        pass

    exc = DataError("INSERT INTO tenders (...) VALUES (...)", {"a": 1}, Orig("value too long for type character varying(500)\n"))
    summary = TenderSummary(external_id="0372100009524000161", title="x", source_url="https://example.test")
    text = _save_error_text(summary, exc)
    assert text == "закупка 0372100009524000161 не сохранена: value too long for type character varying(500)"
