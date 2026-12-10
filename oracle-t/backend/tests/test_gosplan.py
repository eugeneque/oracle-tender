"""Канал «Госплан» (решение 28.09.2026): разбор ответа API и отдельность канала.

Без сети: ответ API взят из реального запроса к v2test.gosplan.info 28.09.2026.
"""

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select

from app.adapters.gosplan import FREE_BASE_URL, PAID_BASE_URL, GosplanAdapter
from app.models.source import Source
from app.services.tender_service import feed_condition_for, poll_source
from tests.test_sources import _StubRegistryAdapter, _unique_registry_number

ITEM_44 = {
    "collecting_finished_at": "2026-10-06T04:00:00",
    "currency_code": "RUB",
    "customers": ["1660013417"],
    "max_price": 80426.0,
    "object_info": "Поставка счетчиков электрической энергии",
    "okpd2": ["26.51.63.130"],
    "published_at": "2026-09-28T11:50:20.291000",
    "purchase_number": "0711200005826000190",
    "purchase_type": "epNotificationEF2020",
    "region": 16,
    "stage": 1,
}

ITEM_223 = {
    "submission_close_at": None,
    "currency_code": "RUB",
    "customer": "6376002095",
    "max_price": 451425.0,
    "object_info": "Комплекс узла учёта",
    "okpd2": ["26.51.63.110"],
    "published_at": "2026-09-28T08:40:19",
    "purchase_number": "32616412633",
    "purchase_type": "purchaseNotice",
    "region": 63,
    "stage": 3,
}


def test_summary_44fz_maps_api_fields():
    summary = GosplanAdapter()._summary("fz44", ITEM_44)

    assert summary.external_id == summary.registry_number == "0711200005826000190"
    assert summary.title == "Поставка счетчиков электрической энергии"
    assert summary.price == Decimal("80426.00")
    assert summary.status == "collecting_bids"
    assert summary.procurement_method == "Электронный аукцион (44-ФЗ)"
    assert summary.application_end == datetime(2026, 10, 6, 4, 0, tzinfo=timezone.utc)
    assert summary.publish_date.isoformat() == "2026-09-28"
    assert summary.okpd2_code == "26.51.63.130"
    assert summary.region_code == "16"
    assert "zakupki.gov.ru" in summary.source_url


def test_summary_223fz_uses_its_own_deadline_and_card():
    summary = GosplanAdapter()._summary("fz223", ITEM_223)

    assert summary.application_end is None
    assert summary.status == "completed"
    assert summary.procurement_method == "Извещение о закупке (223-ФЗ)"
    assert "notice223" in summary.source_url and "32616412633" in summary.source_url


def test_key_switches_to_paid_contour():
    """Без ключа — бесплатный контур, с ключом из «Доступов к площадкам» — платный."""

    adapter = GosplanAdapter()
    assert adapter.base_url == FREE_BASE_URL

    class _Credential:
        password = " secret-key "

    adapter.use_credentials([_Credential()])
    assert adapter.base_url == PAID_BASE_URL
    assert adapter._client().headers["apikey"] == "secret-key"


def test_gosplan_feed_is_not_merged_with_standard_sources(monkeypatch):
    """Закупка, которую уже принесла ЕИС, появляется и в канале Госплана — своей строкой."""

    import app.services.tender_service as tender_service_module
    from app.db.session import SessionLocal
    from app.models.tender import Tender

    registry_number = _unique_registry_number()
    db = SessionLocal()
    try:
        standard = Source(
            key=f"stub_eis_{uuid.uuid4().hex[:8]}",
            name="Тестовая ЕИС",
            url="https://example.test",
            type="eis",
            adapter_key="stub",
            adapter_status="implemented",
        )
        gosplan = Source(
            key=f"stub_gosplan_{uuid.uuid4().hex[:8]}",
            name="Тестовый Госплан",
            url="https://example.test",
            type="gosplan",
            adapter_key="stub",
            adapter_status="implemented",
        )
        db.add_all([standard, gosplan])
        db.commit()

        monkeypatch.setattr(
            tender_service_module,
            "get_adapter",
            lambda key, **kwargs: _StubRegistryAdapter(registry_number, title="Поставка ПУ"),
        )
        first = poll_source(db, standard)
        second = poll_source(db, gosplan)

        def count(feed):
            return db.scalar(
                select(func.count())
                .select_from(Tender)
                .where(Tender.registry_number == registry_number, feed_condition_for(feed))
            )

        assert first.created == 1 and second.created == 1
        assert count("standard") == 1
        assert count("gosplan") == 1
    finally:
        db.close()


