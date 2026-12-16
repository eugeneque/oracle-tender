"""Вкладка «Информация» карточки закупки и аватары участников в списке (15.12.2026, раздел 197).

Кто работал с закупкой и когда: кто разобрал (версии заключения с автором — все, а не только
текущая), кто отправил в Bitrix24, кто что менял (лента `user_actions`, её пишет
`AuditLogMiddleware`), сколько раз и кем закупка просмотрена (`tender_views`).

Действия ищутся по всем записям закупки (ЕИС, площадка, Госплан — `tender_twins`): человек
открывает любую из них, а разбор и счётчик просмотров у закупки общие.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.ai_profile import AiProfileScore
from app.models.bitrix_deal import BitrixAiRequest
from app.models.tender import Tender
from app.models.tender_view import TenderView
from app.models.user import User
from app.models.user_action import UserAction
from app.services import tender_twins
from app.services.user_activity_rules import ACTION_KINDS, ACTION_LABELS

# Повторное открытие тем же человеком в пределах получаса — тот же просмотр: карточку
# закрывают и открывают снова, переключаясь между закупками.
REPEAT_WINDOW = timedelta(minutes=30)
# Личное — не «работа с закупкой»: избранное видит только сам человек.
PERSONAL_ACTIONS = {"tender.bookmark", "tender.unbookmark"}
EVENTS_LIMIT = 100
LIST_AVATARS = 3


def group_ids(db: Session, subject: Tender) -> list[uuid.UUID]:
    """Все записи закупки: основная и её двойники."""

    return [subject.id, *(twin.id for twin in tender_twins.twins(db, subject))]


def record_view(db: Session, subject: Tender, user: User) -> dict:
    """Засчитывает просмотр, если этот человек не смотрел закупку последние полчаса."""

    now = datetime.now(timezone.utc)
    recent = db.scalar(
        select(TenderView.id)
        .where(
            TenderView.user_id == user.id,
            TenderView.tender_id == subject.id,
            TenderView.viewed_at >= now - REPEAT_WINDOW,
        )
        .limit(1)
    )
    counted = recent is None
    if counted:
        db.add(TenderView(tender_id=subject.id, user_id=user.id, viewed_at=now))
        db.commit()
    count = db.scalar(select(func.count()).where(TenderView.tender_id == subject.id)) or 0
    return {"count": count, "counted": counted}


def _person(users: dict, user_id: uuid.UUID | None) -> dict:
    user = users.get(user_id) if user_id else None
    return {
        "user_id": user_id,
        "name": user.full_name if user else None,
        "has_avatar": bool(user and user.avatar_updated_at),
        # Версия аватара — ключ кэша картинки в интерфейсе: сменил аватар — картинка обновилась.
        "avatar_updated_at": user.avatar_updated_at if user else None,
        "role": user.role if user else None,
    }


def _users(db: Session, ids: set) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {user.id: user for user in db.scalars(select(User).where(User.id.in_(ids)))}


def info(db: Session, subject: Tender) -> dict:
    ids = group_ids(db, subject)

    actions = list(
        db.scalars(
            select(UserAction)
            .where(UserAction.tender_id.in_(ids), UserAction.action.notin_(PERSONAL_ACTIONS))
            .order_by(UserAction.created_at.desc())
            .limit(EVENTS_LIMIT)
        )
    )
    scores = list(
        db.scalars(
            select(AiProfileScore)
            .where(AiProfileScore.tender_id == subject.id)
            .order_by(AiProfileScore.is_current.desc(), AiProfileScore.calculated_at.desc())
        )
    )
    bitrix = list(
        db.scalars(
            select(BitrixAiRequest)
            .where(BitrixAiRequest.tender_id.in_(ids), BitrixAiRequest.sent_by_id.is_not(None))
            .order_by(BitrixAiRequest.created_at.desc())
            .limit(20)
        )
    )
    view_rows = db.execute(
        select(
            TenderView.user_id,
            func.count().label("count"),
            func.max(TenderView.viewed_at).label("last"),
        )
        .where(TenderView.tender_id == subject.id)
        .group_by(TenderView.user_id)
        .order_by(func.max(TenderView.viewed_at).desc())
    ).all()

    users = _users(
        db,
        {a.user_id for a in actions}
        | {s.calculated_by_id for s in scores}
        | {b.sent_by_id for b in bitrix}
        | {row.user_id for row in view_rows},
    )

    # Участники — все, кто что-то делал с закупкой, свежие первыми. Просмотр участием не
    # считается: для него отдельный счётчик.
    last_seen: dict[uuid.UUID, datetime] = {}
    counts: dict[uuid.UUID, int] = defaultdict(int)
    for when, user_id in [
        *((a.created_at, a.user_id) for a in actions),
        *((s.calculated_at, s.calculated_by_id) for s in scores if s.calculated_by_id),
        *((b.sent_at or b.created_at, b.sent_by_id) for b in bitrix),
    ]:
        counts[user_id] += 1
        if user_id not in last_seen or when > last_seen[user_id]:
            last_seen[user_id] = when
    participants = [
        {**_person(users, user_id), "last_at": when, "actions": counts[user_id]}
        for user_id, when in sorted(last_seen.items(), key=lambda item: item[1], reverse=True)
    ]

    return {
        "views": {
            "count": sum(row.count for row in view_rows),
            "viewers": [
                {**_person(users, row.user_id), "count": row.count, "last_viewed_at": row.last}
                for row in view_rows
            ],
        },
        "participants": participants,
        "analyses": [
            {
                "id": score.id,
                "calculated_at": score.calculated_at,
                "is_current": score.is_current,
                "by": _person(users, score.calculated_by_id) if score.calculated_by_id else None,
                "ai_provider": score.ai_provider,
                "ai_model": score.ai_model,
                "overall_score": score.overall_score,
                "verdict": score.verdict,
                "decision": score.decision,
                "fit_label": (score.conclusion or {}).get("fit_label"),
                "headline": (score.conclusion or {}).get("headline") or score.summary,
                "rationale": (score.conclusion or {}).get("rationale"),
            }
            for score in scores
        ],
        "bitrix": [
            {
                "at": request.sent_at or request.created_at,
                "by": _person(users, request.sent_by_id),
                "accepted": request.accepted,
                "deal_id": request.deal_id,
                "error": request.error,
            }
            for request in bitrix
        ],
        "events": [
            {
                "at": action.created_at,
                "by": _person(users, action.user_id),
                "action": action.action,
                "label": ACTION_LABELS.get(action.action, action.action),
                "kind": ACTION_KINDS.get(action.action, "other"),
            }
            for action in actions
        ],
    }


def participants_for_list(db: Session, tenders: list[Tender]) -> dict[uuid.UUID, dict]:
    """Аватары в строке списка: до трёх последних участников и сколько их всего.

    Один запрос на выдачу: действия по всем записям страницы и их основным записям, без
    личных. Разбор, запущенный человеком, тоже пишется в `user_actions` (`tender.ai_score`),
    так что отдельный запрос к версиям заключения не нужен."""

    if not tenders:
        return {}
    ids = [tender.id for tender in tenders]
    subject_of = tender_twins.subject_ids(db, ids)
    # Записи, разбор которых хранится у одной основной, показывают общих участников.
    members: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for tender_id in ids:
        members[subject_of.get(tender_id, tender_id)].add(tender_id)
    subjects = set(members)
    for twin_id, subject_id in db.execute(
        select(Tender.id, Tender.analysis_tender_id).where(Tender.analysis_tender_id.in_(subjects))
    ).all():
        members[subject_id].add(twin_id)
    owner = {member: subject for subject, group in members.items() for member in group}

    rows = db.execute(
        select(UserAction.tender_id, UserAction.user_id, func.max(UserAction.created_at).label("last"))
        .where(UserAction.tender_id.in_(list(owner)), UserAction.action.notin_(PERSONAL_ACTIONS))
        .group_by(UserAction.tender_id, UserAction.user_id)
    ).all()
    latest: dict[uuid.UUID, dict[uuid.UUID, datetime]] = defaultdict(dict)
    for tender_id, user_id, last in rows:
        subject_id = owner[tender_id]
        if user_id not in latest[subject_id] or last > latest[subject_id][user_id]:
            latest[subject_id][user_id] = last
    users = _users(db, {user_id for per in latest.values() for user_id in per})

    out: dict[uuid.UUID, dict] = {}
    for tender_id in ids:
        per = latest.get(owner.get(tender_id, tender_id), {})
        ordered = sorted(per.items(), key=lambda item: item[1], reverse=True)
        out[tender_id] = {
            "participants": [
                {**_person(users, user_id), "last_at": when} for user_id, when in ordered[:LIST_AVATARS]
            ],
            "participants_count": len(ordered),
        }
    return out
