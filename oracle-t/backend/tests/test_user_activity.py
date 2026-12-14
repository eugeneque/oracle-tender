"""Активность пользователей (10.12.2026, раздел 181): правила, запись действий, статистика."""

import uuid

from app.services.user_activity_rules import classify


def _h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_classify_rules():
    tender = str(uuid.uuid4())
    assert classify("POST", f"/tenders/{tender}/analyze").key == "tender.analyze"
    assert classify("POST", f"/tenders/{tender}/analyze").tender_id == tender
    assert classify("POST", f"/tenders/{tender}/compliance/reviews").kind == "ai_review"
    assert classify("GET", "/export/tenders.xlsx").kind == "export"
    assert classify("GET", f"/tenders/{tender}/documents/abc/download").key == "export.tender_document"
    assert classify("PUT", "/products/5/characteristics").key == "catalog.edit.characteristics"
    assert classify("PUT", "/meter-market/variants/915/interface").key == "analytics.edit.variant"
    # Чтение страниц и служебные отметки — не действия.
    assert classify("GET", "/tenders") is None
    assert classify("POST", f"/tenders/{tender}/monitoring/seen") is None
    assert classify("POST", "/auth/login") is None
    # Изменение по незнакомому адресу — «прочее», с адресом.
    other = classify("POST", "/something/new")
    assert other.key == "other" and other.details == "POST /something/new"


def _new_user(client, admin_token, role="user"):
    username = f"act_{uuid.uuid4().hex[:8]}"
    user = client.post(
        "/users",
        json={"username": username, "password": "ActPass123", "full_name": "Act User", "role": role},
        headers=_h(admin_token),
    ).json()
    token = client.post("/auth/login", json={"username": username, "password": "ActPass123"}).json()["access_token"]
    return user, token


def test_actions_are_recorded_and_paginated(client, admin_token):
    user, token = _new_user(client, admin_token)
    assert client.get("/export/tenders.xlsx", headers=_h(token)).status_code == 200
    for _ in range(11):
        client.post("/tags", json={"name": f"t{uuid.uuid4().hex[:6]}"}, headers=_h(token))

    first = client.get(f"/users/{user['id']}/actions", headers=_h(admin_token)).json()
    assert first["total"] >= 13  # вход + выгрузка + метки
    assert len(first["items"]) == 10
    labels = [item["label"] for item in first["items"]]
    assert "Настройки" in labels
    second = client.get(f"/users/{user['id']}/actions?page=1", headers=_h(admin_token)).json()
    all_actions = {item["action"] for item in second["items"]} | {item["action"] for item in first["items"]}
    assert {"auth.login", "export.tenders"} <= all_actions

    listed = next(u for u in client.get("/users", headers=_h(admin_token)).json() if u["id"] == user["id"])
    assert listed["last_seen_at"] is not None


def test_stats_and_role_dependent_work_areas(client, admin_token):
    analyst, token = _new_user(client, admin_token, role="analyst")
    client.get("/export/tenders.xlsx", headers=_h(token))
    stats = client.get(f"/users/{analyst['id']}/stats", headers=_h(admin_token))
    assert stats.status_code == 200, stats.text
    data = stats.json()
    assert data["contributions"]["year_total"] >= 2
    assert len(data["contributions"]["days"]) >= 7 * 52
    assert data["busiest_weekday"] is not None
    work = {row["key"]: row for row in data["work"]}
    # Аналитику «Каталог продукции» закрыт, «Аналитика» — открыта.
    assert work["catalog"]["available"] is False
    assert work["analytics"]["available"] is True
    assert data["ai"]["month_tokens"] == 0


def test_heatmap_and_access(client, admin_token):
    _, token = _new_user(client, admin_token)
    heat = client.get("/users/activity/heatmap?days=7", headers=_h(admin_token)).json()
    assert len(heat["cells"]) == 7 and all(len(row) == 24 for row in heat["cells"])
    assert heat["total"] >= 1 and heat["active_users"] >= 1
    assert client.get("/users/activity/heatmap", headers=_h(token)).status_code == 403


