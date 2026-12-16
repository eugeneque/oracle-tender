"""Роль «Менеджер» (15.12.2026, раздел 197 ARCHITECTURE.md).

Менеджер разбирает закупки ИИ и отвечает на заключение, но его ответ не должен попасть модели —
ни в пересмотр этой закупки, ни в её следующие разборы, ни прецедентом в похожие — пока его не
проверит администратор. Менять менеджеру можно только перечисленное (`role_access`), каталог и
«Моя компания» — только просмотр, выгрузка в Bitrix24 — только разобранной закупки.
"""

from __future__ import annotations

import os

import pytest

from app.core.security import create_access_token
from app.models.ai_feedback import FeedbackStatus
from app.models.user import User, UserRole
from app.services import ai_conclusion_service, ai_feedback_service, ai_profile_service
from app.services import bitrix_ai_service, tender_info_service
from app.services.role_access import manager_denial
from tests.test_ai_conclusion import _fake, _fit, _patch
from tests.test_ai_profile import _requirement, _tender, filled_profile  # noqa: F401

REMARK = "Менеджер: у МИРТЕК-32 есть запись в ПП 719 — проходим"


def _person(db, username: str, role: UserRole, name: str) -> User:
    user = User(username=username, password_hash="x", full_name=name, role=role.value)
    db.add(user)
    db.flush()
    return user


@pytest.fixture()
def people(db_session):
    return {
        "manager": _person(db_session, "mgr_one", UserRole.MANAGER, "Менеджер Первый"),
        "manager2": _person(db_session, "mgr_two", UserRole.MANAGER, "Менеджер Второй"),
        "admin": _person(db_session, "mgr_admin", UserRole.ADMIN, "Администратор Проверяющий"),
    }


@pytest.fixture()
def queued(monkeypatch):
    """Задачи не ставятся в очередь по-настоящему — только запоминается, что их ставили."""

    calls: list[dict] = []
    monkeypatch.setattr(ai_feedback_service, "enqueue", lambda db, **kw: calls.append(kw))
    return calls


def _scored(db, monkeypatch, title="Поставка счётчиков электроэнергии трёхфазных"):
    tender = _tender(db, title=title, customer_name="ПАО «Россети Тюмень»")
    _requirement(db, tender, "Счётчик трёхфазный, класс точности 0,5S, RS-485")
    _patch(monkeypatch, _fake(_fit()))
    ai_profile_service.compute_profile_score(db, tender)
    return tender


def _prompts_after_rescore(db, monkeypatch, tender) -> list[str]:
    prompts: list[str] = []
    _patch(monkeypatch, _fake(_fit(), prompts))
    ai_profile_service.compute_profile_score(db, tender)
    return prompts


def test_manager_answer_waits_for_review_and_never_reaches_model(
    db_session, filled_profile, monkeypatch, people, queued
):
    tender = _scored(db_session, monkeypatch)
    answer, job = ai_feedback_service.create(
        db_session, tender, kind="disagree", text=REMARK, actor=people["manager"]
    )

    assert answer.status == FeedbackStatus.AWAITING_REVIEW.value
    assert answer.needs_review is True
    assert job is None and queued == []  # пересмотр не запущен
    # Ни следующий разбор этой закупки…
    assert ai_conclusion_service.feedback_block(db_session, tender) is None
    assert not any(REMARK in text for text in _prompts_after_rescore(db_session, monkeypatch, tender))
    db_session.refresh(answer)
    assert answer.status == FeedbackStatus.AWAITING_REVIEW.value  # пересчёт его не «учёл»
    # …ни похожая закупка.
    similar = _scored(db_session, monkeypatch, "Поставка трёхфазных приборов учёта электроэнергии")
    assert ai_conclusion_service.precedents_block(db_session, similar) == (None, [])

    # Согласие менеджера — тоже на проверку.
    other = _scored(db_session, monkeypatch, "Поставка однофазных счётчиков")
    agree, _ = ai_feedback_service.create(db_session, other, kind="agree", text=None, actor=people["manager"])
    assert agree.status == FeedbackStatus.AWAITING_REVIEW.value


def test_second_manager_answer_is_blocked_while_first_awaits(
    db_session, filled_profile, monkeypatch, people, queued
):
    tender = _scored(db_session, monkeypatch)
    ai_feedback_service.create(db_session, tender, kind="disagree", text=REMARK, actor=people["manager"])

    with pytest.raises(ai_feedback_service.FeedbackConflict, match="Менеджер Первый.*на валидации"):
        ai_feedback_service.create(
            db_session, tender, kind="disagree", text="Не проходим по классу", actor=people["manager2"]
        )


