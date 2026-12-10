"""Тесты чтения журнала операций (раздел 5.9 ТЗ) — раздел «Логирование» в интерфейсе.

Проверяется то, из-за чего журналом перестают пользоваться: фильтр, который молча не
применился (человек видит не то, что просил, и делает неверный вывод о работе системы),
и доступ — журнал открыт всем пользователям, но не анонимам.
"""

from __future__ import annotations

import uuid

from app.models.log import Log, LogLevel
from app.services import log_service


def _entry(db, *, component: str, action: str, level: LogLevel, details: str | None = None) -> Log:
    entry = Log(
        component=component,
        action=action,
        result="success",
        level=level,
        details=details,
    )
    db.add(entry)
    db.flush()
    return entry


def test_filter_by_level_returns_only_requested(db_session):
    marker = uuid.uuid4().hex[:8]
    _entry(db_session, component=f"c_{marker}", action="ok", level=LogLevel.INFO)
    _entry(db_session, component=f"c_{marker}", action="broken", level=LogLevel.ERROR)

    page = log_service.get_logs(db_session, component=f"c_{marker}", levels=["ERROR"])

    assert page.total == 1
    assert page.items[0].action == "broken"
    assert page.items[0].level == "ERROR"


def test_search_matches_details_and_action(db_session):
    marker = uuid.uuid4().hex[:8]
    _entry(
        db_session,
        component=f"c_{marker}",
        action="poll_source:eis",
        level=LogLevel.WARNING,
        details="Таймаут подключения",
    )
    _entry(db_session, component=f"c_{marker}", action="export_tenders", level=LogLevel.INFO)

    by_details = log_service.get_logs(db_session, component=f"c_{marker}", search="таймаут")
    by_action = log_service.get_logs(db_session, component=f"c_{marker}", search="export")

    assert [item.action for item in by_details.items] == ["poll_source:eis"]
    assert [item.action for item in by_action.items] == ["export_tenders"]


def test_newest_entries_come_first(db_session):
    marker = uuid.uuid4().hex[:8]
    _entry(db_session, component=f"c_{marker}", action="первое", level=LogLevel.INFO)
    _entry(db_session, component=f"c_{marker}", action="второе", level=LogLevel.INFO)

    page = log_service.get_logs(db_session, component=f"c_{marker}")

    assert [item.action for item in page.items] == ["второе", "первое"]


def test_total_counts_all_matches_not_just_page(db_session):
    """`total` считает всю выборку фильтра, а не строки на экране: иначе «5 записей»
    при лимите 5 выглядело бы так, будто больше ничего и не было."""

    marker = uuid.uuid4().hex[:8]
    for index in range(7):
        _entry(db_session, component=f"c_{marker}", action=f"строка {index}", level=LogLevel.INFO)

    page = log_service.get_logs(db_session, component=f"c_{marker}", limit=3)

    assert len(page.items) == 3
    assert page.total == 7


def test_user_name_is_resolved(db_session, admin_user):
    marker = uuid.uuid4().hex[:8]
    entry = _entry(db_session, component=f"c_{marker}", action="login", level=LogLevel.INFO)
    entry.user_id = admin_user.id
    db_session.flush()

    page = log_service.get_logs(db_session, component=f"c_{marker}")

    assert page.items[0].user_name == admin_user.full_name


def test_logs_endpoint_requires_auth(client):
    assert client.get("/logs").status_code == 401