def test_user_report_pdf(client, admin_token):
    """Отчёт по пользователю в PDF (раздел 185): только админ, в шапке — когда и кем сформирован,
    выгрузка попадает в ленту действий автора."""

    import io

    import pdfplumber

    user, token = _new_user(client, admin_token, role="analyst")
    assert client.get(f"/users/{user['id']}/report.pdf", headers=_h(token)).status_code == 403

    response = client.get(f"/users/{user['id']}/report.pdf", headers=_h(admin_token))
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment" in response.headers["content-disposition"]
    with pdfplumber.open(io.BytesIO(response.content)) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "Act User" in text and "Аналитик" in text
    assert "Сформирован" in text and "(МСК)" in text and "Сформировал:" in text
    assert "Действий за год" in text and "Действия по видам" in text and "Все действия" in text
    assert "Вход в систему" in text and "за всё время (с " in text

    me = client.get("/auth/me", headers=_h(admin_token)).json()
    feed = client.get(f"/users/{me['id']}/actions", headers=_h(admin_token)).json()
    assert feed["items"][0]["action"] == "export.user_report"


def test_user_report_pdf_period_and_full_log(client, admin_token):
    """Отчёт берёт все действия за период, а не 25 последних (14.12.2026): коллега решила, что
    выгружается «только этот месяц». Старые действия входят «за всё время» и не входят в период."""

    import io
    from datetime import datetime, timedelta, timezone

    import pdfplumber

    from app.db.session import SessionLocal
    from app.models.user_action import UserAction

    user, _ = _new_user(client, admin_token)
    old_day = datetime.now(timezone.utc) - timedelta(days=200)
    db = SessionLocal()
    try:
        db.add_all(
            UserAction(user_id=uuid.UUID(user["id"]), created_at=old_day + timedelta(minutes=i), action="tender.relevance", kind="tenders")
            for i in range(40)
        )
        db.commit()
    finally:
        db.close()

    def text_of(query: str = "") -> str:
        response = client.get(f"/users/{user['id']}/report.pdf{query}", headers=_h(admin_token))
        assert response.status_code == 200, response.text
        with pdfplumber.open(io.BytesIO(response.content)) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages)

    everything = text_of()
    # 40 старых отметок — все в журнале (40 строк) и одной строкой в сводке «Действия по видам».
    assert everything.count("Отметка релевантности") == 41
    assert "Отметка релевантности Закупки 40" in everything
    assert f"с {(old_day.astimezone(timezone(timedelta(hours=3)))).strftime('%d.%m.%Y')}" in everything

    today = datetime.now(timezone(timedelta(hours=3))).date()
    recent = text_of(f"?date_from={today - timedelta(days=30)}&date_to={today}")
    assert "Отметка релевантности" not in recent and "Вход в систему" in recent

    bad = client.get(f"/users/{user['id']}/report.pdf?date_from={today}&date_to={today - timedelta(days=1)}", headers=_h(admin_token))
    assert bad.status_code == 422 and "Начало периода" in bad.json()["detail"]


def test_action_labels_explain_themselves():
    """Подписи, о которых спрашивала коллега (14.12.2026): общая правка карточки — это форма
    классификации, «Дополнительно» — извлечение условий моделью, релевантность — своим адресом."""

    tender = str(uuid.uuid4())
    from app.services.user_activity_rules import ACTION_LABELS

    assert ACTION_LABELS[classify("PATCH", f"/tenders/{tender}").key] == "Правка классификации закупки"
    assert ACTION_LABELS[classify("PATCH", f"/tenders/{tender}/relevance").key] == "Отметка релевантности"
    assert "Извлечение условий" in ACTION_LABELS[classify("POST", f"/tenders/{tender}/extra-sections").key]
