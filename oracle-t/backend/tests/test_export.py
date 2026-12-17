"""Выгрузка тендеров в Excel (раздел 5.7 ТЗ, Приложение D)."""

import io
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import openpyxl
import pytest
from sqlalchemy import select

from app.models.log import Log
from app.models.region import RegionResponsible
from app.models.source import Source
from app.models.tender import Tender
from app.services.export_service import (
    COLUMNS,
    FIRST_DATA_ROW,
    HEADER_ROW,
    _col,
    build_tenders_workbook,
    export_tenders,
)
from app.services.tender_service import TenderFilters

# Заголовки Приложения D в точном порядке — тест сверяет их дословно, потому что заказчик
# принимает выгрузку по позициям приложения, а не по смыслу названий. «Название конкурса» вставлено
# 08.12.2026 по решению пользователя.
APPENDIX_D_HEADERS = [
    "Статус",
    "Начало приёма заявок",
    "Окончание приёма заявок",
    "Осталось дней",
    "Месяц",
    "Сумма",
    "Валюта",
    "Название конкурса",  # 08.12.2026 — по просьбе пользователя, перед типом
    "Тип конкурса",
    "Способ закупки",
    "Организатор",
    "ФО",
    "Регион организатора",
    "Регион поставки",
    "Ответственный за регион",
    "Руководитель ответственный за регион",
    "Наименование ЭТП",
    "Ссылка",
    "ID сделки",
    "Комментарий",
]


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_source(db) -> Source:
    source = Source(
        key=f"export_{uuid.uuid4().hex[:8]}",
        name="Площадка для выгрузки",
        url="https://example.test",
        type="etp_federal_commercial",
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def _make_tender(db, source, **kwargs) -> Tender:
    tender = Tender(
        source_id=source.id,
        external_id=kwargs.pop("external_id", f"EXT-{uuid.uuid4().hex[:8]}"),
        title=kwargs.pop("title", "Поставка приборов учёта"),
        currency=kwargs.pop("currency", "RUB"),
        **kwargs,
    )
    db.add(tender)
    db.commit()
    db.refresh(tender)
    return tender


def _sheet(content: bytes):
    return openpyxl.load_workbook(io.BytesIO(content)).active


def test_export_requires_auth(client):
    assert client.get("/export/tenders.xlsx").status_code == 401


def test_export_contains_all_19_appendix_d_fields(db_session):
    source = _make_source(db_session)
    _make_tender(db_session, source)

    content, rows = build_tenders_workbook(
        db_session, TenderFilters(source_keys=[source.key])
    )
    sheet = _sheet(content)

    headers = [sheet.cell(HEADER_ROW, column).value for column in range(1, len(COLUMNS) + 1)]
    assert headers == APPENDIX_D_HEADERS
    assert rows == 1


def test_export_header_carries_generation_date_and_period(db_session):
    """Дата формирования и период отбора в шапке файла (REQ-5.7-09, 5.7-10)."""

    source = _make_source(db_session)
    _make_tender(db_session, source, publish_date=date(2026, 7, 15))

    content, _ = build_tenders_workbook(
        db_session,
        TenderFilters(
            source_keys=[source.key],
            publish_date_from=date(2026, 7, 1),
            publish_date_to=date(2026, 7, 31),
        ),
    )
    sheet = _sheet(content)

    assert sheet.cell(2, 1).value == "Дата формирования:"
    assert datetime.now().strftime("%d.%m.%Y") in sheet.cell(2, 2).value
    assert sheet.cell(3, 2).value == "дата размещения с 01.07.2026 по 31.07.2026"


def test_export_without_date_filter_says_so_explicitly(db_session):
    """Без ограничения по датам период называется прямо — иначе выгрузку за всю базу
    легко принять за отчёт за месяц."""

    source = _make_source(db_session)
    _make_tender(db_session, source)

    content, _ = build_tenders_workbook(db_session, TenderFilters(source_keys=[source.key]))

    assert "весь период" in _sheet(content).cell(3, 2).value


def test_export_freezes_header_and_sets_autofilter(db_session):
    """Закреплённая шапка и автофильтр (REQ-5.7-04, 5.7-05)."""

    source = _make_source(db_session)
    _make_tender(db_session, source)

    content, _ = build_tenders_workbook(db_session, TenderFilters(source_keys=[source.key]))
    sheet = _sheet(content)

    assert sheet.freeze_panes == f"A{FIRST_DATA_ROW}"
    assert sheet.auto_filter.ref is not None
    assert sheet.auto_filter.ref.startswith(f"A{HEADER_ROW}:")


def test_export_applies_conditional_formatting(db_session):
    """Условное форматирование по сроку подачи и проценту победителя (REQ-5.7-06, 5.7-07).

    Правила именно условные, а не заливка при генерации: пользователь пересортировывает
    выгрузку руками, и цвет должен следовать за значением, а не оставаться на строке.
    """

    source = _make_source(db_session)
    _make_tender(
        db_session, source, application_end=datetime.now(timezone.utc) + timedelta(days=2)
    )

    content, _ = build_tenders_workbook(db_session, TenderFilters(source_keys=[source.key]))
    sheet = _sheet(content)

    ranges = {str(rng.sqref).split(":")[0][0] for rng in sheet.conditional_formatting}
    # D — «Осталось дней», U — AI-оценка, первая колонка после 20 полей.
    assert "D" in ranges
    assert "U" in ranges


def test_export_row_values_follow_appendix_d(db_session):
    source = _make_source(db_session)
    deadline = datetime.now(timezone.utc) + timedelta(days=3)
    _make_tender(
        db_session,
        source,
        external_id="EXPORT-42",
        status="collecting_bids",
        tender_type="supply_only",
        price=Decimal("1234.56"),
        publish_date=date(2026, 4, 10),
        application_end=deadline,
        organizer_name="ГКУ «Заказчик»",
        procurement_method="Электронный аукцион",
        source_url="https://example.test/purchase/42",
        ai_comment="Закупка счётчиков, подходит по классу точности",
    )

    content, _ = build_tenders_workbook(db_session, TenderFilters(source_keys=[source.key]))
    sheet = _sheet(content)
    row = FIRST_DATA_ROW

    assert sheet.cell(row, 1).value == "Сбор заявок"
    assert sheet.cell(row, 8).value == "Поставка приборов учёта"  # название конкурса
    assert sheet.cell(row, 4).value == 3  # осталось дней
    assert sheet.cell(row, 5).value == "апрель"
    assert sheet.cell(row, 6).value == 1234.56
    assert sheet.cell(row, 7).value == "RUB"
    assert sheet.cell(row, 9).value == "Поставка ИПУ"
    assert sheet.cell(row, 10).value == "Электронный аукцион"
    assert sheet.cell(row, 11).value == "ГКУ «Заказчик»"
    assert sheet.cell(row, 17).value == source.name
    # «ID сделки» — сделка Bitrix24 (08.12.2026); пока закупку не выгружали — пусто, а номер
    # закупки — своей колонкой.
    assert sheet.cell(row, 19).value is None
    assert sheet.cell(row, 20).value == "Закупка счётчиков, подходит по классу точности"
    assert sheet.cell(row, _col("Номер закупки")).value == "EXPORT-42"
    assert sheet.cell(row, _col("Дата размещения")).value.date() == date(2026, 4, 10)
    assert sheet.cell(row, _col("Отбор ИИ")).value == "Не проверено"
    assert sheet.cell(row, _col("Где нашлась")).value == source.name


def test_export_dates_are_moscow_time(db_session):
    """Раздел 226: срок подачи в Excel — московское время, как в карточке, а не время в поясе
    сессии базы (на сервере с UTC было на 3 часа раньше)."""

    source = _make_source(db_session)
    _make_tender(
        db_session,
        source,
        external_id="EXPORT-MSK",
        application_start=datetime(2026, 12, 15, 21, 0, tzinfo=timezone.utc),
        application_end=datetime(2027, 1, 12, 6, 0, tzinfo=timezone.utc),
    )
    content, _ = build_tenders_workbook(db_session, TenderFilters(source_keys=[source.key]))
    sheet = _sheet(content)
    assert sheet.cell(FIRST_DATA_ROW, 2).value == datetime(2026, 12, 16, 0, 0)
    assert sheet.cell(FIRST_DATA_ROW, 3).value == datetime(2027, 1, 12, 9, 0)


def test_export_link_cell_is_a_hyperlink(db_session):
    """Ссылка отдаётся именно гиперссылкой (REQ-5.7-08), а не текстом URL."""

    source = _make_source(db_session)
    _make_tender(db_session, source, source_url="https://example.test/purchase/7")

    content, _ = build_tenders_workbook(db_session, TenderFilters(source_keys=[source.key]))
    cell = _sheet(content).cell(FIRST_DATA_ROW, 18)

    assert cell.hyperlink is not None
    assert cell.hyperlink.target == "https://example.test/purchase/7"


def test_delivery_region_falls_back_to_organizer_region(db_session):
    """Регион поставки дублирует регион организатора, если отдельно не указан
    (Приложение D, раздел 5.4 п.6 ТЗ). Подстановка делается в выгрузке, а не в БД: пустое
    поле в базе означает «не определено», и затирать это дублем нельзя."""

    source = _make_source(db_session)
    _make_tender(
        db_session, source, region_organizer_code="23", region_delivery_code=None
    )

    content, _ = build_tenders_workbook(db_session, TenderFilters(source_keys=[source.key]))
    sheet = _sheet(content)

    assert sheet.cell(FIRST_DATA_ROW, 13).value == "Краснодарский край"
    assert sheet.cell(FIRST_DATA_ROW, 14).value == "Краснодарский край"


def test_responsible_columns_filled_from_dictionary(db_session):
    """Два поля Приложения D берутся из справочника «регион → ответственный»."""

    source = _make_source(db_session)
    _make_tender(db_session, source, region_organizer_code="23")
    db_session.merge(
        RegionResponsible(
            region_code="23", responsible_name="Иванов И.И.", manager_name="Петров П.П."
        )
    )
    db_session.commit()

    content, _ = build_tenders_workbook(db_session, TenderFilters(source_keys=[source.key]))
    sheet = _sheet(content)

    assert sheet.cell(FIRST_DATA_ROW, 15).value == "Иванов И.И."
    assert sheet.cell(FIRST_DATA_ROW, 16).value == "Петров П.П."


def test_export_respects_filters(db_session):
    """Выгрузка повторяет срез списка: иначе отчёт расходился бы с тем, что пользователь
    только что отобрал на экране, и объяснить расхождение было бы нечем."""

    source = _make_source(db_session)
    _make_tender(db_session, source, price=Decimal("100.00"))
    _make_tender(db_session, source, price=Decimal("100000.00"))

    _, rows = build_tenders_workbook(
        db_session,
        TenderFilters(source_keys=[source.key], price_min=Decimal("1000")),
    )

    assert rows == 1


def test_export_is_logged(db_session, admin_user):
    """Экспорт данных фиксируется в журнале (REQ-5.9-07)."""

    source = _make_source(db_session)
    _make_tender(db_session, source)

    _, file_name, rows = export_tenders(
        db_session, TenderFilters(source_keys=[source.key]), admin_user
    )

    assert file_name.endswith(".xlsx")
    entry = db_session.scalar(
        select(Log)
        .where(Log.component == "export", Log.action == "export_tenders_xlsx")
        .order_by(Log.timestamp.desc())
    )
    assert entry is not None
    assert entry.user_id == admin_user.id
    assert f"Строк выгружено: {rows}" in entry.details


def test_export_endpoint_returns_xlsx_with_row_count(client, admin_token):
    response = client.get("/export/tenders.xlsx?limit=5", headers=_auth_headers(admin_token))

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert ".xlsx" in response.headers["content-disposition"]
    # Фронт показывает «выгружено N строк», а тело ответа — бинарник: число едет заголовком.
    assert response.headers["x-exported-rows"].isdigit()
    # Файл должен открываться без ошибок (REQ-5.7-11) — если структура битая,
    # openpyxl не разберёт его.
    assert _sheet(response.content).title == "Тендеры"


def test_region_responsible_requires_admin(client, admin_token):
    """Справочник ответственных правит только администратор — это распределение работы
    между людьми, а не пользовательская настройка отображения."""

    created = client.post(
        "/users",
        headers=_auth_headers(admin_token),
        json={
            "username": f"resp_{uuid.uuid4().hex[:8]}",
            "password": "UserPass123!",
            "full_name": "Обычный пользователь",
            "role": "user",
        },
    )
    assert created.status_code == 201, created.text

    token = client.post(
        "/auth/login",
        json={"username": created.json()["username"], "password": "UserPass123!"},
    ).json()["access_token"]

    response = client.put(
        "/dictionaries/region-responsibles/23",
        headers=_auth_headers(token),
        json={"responsible_name": "Сидоров С.С."},
    )
    assert response.status_code == 403


def test_region_responsible_upsert_and_list(client, admin_token):
    response = client.put(
        "/dictionaries/region-responsibles/23",
        headers=_auth_headers(admin_token),
        json={"responsible_name": "Иванов И.И.", "manager_name": "Петров П.П."},
    )
    assert response.status_code == 200, response.text
    assert response.json()["region_name"] == "Краснодарский край"

    # Повторный PUT обновляет ту же запись, а не создаёт вторую.
    updated = client.put(
        "/dictionaries/region-responsibles/23",
        headers=_auth_headers(admin_token),
        json={"responsible_name": "Сидоров С.С.", "manager_name": None},
    )
    assert updated.status_code == 200
    assert updated.json()["responsible_name"] == "Сидоров С.С."
    assert updated.json()["manager_name"] is None

    listed = client.get("/dictionaries/region-responsibles", headers=_auth_headers(admin_token))
    assert listed.status_code == 200
    rows = {row["region_code"]: row for row in listed.json()}
    assert rows["23"]["responsible_name"] == "Сидоров С.С."


def test_region_responsible_rejects_unknown_region(client, admin_token):
    response = client.put(
        "/dictionaries/region-responsibles/99",
        headers=_auth_headers(admin_token),
        json={"responsible_name": "Иванов И.И."},
    )
    assert response.status_code == 404


@pytest.fixture()
def shared_client(db_session):
    """HTTP-клиент на той же откатываемой сессии, что и `db_session`: закупки теста видны API,
    а после теста исчезают вместе с транзакцией."""

    from fastapi.testclient import TestClient

    from app.db.session import get_db
    from app.main import app

    app.dependency_overrides[get_db] = lambda: db_session
    try:
        with TestClient(app) as test_client:
            response = test_client.post(
                "/auth/login",
                json={
                    "username": os.environ["BOOTSTRAP_ADMIN_USERNAME"],
                    "password": os.environ["BOOTSTRAP_ADMIN_PASSWORD"],
                },
            )
            assert response.status_code == 200, response.text
            test_client.headers.update(_auth_headers(response.json()["access_token"]))
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_export_rows_equal_list_for_every_filter(shared_client, db_session):
    """Excel = список (08.12.2026): выгрузка берёт ту же зависимость фильтров, что и список.
    Раньше «Только разобранные», «Подобрано ИИ», теги, этапы, AI-оценка и раздел «Завершённые»
    в файл не доходили — строк было больше, чем на экране, а `marked=finished` давал 422."""

    from app.models.tender_tag import TenderTag, TenderTagLink

    source = _make_source(db_session)
    now = datetime.now(timezone.utc)
    rows = [
        dict(stage="ai_selected", ai_relevant=True, status="collecting_bids", application_end=now + timedelta(days=5), publish_date=date(2026, 1, 15)),
        dict(stage="under_review", ai_relevant=False, status="evaluation", application_end=now - timedelta(days=4), publish_date=date(2026, 5, 3)),
        dict(stage="won", ai_relevant=None, status="completed", application_end=now - timedelta(days=40), publish_date=date(2026, 8, 20)),
        dict(stage="rejected", ai_relevant=True, status="cancelled", application_end=None, publish_date=date(2025, 12, 1)),
        dict(stage="ai_selected", ai_relevant=None, status=None, application_end=now + timedelta(days=1), publish_date=None, title="Трансформаторы тока"),
    ]
    tenders = [_make_tender(db_session, source, **row) for row in rows]
    tag = TenderTag(name=f"тег-{uuid.uuid4().hex[:4]}")
    db_session.add(tag)
    db_session.commit()
    db_session.add(TenderTagLink(tender_id=tenders[0].id, tag_id=tag.id))
    db_session.commit()

    base = f"feed=standard&source={source.key}"
    queries = [
        "",
        "hide_expired=true",
        "hide_expired=true&publish_date_from=2026-01-01",
        "publish_date_from=2026-01-01&publish_date_to=2026-06-30",
        "only_ai_selected=true",
        "hide_ai_rejected=true",
        "analyzed=true",
        f"tag={tag.id}",
        "stage=won&stage=rejected",
        "tender_status=completed",
        "marked=finished",
        "marked=relevant",
        "search=трансформатор",
        "ai_score_min=10",
        "same_day=true",
    ]
    client = shared_client
    totals: dict[str, int] = {}
    for query in queries:
        full = f"{base}&{query}" if query else base
        listed = client.get(f"/tenders?{full}&limit=1")
        exported = client.get(f"/export/tenders.xlsx?{full}")
        assert listed.status_code == 200, (query, listed.text)
        assert exported.status_code == 200, (query, exported.text)
        assert int(exported.headers["X-Exported-Rows"]) == listed.json()["total"], query
        totals[query] = listed.json()["total"]
    # Фильтры действительно сужают (иначе равенство нулей ничего не доказывает).
    assert totals[""] == 5
    assert totals["hide_expired=true"] == 2
    assert totals["marked=finished"] >= 1
    assert totals[f"tag={tag.id}"] == 1
    assert totals["search=трансформатор"] == 1


def test_export_follows_list_sort(shared_client, db_session):
    source = _make_source(db_session)
    now = datetime.now(timezone.utc)
    _make_tender(db_session, source, external_id="SORT-A", application_end=now + timedelta(days=9))
    _make_tender(db_session, source, external_id="SORT-B", application_end=now + timedelta(days=2))
    response = shared_client.get(
        f"/export/tenders.xlsx?feed=standard&source={source.key}&sort_by=application_end&sort_dir=asc"
    )
    sheet = _sheet(response.content)
    numbers = [sheet.cell(FIRST_DATA_ROW + i, _col("Номер закупки")).value for i in range(2)]
    assert numbers == ["SORT-B", "SORT-A"]


def test_funnel_counts_closed_hidden(shared_client, db_session):
    """Воронка говорит, сколько спрятала галочка «Скрывать закрытые» (случай 32616666160)."""

    source = _make_source(db_session)
    now = datetime.now(timezone.utc)
    _make_tender(db_session, source, application_end=now + timedelta(days=3))
    _make_tender(db_session, source, application_end=now - timedelta(days=4), status="evaluation")
    _make_tender(db_session, source, status="completed")
    response = shared_client.get(
        f"/tenders/funnel?feed=standard&source={source.key}&hide_expired=true"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["shown"] == 1
    assert body["closed_hidden"] == 2


def test_funnel_counts_new_recent_among_shown(shared_client, db_session):
    """Зелёная стрелка в шапке «Тендеров»: новые за сутки — только из тех, что в списке (09.12.2026)."""

    source = _make_source(db_session)
    now = datetime.now(timezone.utc)
    _make_tender(db_session, source, application_end=now + timedelta(days=3))
    old = _make_tender(db_session, source, application_end=now + timedelta(days=3))
    old.created_at = now - timedelta(days=2)
    # Новая, но закрытая: спрятана галочкой «Скрывать закрытые» — в «новые» не идёт.
    _make_tender(db_session, source, status="completed")
    db_session.commit()
    response = shared_client.get(
        f"/tenders/funnel?feed=standard&source={source.key}&hide_expired=true"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["shown"] == 2
    assert body["new_recent"] == 1


def test_funnel_collected_follows_new_and_changed_tenders(shared_client, db_session):
    """«Собрано» запоминается по отпечатку данных (17.12.2026, раздел 224: склейка «Все» по всей таблице —
    секунда на каждом открытии списка). Новая закупка и правка, меняющая склейку, видны сразу — в том
    числе внутри одной транзакции, где `now()` и `updated_at` не меняются."""

    source = _make_source(db_session)
    now = datetime.now(timezone.utc)
    first = _make_tender(db_session, source, application_end=now + timedelta(days=3))
    url = "/tenders/funnel?feed=all&hide_expired=true"
    before = shared_client.get(url).json()["collected"]
    assert shared_client.get(url).json()["collected"] == before  # повтор — из запомненного

    second = _make_tender(db_session, source, application_end=now + timedelta(days=3))
    assert shared_client.get(url).json()["collected"] == before + 1

    # Две записи становятся одной закупкой (общий номер ЕИС) — «Собрано» уменьшается, хотя строк столько же.
    number = f"3{uuid.uuid4().int % 10**10:010d}"
    first.registry_number = number
    second.registry_number = number
    db_session.flush()
    assert shared_client.get(url).json()["collected"] == before