def test_all_feed_shows_one_card_with_every_source(monkeypatch):
    """Канал «Все» (08.11.2026): закупка из ЕИС и Госплана — одна строка, стандартная
    запись — представитель, на метке оба ресурса; фильтр «Госплан» её не теряет."""

    import app.services.tender_service as tender_service_module
    from app.db.session import SessionLocal
    from app.models.tender import Tender
    from app.services.tender_service import feed_sources_by_tender

    registry_number = _unique_registry_number()
    db = SessionLocal()
    try:
        sources = [
            Source(
                key=f"stub_{kind}_{uuid.uuid4().hex[:8]}",
                name=f"Тестовый {kind}",
                url="https://example.test",
                type=kind,
                adapter_key="stub",
                adapter_status="implemented",
            )
            for kind in ("gosplan", "eis")
        ]
        db.add_all(sources)
        db.commit()
        gosplan, standard = sources

        monkeypatch.setattr(
            tender_service_module,
            "get_adapter",
            lambda key, **kwargs: _StubRegistryAdapter(registry_number, title="Поставка ПУ"),
        )
        poll_source(db, gosplan)
        poll_source(db, standard)

        def shown(**extra):
            return list(
                db.scalars(
                    select(Tender).where(
                        Tender.registry_number == registry_number,
                        *tender_service_module._build_conditions(
                            tender_service_module.TenderFilters(feed="all", **extra)
                        ),
                    )
                )
            )

        rows = shown()
        assert [row.source_id for row in rows] == [standard.id]
        assert [row.source_id for row in shown(source_keys=[gosplan.key])] == [standard.id]
        labels = feed_sources_by_tender(db, rows)[rows[0].id]
        assert [source.id for source in labels] == [standard.id, gosplan.id]
    finally:
        db.close()


def test_all_feed_keeps_procurement_when_only_one_twin_fails_filter(monkeypatch):
    """Пропажа 16.11.2026 (32616535832, 32616555108): в «Всех» представитель выбирался
    без оглядки на фильтр — модель отклонила самую раннюю запись, и вся закупка исчезала,
    хотя запись площадки фильтру отвечала. Теперь представитель — проходящая запись; а
    «Неактуально» человека по-прежнему прячет закупку целиком."""

    import app.services.tender_service as tender_service_module
    from app.db.session import SessionLocal
    from app.models.tender import Tender

    registry_number = _unique_registry_number()
    db = SessionLocal()
    try:
        sources = [
            Source(
                key=f"stub_{kind}_{uuid.uuid4().hex[:8]}",
                name=f"Тестовый {kind}",
                url="https://example.test",
                type=kind,
                adapter_key="stub",
                adapter_status="implemented",
            )
            for kind in ("eis", "gosplan")
        ]
        db.add_all(sources)
        db.commit()
        earliest, platform = sources

        monkeypatch.setattr(
            tender_service_module,
            "get_adapter",
            lambda key, **kwargs: _StubRegistryAdapter(registry_number, title="Поставка ПУ"),
        )
        poll_source(db, earliest)
        poll_source(db, platform)
        first = db.scalar(select(Tender).where(Tender.source_id == earliest.id))
        first.ai_relevant = False
        db.commit()

        def shown(**extra):
            return [
                row.source_id
                for row in db.scalars(
                    select(Tender).where(
                        Tender.registry_number == registry_number,
                        *tender_service_module._build_conditions(
                            tender_service_module.TenderFilters(feed="all", **extra)
                        ),
                    )
                )
            ]

        assert shown() == [earliest.id]
        assert shown(hide_ai_rejected=True) == [platform.id]

        first.relevance_status = "rejected"
        first.relevance_marked_at = func.now()
        db.commit()
        assert shown(hide_ai_rejected=True) == []
    finally:
        db.close()


