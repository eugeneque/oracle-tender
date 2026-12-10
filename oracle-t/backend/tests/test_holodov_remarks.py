"""Замечания Холодова по закупкам (10.12.2026, раздел 184).

1. Дубли в «Всех»: ТЭК-Торг пишет заказчика полной формой («АКЦИОНЕРНОЕ ОБЩЕСТВО …»), ЕИС —
   сокращённой («АО …»), а номера ЕИС у ТЭК-Торга нет — ни ключ перепубликации, ни номер
   закупку не сводили. Форма собственности теперь сворачивается одинаково в Python и в SQL,
   а запись площадки без номера получает номер ЕИС той же закупки (в любом порядке прихода).
"""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.adapters.base import TenderSummary
from app.db.session import SessionLocal
from app.models.source import Source
from app.models.tender import Tender
from app.services.tender_service import _upsert_tender, fold_org_name


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('АКЦИОНЕРНОЕ ОБЩЕСТВО "РОССЕТИ ЦЕНТР"', "аороссетицентр"),
        ('АО "Россети Центр"', "аороссетицентр"),
        ("Публичное акционерное общество «Россети Сибирь»", "паороссетисибирь"),
        ("ПАО «Россети Сибирь»", "паороссетисибирь"),
        ("Общество с ограниченной ответственностью «Энергосбыт»", "оооэнергосбыт"),
        ("ООО Энергосбыт", "оооэнергосбыт"),
        ("Муниципальное унитарное предприятие «Водоканал»", "мупводоканал"),
        ("Энергоакционерное обществознание", "энергоакционерноеобществознание"),
        (None, ""),
    ],
)
def test_fold_org_name_python_equals_sql(value, expected):
    """Одно правило в двух местах: Python (поиск записи ЕИС) и SQL (триггер ключа)."""

    assert fold_org_name(value) == expected
    db = SessionLocal()
    try:
        assert (db.scalar(select(func.fold_org_name(value))) or "") == expected
    finally:
        db.close()


def _source(db, name, type_="etp"):
    source = Source(
        key=f"stub_{name}_{uuid.uuid4().hex[:8]}",
        name=f"Тестовая площадка {name} {uuid.uuid4().hex[:6]}",
        url="https://example.test",
        type=type_,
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


def _summary(marker, customer, number=None, price="1250000.00"):
    return TenderSummary(
        external_id=f"{marker}-{uuid.uuid4().hex[:6]}",
        title=f"Поставка приборов учета электроэнергии {marker}",
        source_url="https://example.test/t",
        registry_number=number,
        customer_name=customer,
        price=Decimal(price),
        publish_date=date(2026, 11, 13),
    )


def _number():
    return "3261" + str(uuid.uuid4().int)[:7]


def test_twin_key_ignores_legal_form():
    db = SessionLocal()
    first, second = _source(db, "tek"), _source(db, "sber")
    try:
        marker = uuid.uuid4().hex[:8]
        _upsert_tender(db, first, _summary(marker, 'АКЦИОНЕРНОЕ ОБЩЕСТВО "СЕТЕВАЯ КОМПАНИЯ"'), groups=[])
        _upsert_tender(db, second, _summary(marker, 'АО "Сетевая компания"'), groups=[])
        db.commit()
        keys = db.scalars(select(Tender.twin_key).where(Tender.source_id.in_([first.id, second.id]))).all()
        assert len(keys) == 2 and keys[0] == keys[1] and "аосетеваякомпания" in keys[0]
    finally:
        _cleanup(db, [first, second])


def test_platform_record_after_eis_is_not_duplicated():
    """ЕИС пришла первой: запись ТЭК-Торга той же закупки не создаётся."""

    db = SessionLocal()
    eis, tek = _source(db, "eis"), _source(db, "tek")
    try:
        marker, number = uuid.uuid4().hex[:8], _number()
        assert _upsert_tender(db, eis, _summary(marker, 'АО "Сетевая компания"', number), groups=[]) is True
        db.flush()
        assert _upsert_tender(db, tek, _summary(marker, 'АКЦИОНЕРНОЕ ОБЩЕСТВО "СЕТЕВАЯ КОМПАНИЯ"'), groups=[]) is False
        # Другая цена — другая закупка (лот, повтор), её не трогаем.
        assert _upsert_tender(db, tek, _summary(marker, 'АО "Сетевая компания"', price="99.00"), groups=[]) is True
        db.commit()
        assert db.scalar(select(func.count()).where(Tender.source_id == tek.id)) == 1
    finally:
        _cleanup(db, [eis, tek])


def test_eis_record_after_platform_gives_its_number():
    """Площадка пришла первой: запись ЕИС отдаёт ей номер — в «Всех» одна закупка."""

    db = SessionLocal()
    eis, tek = _source(db, "eis"), _source(db, "tek")
    try:
        marker, number = uuid.uuid4().hex[:8], _number()
        _upsert_tender(db, tek, _summary(marker, 'АКЦИОНЕРНОЕ ОБЩЕСТВО "СЕТЕВАЯ КОМПАНИЯ"'), groups=[])
        db.flush()
        _upsert_tender(db, eis, _summary(marker, 'АО "Сетевая компания"', number), groups=[])
        db.commit()
        platform = db.scalar(select(Tender).where(Tender.source_id == tek.id))
        assert platform.registry_number == number
        db.refresh(platform)
        assert platform.twin_key is None
    finally:
        _cleanup(db, [eis, tek])


def test_two_lots_of_one_platform_keep_no_number():
    """Две подходящие записи одной площадки — лоты: номер ЕИС им не раздаём."""

    db = SessionLocal()
    eis, tek = _source(db, "eis"), _source(db, "tek")
    try:
        marker, number = uuid.uuid4().hex[:8], _number()
        _upsert_tender(db, tek, _summary(marker, 'АО "Сетевая компания"'), groups=[])
        _upsert_tender(db, tek, _summary(marker, 'АО "Сетевая компания"'), groups=[])
        db.flush()
        _upsert_tender(db, eis, _summary(marker, 'АО "Сетевая компания"', number), groups=[])
        db.commit()
        numbers = db.scalars(select(Tender.registry_number).where(Tender.source_id == tek.id)).all()
        assert numbers == [None, None]
    finally:
        _cleanup(db, [eis, tek])