def test_logs_endpoint_available_to_regular_user(client, admin_token):
    """Журнал системы читают все пользователи, а не только администратор: без него
    непонятно, почему у тендера нет требований или почему площадка не опрашивалась."""

    created = client.post(
        "/users",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "username": f"log_reader_{uuid.uuid4().hex[:6]}",
            "password": "LogReader123!",
            "full_name": "Читатель журнала",
            "role": "user",
        },
    )
    assert created.status_code in (200, 201), created.text

    token = client.post(
        "/auth/login",
        json={"username": created.json()["username"], "password": "LogReader123!"},
    ).json()["access_token"]

    response = client.get("/logs?limit=5", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert "items" in response.json()

    facets = client.get("/logs/facets", headers={"Authorization": f"Bearer {token}"})
    assert facets.status_code == 200
    assert "INFO" in facets.json()["levels"]


def _timed_entries(db, marker: str) -> None:
    """Три записи с явным временем: в одной транзакции `now()` у всех одинаков, и порядок
    строк в файле без этого не проверить."""

    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    for minutes_ago, action, level, details in (
        (30, "старое", LogLevel.INFO, "первая | с чертой"),
        (10, "сбой", LogLevel.ERROR, "строка 1\nстрока 2"),
        (60 * 30, "позавчерашнее", LogLevel.INFO, None),
    ):
        entry = _entry(db, component=f"c_{marker}", action=action, level=level, details=details)
        entry.timestamp = now - timedelta(minutes=minutes_ago)
    db.flush()


def test_export_txt_is_classic_log_in_chronological_order(db_session, admin_user):
    """Выгрузка за час (28.09.2026): только записи периода, от старых к новым, одна запись —
    одна строка с полями через « | », шапка с периодом и счётчиками по уровням."""

    marker = uuid.uuid4().hex[:8]
    _timed_entries(db_session, marker)

    content, file_name, rows = log_service.export_logs(
        db_session, hours=1, fmt="txt", actor=admin_user, component=f"c_{marker}"
    )
    text = content.decode("utf-8")

    assert rows == 2
    assert file_name.endswith("_1h.txt")
    assert "последний час" in text
    assert f"компонент: c_{marker}" in text
    assert "INFO 1, WARNING 0, ERROR 1, CRITICAL 0" in text
    assert "позавчерашнее" not in text
    assert text.index("старое") < text.index("сбой")
    assert "| ERROR    |" in text
    # Многострочные детали — с отступом, чтобы продолжение не выглядело новой записью.
    assert "строка 1\n    строка 2" in text


def test_export_md_is_a_table_that_survives_pipes_and_newlines(db_session, admin_user):
    marker = uuid.uuid4().hex[:8]
    _timed_entries(db_session, marker)

    content, file_name, rows = log_service.export_logs(
        db_session, hours=24 * 7, fmt="md", actor=admin_user, component=f"c_{marker}"
    )
    text = content.decode("utf-8")

    assert rows == 3
    assert file_name.endswith("_168h.md")
    assert text.startswith("# Журнал операций")
    assert "последняя неделя" in text
    assert "| Время (МСК) | Уровень |" in text
    assert "первая \\| с чертой" in text
    assert "строка 1<br>строка 2" in text
    assert "| **ERROR** |" in text
    # Каждая строка таблицы — ровно 8 неэкранированных черт (7 колонок).
    table_rows = [line for line in text.splitlines() if line.startswith("| ") and "c_" in line]
    assert len(table_rows) == 3
    assert all(line.replace("\\|", "").count("|") == 8 for line in table_rows)


def test_export_endpoint_returns_file_with_name(client, admin_token):
    response = client.get(
        "/logs/export?hours=1&format=md", headers={"Authorization": f"Bearer {admin_token}"}
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/markdown")
    assert ".md" in response.headers["content-disposition"]
    assert int(response.headers["x-exported-rows"]) >= 0

    assert client.get("/logs/export?hours=1").status_code == 401
    bad = client.get(
        "/logs/export?hours=1&format=pdf", headers={"Authorization": f"Bearer {admin_token}"}
    )
    assert bad.status_code == 422


def test_purge_removes_only_entries_older_than_retention(db_session):
    """Хранение журнала — 6 месяцев (раздел 5.9 ТЗ). Свежие записи уборка трогать не должна:
    ошибка в границе стоила бы всей истории работы системы."""

    from datetime import datetime, timedelta, timezone

    marker = uuid.uuid4().hex[:8]
    old = _entry(db_session, component=f"c_{marker}", action="старое", level=LogLevel.INFO)
    old.timestamp = datetime.now(timezone.utc) - timedelta(days=200)
    fresh = _entry(db_session, component=f"c_{marker}", action="свежее", level=LogLevel.INFO)
    db_session.flush()

    log_service.purge_old_entries(db_session, retention_days=180)

    remaining = log_service.get_logs(db_session, component=f"c_{marker}")
    assert [item.action for item in remaining.items] == ["свежее"]
    assert remaining.items[0].id == fresh.id
    assert old.id not in {item.id for item in remaining.items}


def test_purge_removes_finished_jobs_but_keeps_latest_per_tender(db_session, admin_user):
    """Уборка фоновых задач (10.12.2026): отработавшие старше срока уходят, но последняя задача
    каждого вида по закупке остаётся — по ней карточка показывает итог разбора."""

    from datetime import datetime, timedelta, timezone

    from app.models.job import BackgroundJob
    from app.models.source import Source
    from app.models.tender import Tender
    from app.models.user_action import UserAction

    source = Source(key=f"purge_{uuid.uuid4().hex[:8]}", name="Тест", url="https://example.test", type="etp_federal_commercial")
    db_session.add(source)
    db_session.flush()
    tender = Tender(source_id=source.id, external_id=f"P-{uuid.uuid4().hex[:6]}", title="Счётчики", currency="RUB")
    db_session.add(tender)
    db_session.flush()

    now = datetime.now(timezone.utc)

    def job(kind, status, days, tender_id=None):
        item = BackgroundJob(kind=kind, status=status, tender_id=tender_id, created_at=now - timedelta(days=days))
        db_session.add(item)
        return item

    old_poll = job("sources_poll", "success", 200)
    fresh_poll = job("sources_poll", "success", 10)
    stuck = job("sources_poll", "running", 200)
    superseded = job("tender_analysis", "success", 300, tender.id)
    latest_old = job("tender_analysis", "error", 250, tender.id)
    other_kind = job("tender_full_review", "success", 260, tender.id)
    old_action = UserAction(user_id=admin_user.id, action="export.tenders", kind="export", created_at=now - timedelta(days=500))
    kept_action = UserAction(user_id=admin_user.id, action="export.tenders", kind="export", created_at=now - timedelta(days=300))
    db_session.add_all([old_action, kept_action])
    db_session.flush()
    ids = {name: item.id for name, item in locals().items() if isinstance(item, (BackgroundJob, UserAction))}

    log_service.purge_old_entries(db_session, retention_days=180)
    db_session.expire_all()

    gone = {name for name, item_id in ids.items() if db_session.get(BackgroundJob if name != "old_action" and name != "kept_action" else UserAction, item_id) is None}
    assert gone == {"old_poll", "superseded", "old_action"}
