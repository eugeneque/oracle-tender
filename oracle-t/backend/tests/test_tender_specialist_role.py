"""Роль «Тендерный специалист» (16.12.2026, раздел 203 ARCHITECTURE.md).

В работе — как администратор: проверяет ответы менеджеров, отвечает сам (ждущий ответ менеджера
заменяется), правит общие профили, каталог, «Мою компанию», настройки и приложения. Системные блоки —
«Аналитика», «Пользователи», «Обновление», «Логирование», «Модели ИИ» — ему закрыты сервером.
Роль менеджера при этом не меняется (её тесты — `test_manager_role.py`).
"""

from __future__ import annotations

import pytest

from app.core.security import create_access_token
from app.models.ai_feedback import FeedbackStatus
from app.models.relevance_profile import RelevanceProfile
from app.models.user import User, UserRole, is_tender_admin
from app.services import activity_service, ai_conclusion_service, ai_feedback_service
from app.services import relevance_profile_service
from app.services.role_access import manager_denial, specialist_denial
from tests.test_ai_profile import filled_profile  # noqa: F401
from tests.test_manager_role import REMARK, _person, _scored, queued  # noqa: F401


@pytest.fixture()
def people(db_session):
    return {
        "manager": _person(db_session, "spec_mgr", UserRole.MANAGER, "Менеджер Помощник"),
        "specialist": _person(db_session, "spec_one", UserRole.TENDER_SPECIALIST, "Специалист Тендерный"),
        "user": _person(db_session, "spec_user", UserRole.USER, "Пользователь Обычный"),
    }


def test_is_tender_admin():
    assert is_tender_admin(User(role="admin"))
    assert is_tender_admin(User(role="tender_specialist"))
    for role in ("user", "analyst", "manager"):
        assert not is_tender_admin(User(role=role))
    assert not is_tender_admin(None)


def test_specialist_reviews_manager_answers(db_session, filled_profile, monkeypatch, people, queued):
    tender = _scored(db_session, monkeypatch)
    answer, _ = ai_feedback_service.create(
        db_session, tender, kind="disagree", text="проходим кажется", actor=people["manager"]
    )
    assert answer.status == FeedbackStatus.AWAITING_REVIEW.value

    # Обычный пользователь ответы менеджеров не проверяет — как и раньше.
    with pytest.raises(ai_feedback_service.FeedbackError):
        ai_feedback_service.accept(db_session, answer.id, actor=people["user"])

    # Специалист видит все ждущие ответы и счётчик — как администратор.
    assert ai_feedback_service.count_awaiting(db_session, people["specialist"]) >= 1
    items, _total, _counts = ai_feedback_service.list_answers(
        db_session, people["specialist"], view="awaiting", limit=50, offset=0
    )
    assert answer.id in {item["id"] for item in items}
    waiting = [i for i in activity_service.feed(db_session, people["specialist"]).items if i.kind == "answers_waiting"]
    assert waiting

    accepted, _job = ai_feedback_service.accept(
        db_session, answer.id, actor=people["specialist"], text=REMARK, share_as_precedent=False
    )
    assert accepted.status == FeedbackStatus.PENDING.value
    assert accepted.review_outcome == "edited"
    assert accepted.reviewed_by_id == people["specialist"].id
    assert len(queued) == 1


def test_specialist_own_answer_replaces_waiting(db_session, filled_profile, monkeypatch, people, queued):
    tender = _scored(db_session, monkeypatch)
    waiting, _ = ai_feedback_service.create(
        db_session, tender, kind="disagree", text="Проходим, реестр продлён", actor=people["manager"]
    )
    own, _ = ai_feedback_service.create(
        db_session, tender, kind="disagree", text="Замечание специалиста", actor=people["specialist"]
    )
    db_session.refresh(waiting)
    assert waiting.status == FeedbackStatus.REPLACED.value
    assert own.needs_review is False  # ответ специалиста модель видит сразу, без проверки
    block = ai_conclusion_service.feedback_block(db_session, tender) or ""
    assert "Замечание специалиста" in block and "реестр продлён" not in block