def test_admin_accepts_with_edit_then_answer_goes_to_model(
    db_session, filled_profile, monkeypatch, people, queued
):
    tender = _scored(db_session, monkeypatch)
    answer, _ = ai_feedback_service.create(
        db_session, tender, kind="disagree", text="проходим кажется", actor=people["manager"]
    )

    with pytest.raises(ai_feedback_service.FeedbackError, match="администратор"):
        ai_feedback_service.accept(db_session, answer.id, actor=people["manager2"])

    accepted, _job = ai_feedback_service.accept(
        db_session, answer.id, actor=people["admin"], text=REMARK, share_as_precedent=False
    )
    assert accepted.status == FeedbackStatus.PENDING.value
    assert accepted.review_outcome == "edited"
    assert accepted.original_text == "проходим кажется"
    assert accepted.text == REMARK
    assert accepted.reviewed_by_id == people["admin"].id
    assert accepted.share_as_precedent is False
    assert len(queued) == 1  # пересмотр поставлен

    # Второе решение по тому же ответу — «уже проверено», с именем.
    with pytest.raises(ai_feedback_service.FeedbackConflict, match="Администратор Проверяющий"):
        ai_feedback_service.reject(db_session, answer.id, actor=people["admin"])

    ai_feedback_service.process_pending(db_session, tender, people["admin"])
    db_session.refresh(accepted)
    assert accepted.status == FeedbackStatus.APPLIED.value
    assert REMARK in (ai_conclusion_service.feedback_block(db_session, tender) or "")


def test_rejected_and_replaced_answers_stay_out(db_session, filled_profile, monkeypatch, people, queued):
    tender = _scored(db_session, monkeypatch)
    answer, _ = ai_feedback_service.create(
        db_session, tender, kind="disagree", text=REMARK, actor=people["manager"]
    )
    rejected = ai_feedback_service.reject(
        db_session, answer.id, actor=people["admin"], note="Запись в ПП 719 истекла"
    )
    assert rejected.status == FeedbackStatus.REJECTED.value
    assert rejected.review_note == "Запись в ПП 719 истекла"
    assert ai_conclusion_service.feedback_block(db_session, tender) is None

    # Решение видно менеджеру в центре уведомлений — с тем, кто решил.
    from app.services import activity_service

    items = [item for item in activity_service.feed(db_session, people["manager"]).items if item.kind == "answer_review"]
    assert items and items[0].status == "error" and items[0].owner_name == "Администратор Проверяющий"

    # Новый ответ менеджера, и администратор отвечает сам — ответ менеджера «заменён».
    second, _ = ai_feedback_service.create(
        db_session, tender, kind="disagree", text="Проходим, реестр продлён", actor=people["manager2"]
    )
    own, _ = ai_feedback_service.replace(
        db_session, second.id, actor=people["admin"], kind="disagree", text="Своё замечание администратора"
    )
    db_session.refresh(second)
    assert second.status == FeedbackStatus.REPLACED.value
    assert second.replaced_by_id == own.id
    assert own.status == FeedbackStatus.PENDING.value and own.needs_review is False
    block = ai_conclusion_service.feedback_block(db_session, tender) or ""
    assert "Своё замечание администратора" in block and "реестр продлён" not in block

    # Страница «Ответы»: менеджер видит только свои, администратор — все.
    mine, total, counts = ai_feedback_service.list_answers(
        db_session, people["manager"], view="all", limit=20, offset=0
    )
    assert total == 1 and mine[0]["id"] == answer.id
    everything, total, counts = ai_feedback_service.list_answers(
        db_session, people["admin"], view="rejected", limit=20, offset=0
    )
    assert {item["id"] for item in everything} >= {answer.id, second.id}
    assert counts["awaiting"] == 0


