"""Активность пользователей: лента действий, сетка за год, работа с ИИ, тепловая карта
(10.12.2026, раздел 181 ARCHITECTURE.md).

Всё считается по фактам, без оценок: действия — `user_actions` (что человек сделал руками,
правила — `user_activity_rules`), обращения к модели и токены — `ai_usage_records` (провайдер
возвращает точное число токенов), исправления ответов модели — их собственные таблицы. Дни и
часы — по Москве: «в 9 утра» должно значить 9 утра у людей, а не в UTC.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import Date, cast, extract, func, select
from sqlalchemy.orm import Session

from app.models.ai_feedback import AiScoreFeedback
from app.models.ai_usage import AiUsageRecord
from app.models.compliance_review import ComplianceVerdictReview
from app.models.tender import Tender
from app.models.user import User, UserRole
from app.models.user_action import UserAction
from app.services.ai_usage_service import JOB_KIND_LABELS, OPERATION_LABELS
from app.services.user_activity_rules import ACTION_LABELS, KIND_LABELS

MSK = ZoneInfo("Europe/Moscow")
_TZ = "Europe/Moscow"
CONTRIBUTION_WEEKS = 53


def _local(column):
    return func.timezone(_TZ, column)


def _today() -> date:
    return datetime.now(MSK).date()


# ─────────────────────────────────────────────────────────────────── лента действий


def actions_page(db: Session, user_id: uuid.UUID, *, page: int, page_size: int) -> dict:
    total = db.scalar(select(func.count()).select_from(UserAction).where(UserAction.user_id == user_id)) or 0
    rows = db.execute(
        select(UserAction, Tender.title)
        .outerjoin(Tender, Tender.id == UserAction.tender_id)
        .where(UserAction.user_id == user_id)
        .order_by(UserAction.created_at.desc(), UserAction.id.desc())
        .offset(page * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [
            {
                "id": action.id,
                "created_at": action.created_at,
                "action": action.action,
                "label": ACTION_LABELS.get(action.action, action.action),
                "kind": action.kind,
                "kind_label": KIND_LABELS.get(action.kind, action.kind),
                "tender_id": action.tender_id,
                "tender_title": title,
                "details": action.details,
            }
            for action, title in rows
        ],
    }


def _period_conditions(user_id: uuid.UUID, date_from: date | None, date_to: date | None) -> list:
    """Период отчёта — календарные дни по Москве, обе границы включительно."""

    day = cast(_local(UserAction.created_at), Date)
    conditions = [UserAction.user_id == user_id]
    if date_from is not None:
        conditions.append(day >= date_from)
    if date_to is not None:
        conditions.append(day <= date_to)
    return conditions


def report_actions(db: Session, user_id: uuid.UUID, *, date_from: date | None, date_to: date | None) -> dict:
    """Все действия за период — для PDF-отчёта (14.12.2026).

    Раньше отчёт брал 25 последних действий, и выгрузка выглядела «только за этот месяц». Теперь —
    весь журнал за выбранный период (без периода — за всё, что хранится: `user_actions` живёт
    `USER_ACTIONS_RETENTION_DAYS`), плюс сводка «сколько раз какое действие» и дата первой записи,
    чтобы «за всё время» в шапке было честным.
    """

    conditions = _period_conditions(user_id, date_from, date_to)
    rows = db.execute(
        select(UserAction, Tender.title)
        .outerjoin(Tender, Tender.id == UserAction.tender_id)
        .where(*conditions)
        .order_by(UserAction.created_at.desc(), UserAction.id.desc())
    ).all()
    items = [
        {
            "created_at": action.created_at,
            "action": action.action,
            "label": ACTION_LABELS.get(action.action, action.action),
            "kind": action.kind,
            "kind_label": KIND_LABELS.get(action.kind, action.kind),
            "tender_id": action.tender_id,
            "tender_title": title,
            "details": action.details,
        }
        for action, title in rows
    ]
    summary: dict[str, dict] = {}
    for item in items:
        row = summary.setdefault(
            item["action"],
            {"label": item["label"], "kind": item["kind"], "kind_label": item["kind_label"], "count": 0, "last_at": item["created_at"]},
        )
        row["count"] += 1
    first_at = db.scalar(select(func.min(UserAction.created_at)).where(UserAction.user_id == user_id))
    return {
        "items": items,
        "summary": sorted(summary.values(), key=lambda row: (-row["count"], row["label"])),
        "first_at": first_at,
    }


# ─────────────────────────────────────────────────────────────────── статистика пользователя


def _daily_counts(db: Session, user_id: uuid.UUID, since: date) -> dict[date, int]:
    day = cast(_local(UserAction.created_at), Date)
    rows = db.execute(
        select(day.label("day"), func.count().label("n"))
        .where(UserAction.user_id == user_id, day >= since)
        .group_by(day)
    ).all()
    return {row.day: row.n for row in rows}


def _streak(days: list[date]) -> int:
    best = run = 0
    previous: date | None = None
    for day in sorted(days):
        run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
        best = max(best, run)
        previous = day
    return best


def _ai_stats(db: Session, user_id: uuid.UUID) -> dict:
    now = datetime.now(MSK)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prev_start = (month_start - timedelta(days=1)).replace(day=1)
    tokens = func.coalesce(func.sum(AiUsageRecord.prompt_tokens + AiUsageRecord.completion_tokens), 0)

    def period(start: datetime, end: datetime | None) -> tuple[int, int]:
        conditions = [AiUsageRecord.user_id == user_id, AiUsageRecord.created_at >= start]
        if end is not None:
            conditions.append(AiUsageRecord.created_at < end)
        row = db.execute(select(func.count(AiUsageRecord.id), tokens).where(*conditions)).one()
        return int(row[0]), int(row[1])

    month_calls, month_tokens = period(month_start, None)
    prev_calls, prev_tokens = period(prev_start, month_start)

    # Области: у фоновой задачи — её вид (разбор, AI-оценка, пересмотр по замечанию), у обращений
    # вне очереди — шаг по схеме ответа (сводка аналитики, характеристики продукции).
    rows = db.execute(
        select(
            AiUsageRecord.job_kind,
            AiUsageRecord.operation,
            func.count(AiUsageRecord.id).label("calls"),
            tokens.label("tokens"),
        )
        .where(AiUsageRecord.user_id == user_id)
        .group_by(AiUsageRecord.job_kind, AiUsageRecord.operation)
    ).all()
    areas: dict[str, dict] = {}
    for row in rows:
        label = JOB_KIND_LABELS.get(row.job_kind, row.job_kind) if row.job_kind else OPERATION_LABELS.get(row.operation, row.operation)
        area = areas.setdefault(label, {"label": label, "calls": 0, "tokens": 0})
        area["calls"] += int(row.calls)
        area["tokens"] += int(row.tokens)
    return {
        "month_calls": month_calls,
        "month_tokens": month_tokens,
        "prev_month_calls": prev_calls,
        "prev_month_tokens": prev_tokens,
        "total_calls": sum(area["calls"] for area in areas.values()),
        "areas": sorted(areas.values(), key=lambda area: area["calls"], reverse=True),
    }


# Где человек правит то, что сделала модель или автозаполнение. `roles` — кому область открыта:
# аналитику «Каталог продукции» закрыт, пользователю — «Аналитика» (`frontend/utils/access.ts`).
WORK_AREAS: list[dict] = [
    {"key": "analysis", "label": "Запуски разбора ИИ", "roles": None},
    # Менеджер матрицу только смотрит (раздел 197).
    {"key": "verdicts", "label": "Исправления вердиктов матрицы", "roles": {UserRole.ADMIN.value, UserRole.TENDER_SPECIALIST.value, UserRole.USER.value, UserRole.ANALYST.value}},
    {"key": "feedback", "label": "Замечания к заключению ИИ", "roles": None},
    {"key": "catalog", "label": "Правки автозаполнения «Каталог продукции»", "roles": {UserRole.ADMIN.value, UserRole.TENDER_SPECIALIST.value, UserRole.USER.value}},
    {"key": "analytics", "label": "Правки автозаполнения «Аналитика»", "roles": {UserRole.ADMIN.value, UserRole.ANALYST.value}},
]


def _work(db: Session, user: User) -> list[dict]:
    month_ago = datetime.now(timezone.utc) - timedelta(days=30)

    def summary(model, user_column, time_column, *conditions) -> dict:
        row = db.execute(
            select(
                func.count(),
                func.count().filter(time_column >= month_ago),
                func.max(time_column),
            )
            .select_from(model)
            .where(user_column == user.id, *conditions)
        ).one()
        return {"total": int(row[0]), "month": int(row[1]), "last_at": row[2]}

    sources = {
        "analysis": lambda: summary(UserAction, UserAction.user_id, UserAction.created_at, UserAction.kind == "analysis"),
        "verdicts": lambda: summary(
            ComplianceVerdictReview, ComplianceVerdictReview.user_id, ComplianceVerdictReview.created_at
        ),
        "feedback": lambda: summary(AiScoreFeedback, AiScoreFeedback.user_id, AiScoreFeedback.created_at),
        "catalog": lambda: summary(
            UserAction, UserAction.user_id, UserAction.created_at, UserAction.action.like("catalog.edit.%")
        ),
        "analytics": lambda: summary(
            UserAction, UserAction.user_id, UserAction.created_at, UserAction.action.like("analytics.edit.%")
        ),
    }
    result = []
    for area in WORK_AREAS:
        available = area["roles"] is None or user.role in area["roles"]
        # Правки, сделанные до смены роли, остаются фактом — показываем и их.
        data = sources[area["key"]]()
        result.append({"key": area["key"], "label": area["label"], "available": available, **data})
    return result


def user_stats(db: Session, user: User) -> dict:
    today = _today()
    # Сетка — целые недели с понедельника, последняя — текущая.
    start = today - timedelta(days=today.weekday()) - timedelta(weeks=CONTRIBUTION_WEEKS - 1)
    counts = _daily_counts(db, user.id, start - timedelta(days=30))
    days = [
        {"date": (start + timedelta(days=offset)).isoformat(), "count": counts.get(start + timedelta(days=offset), 0)}
        for offset in range((today - start).days + 1)
    ]
    month = sum(n for d, n in counts.items() if d > today - timedelta(days=30))
    prev_month = sum(n for d, n in counts.items() if today - timedelta(days=60) < d <= today - timedelta(days=30))

    weekday = extract("isodow", _local(UserAction.created_at))
    busiest = db.execute(
        select(weekday.label("dow"), func.count().label("n"))
        .where(UserAction.user_id == user.id)
        .group_by(weekday)
        .order_by(func.count().desc())
        .limit(1)
    ).first()

    active_days = db.scalars(
        select(cast(_local(UserAction.created_at), Date)).where(UserAction.user_id == user.id).distinct()
    ).all()

    return {
        "last_seen_at": user.last_seen_at,
        "contributions": {
            "days": days,
            "year_total": sum(day["count"] for day in days),
            "month_total": month,
            "prev_month_total": prev_month,
        },
        "busiest_weekday": {"weekday": int(busiest.dow) - 1, "count": int(busiest.n)} if busiest else None,
        "longest_streak": _streak(list(active_days)),
        "active_days": len(active_days),
        "ai": _ai_stats(db, user.id),
        "work": _work(db, user),
    }


# ─────────────────────────────────────────────────────────────────── тепловая карта


def heatmap(db: Session, *, days: int) -> dict:
    """Действия всех пользователей по дням недели и часам за последние `days` дней (и итог за
    такой же период до них — для сравнения)."""

    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    local = _local(UserAction.created_at)
    rows = db.execute(
        select(
            extract("isodow", local).label("dow"),
            extract("hour", local).label("hour"),
            func.count().label("n"),
        )
        .where(UserAction.created_at >= since)
        .group_by("dow", "hour")
    ).all()
    cells = [[0] * 24 for _ in range(7)]
    for row in rows:
        cells[int(row.dow) - 1][int(row.hour)] = int(row.n)
    previous = db.scalar(
        select(func.count()).where(UserAction.created_at >= since - timedelta(days=days), UserAction.created_at < since)
    ) or 0
    users = db.scalar(select(func.count(func.distinct(UserAction.user_id))).where(UserAction.created_at >= since)) or 0
    return {
        "days": days,
        "cells": cells,
        "total": sum(map(sum, cells)),
        "previous_total": int(previous),
        "active_users": int(users),
    }