def test_specialist_edits_shared_profiles(db_session, people):
    shared = RelevanceProfile(name="Общий", is_default=True, keywords=["счётчик"])
    foreign = RelevanceProfile(name="Чужой", is_default=False, owner_id=people["user"].id, keywords=["счётчик"])
    assert relevance_profile_service.can_edit(shared, people["specialist"])
    assert relevance_profile_service.can_edit(foreign, people["specialist"])
    assert not relevance_profile_service.can_edit(shared, people["user"])


@pytest.mark.parametrize(
    ("path", "closed"),
    [
        ("/logs", True),
        ("/logs/facets", True),
        ("/api/logs/export", True),
        ("/jobs/queue", False),  # очередь разборов — карточка закупки, не «Логирование»
        ("/tenders", False),
        ("/company-profile", False),
    ],
)
def test_specialist_closed_paths(path, closed):
    assert (specialist_denial(path) is not None) is closed


def test_manager_rules_unchanged():
    """Новая роль не трогает список менеджера: каталог и компания ему по-прежнему только просмотр."""

    assert manager_denial("PUT", "/company-profile") is not None
    assert manager_denial("POST", "/ai-feedback/11111111-1111-1111-1111-111111111111/accept") is not None
    assert manager_denial("POST", "/tenders/11111111-1111-1111-1111-111111111111/ai-score/feedback") is None


def _token(username: str, role: str) -> dict[str, str]:
    from sqlalchemy import select

    from app.db.session import SessionLocal

    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.username == username))
        if user is None:
            user = User(username=username, password_hash="x", full_name=username, role=role)
            session.add(user)
            session.commit()
        elif user.role != role:
            user.role = role
            session.commit()
        return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


# Рабочие разделы — как у администратора.
OPEN = [
    "/tenders?limit=1",
    "/company-profile",
    "/integrations/bitrix24",
    "/integrations/bitrix24/ai",
    "/integrations/api-clients",
    "/integrations/rusprofile",
    "/notifications/settings",
    "/source-credentials",
    "/ai-feedback/answers/count",
    "/jobs/queue?scope=mine",
]
# Системные блоки: Аналитика, Пользователи, Обновление, Логирование, Модели ИИ.
CLOSED = [
    "/analytics/overview",
    "/users",
    "/system/update/status",
    "/logs",
    "/logs/facets",
    "/jobs/queue?scope=all",
    "/ai-usage/summary",
    "/integrations/routerai",
    "/integrations/ai-limits",
    "/integrations/yandex-ai-studio",
    "/integrations/matrix-model",
]


def test_specialist_access_by_api(client):
    """Проверка — на сервере: адрес можно набрать руками."""

    headers = _token("spec_api", UserRole.TENDER_SPECIALIST.value)
    for path in OPEN:
        response = client.get(path, headers=headers)
        assert response.status_code == 200, (path, response.status_code, response.text[:200])
    for path in CLOSED:
        response = client.get(path, headers=headers)
        assert response.status_code == 403, (path, response.status_code)
    # Изменение системной модели ИИ — тоже нет; личный выбор модели — да (учётная запись).
    assert client.put("/integrations/ai-provider", json={"provider": "deepseek"}, headers=headers).status_code == 403
    assert client.get("/auth/me", headers=headers).json()["role"] == "tender_specialist"


def test_user_role_still_refused_admin_work(client):
    """Пользователю рабочие «админские» эндпоинты закрыты, как и до новой роли."""

    headers = _token("spec_api_user", UserRole.USER.value)
    assert client.get("/integrations/bitrix24", headers=headers).status_code == 403
    assert client.get("/source-credentials", headers=headers).status_code == 403
    assert client.get("/logs", headers=headers).status_code == 200  # «Логирование» пользователю открыто