@pytest.mark.parametrize(
    ("method", "path", "allowed"),
    [
        ("GET", "/tenders", True),
        ("GET", "/catalog/products", True),
        ("GET", "/company-profiles", True),
        ("GET", "/logs", True),  # «Логирование» открыто всем ролям (раздел 205)
        ("POST", "/tenders/11111111-1111-1111-1111-111111111111/ai-score", True),
        ("POST", "/tenders/11111111-1111-1111-1111-111111111111/analyze", True),
        ("POST", "/tenders/11111111-1111-1111-1111-111111111111/ai-score/feedback", True),
        ("PUT", "/tenders/11111111-1111-1111-1111-111111111111/tags", True),
        ("POST", "/tenders/11111111-1111-1111-1111-111111111111/views", True),
        ("POST", "/integrations/bitrix24/tenders/11111111-1111-1111-1111-111111111111", True),
        ("POST", "/relevance/profiles", True),
        ("PATCH", "/auth/me", True),
        ("PATCH", "/tenders/11111111-1111-1111-1111-111111111111/stage", False),
        ("PATCH", "/tenders/11111111-1111-1111-1111-111111111111/relevance", False),
        ("POST", "/tenders/11111111-1111-1111-1111-111111111111/compliance/reviews", False),
        ("PATCH", "/tenders/11111111-1111-1111-1111-111111111111/ai-score/feedback/x", False),
        ("PATCH", "/products/11111111-1111-1111-1111-111111111111", False),
        ("PUT", "/company-profile", False),
        ("POST", "/manufacturers", False),
        ("POST", "/ai-feedback/11111111-1111-1111-1111-111111111111/accept", False),
        ("POST", "/relevance/terms", False),
    ],
)
def test_manager_write_whitelist(method, path, allowed):
    assert (manager_denial(method, path) is None) is allowed
    assert (manager_denial(method, f"/api{path}") is None) is allowed


def test_manager_is_refused_by_api(client, db_session):
    """Проверка стоит в `get_current_user`, а не в интерфейсе: адрес можно набрать руками."""

    from sqlalchemy import select

    from app.db.session import SessionLocal

    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.username == "mgr_api"))
        if user is None:
            user = User(username="mgr_api", password_hash="x", full_name="Менеджер API", role="manager")
            session.add(user)
            session.commit()
        token = create_access_token(str(user.id))
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/tenders?limit=1", headers=headers).status_code == 200
    refused = client.put("/company-profile", json={}, headers=headers)
    assert refused.status_code == 403
    assert "Менеджер" in refused.json()["detail"]
    assert client.get("/logs", headers=headers).status_code == 200  # «Логирование» — всем ролям
    assert os.environ.get("BOOTSTRAP_ADMIN_USERNAME")


def test_bitrix_for_manager_needs_analysis(db_session, filled_profile, monkeypatch, people):
    tender = _tender(db_session, title="Поставка счётчиков", customer_name="АО «Энергосбыт»")
    reason = bitrix_ai_service._not_eligible_reason(tender, db=db_session, user=people["manager"])
    assert reason and "разберите" in reason

    _requirement(db_session, tender, "Счётчик однофазный")
    _patch(monkeypatch, _fake(_fit()))
    ai_profile_service.compute_profile_score(db_session, tender, actor=people["manager"])
    assert bitrix_ai_service._not_eligible_reason(tender, db=db_session, user=people["manager"]) is None

    tender.stage = "rejected"
    assert "отклонена" in bitrix_ai_service._not_eligible_reason(tender, db=db_session, user=people["manager"])


def test_views_and_info(db_session, filled_profile, monkeypatch, people):
    tender = _tender(db_session, title="Поставка счётчиков", customer_name="АО «Энергосбыт»")
    _requirement(db_session, tender, "Счётчик однофазный")
    _patch(monkeypatch, _fake(_fit()))
    ai_profile_service.compute_profile_score(db_session, tender, actor=people["manager"])
    ai_profile_service.compute_profile_score(db_session, tender, actor=people["admin"])

    assert tender_info_service.record_view(db_session, tender, people["manager"]) == {"count": 1, "counted": True}
    # Повторное открытие в течение получаса — тот же просмотр.
    assert tender_info_service.record_view(db_session, tender, people["manager"]) == {"count": 1, "counted": False}
    assert tender_info_service.record_view(db_session, tender, people["admin"])["count"] == 2

    info = tender_info_service.info(db_session, tender)
    assert info["views"]["count"] == 2
    # Все версии разбора — с автором, текущая первой.
    analyses = info["analyses"]
    assert [item["by"]["name"] for item in analyses] == ["Администратор Проверяющий", "Менеджер Первый"]
    assert analyses[0]["is_current"] and not analyses[1]["is_current"]
    assert {p["name"] for p in info["participants"]} == {"Администратор Проверяющий", "Менеджер Первый"}