def test_all_feed_merges_republished_procedure_without_eis_number():
    """Замечание 09.11.2026: ценовой запрос «Транснефть – Дружба» лежал на ЭТП ГПБ и на
    Сбербанк-АСТ без номера ЕИС — в «Всех» две карточки. Совпадают наименование, заказчик
    (кавычки разные) и день публикации — карточка одна, на метке обе площадки, фильтр по
    второй площадке её не теряет. Записи одной площадки и другой день не склеиваются."""

    from datetime import date, datetime, timezone

    import app.services.tender_service as tender_service_module
    from app.db.session import SessionLocal
    from app.models.tender import Tender
    from app.services.tender_service import feed_sources_by_tender

    marker = uuid.uuid4().hex[:10]
    title = f"Счетчики электроэнергии 0,4кВ. (СЭТ, ПСЧ) {marker}"
    db = SessionLocal()
    try:
        gpb, sber = [
            Source(
                key=f"stub_{name}_{uuid.uuid4().hex[:8]}",
                name=f"Тестовый {name}",
                url="https://example.test",
                type="etp",
                adapter_key="stub",
                adapter_status="implemented",
            )
            for name in ("gpb", "sber")
        ]
        db.add_all([gpb, sber])
        db.flush()

        created = iter(range(10))

        def tender(source, number, customer, day):
            # Время создания — явно по порядку: в одной транзакции `now()` у всех записей
            # одинаковый, и представителя решал бы случайный UUID (тест падал через раз).
            row = Tender(
                source_id=source.id,
                external_id=f"{number}-{marker}",
                registry_number=None if source is sber else f"{number}{marker}",
                title=title,
                customer_name=customer,
                publish_date=day,
                source_url="https://example.test/p",
                created_at=datetime(2026, 11, 9, 10, next(created), tzinfo=timezone.utc),
            )
            db.add(row)
            db.flush()
            return row

        today = date(2026, 11, 9)
        first = tender(gpb, "1043057", "АО ТРАНСНЕФТЬ - ДРУЖБА", today)
        tender(sber, "71349566", 'АО "ТРАНСНЕФТЬ - ДРУЖБА"', today)
        second_lot = tender(gpb, "1043058", "АО ТРАНСНЕФТЬ - ДРУЖБА", today)
        last_year = tender(sber, "61349566", "АО ТРАНСНЕФТЬ - ДРУЖБА", date(2025, 11, 9))
        db.commit()

        def shown(**extra):
            return {
                row.id
                for row in db.scalars(
                    select(Tender).where(
                        Tender.title == title,
                        *tender_service_module._build_conditions(
                            tender_service_module.TenderFilters(feed="all", **extra)
                        ),
                    )
                )
            }

        assert shown() == {first.id, second_lot.id, last_year.id}
        assert first.id in shown(source_keys=[sber.key])
        labels = feed_sources_by_tender(db, [first])[first.id]
        assert [source.id for source in labels] == [gpb.id, sber.id]
    finally:
        db.close()


def test_history_walks_months_and_splits_deep_windows(monkeypatch):
    """Раздел 176: история Госплана — по месяцам `published_after/published_before`; окно,
    упёршееся в предел глубины API, делится пополам. Свежая выдача (`updated_after`) — первой."""

    from datetime import date

    from app.adapters import gosplan

    monkeypatch.setattr(gosplan, "MAX_SKIP", 100)  # предел — две страницы по 100
    adapter = GosplanAdapter(api_key="k", classifiers=("26.51.63",), words=(), sleep=lambda s: None)
    calls = []

    def fake_get(client, path, params):
        calls.append(dict(params))
        if "updated_after" in params or "published_forpast" in params:
            return [{**ITEM_44, "purchase_number": "fresh-1"}]
        after = datetime.fromisoformat(params["published_after"])
        before = datetime.fromisoformat(params["published_before"])
        # Январь 2026 «плотный»: пока окно длиннее 10 дней, каждая страница полная.
        dense = after < datetime(2026, 2, 1) and before > datetime(2026, 1, 1) and (before - after).days > 10
        if dense:
            return [{**ITEM_44, "purchase_number": f"d-{after:%m%d}-{params['skip']}-{n}"} for n in range(100)]
        if params["skip"] > 0:
            return []
        return [{**ITEM_44, "purchase_number": f"{path.split('/')[1]}-{after:%Y%m%d%H}"}]

    adapter._get = fake_get
    months = []
    outcome = adapter.list_history(date(2025, 11, 1), since=None, on_step=months.append)

    ids = {t.external_id for t in outcome.tenders}
    assert "fresh-1" in ids
    assert {"fz44-2025110100", "fz223-2025110100", "fz44-2025120100"} <= ids
    assert months[:3] == ["11.2025", "12.2025", "01.2026"]
    january = [c for c in calls if c.get("published_after", "").startswith("2026-01")]
    # Январь поделён: окна короче месяца.
    assert any(c["published_before"] < "2026-02-01" for c in january)
    assert not outcome.errors


def test_history_target_is_two_years_back():
    """Данные — за два прошлых года и текущий: в 2026 — с начала 2024, в 2027 — с начала 2025."""

    from datetime import date

    from app.services.tender_service import history_target

    assert history_target(date(2026, 12, 9)) == date(2024, 1, 1)
    assert history_target(date(2027, 1, 1)) == date(2025, 1, 1)
