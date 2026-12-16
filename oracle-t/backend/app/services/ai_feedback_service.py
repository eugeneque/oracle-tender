"""Согласие и несогласие специалиста с заключением ИИ (28.09.2026).

Согласие просто записывается. Несогласие уходит на пересмотр фоновой задачей
`JobKind.AI_FEEDBACK`: оценка пересчитывается с замечаниями в промптах, и к замечанию
прикладывается заключение до и после. Раздел «Ответы специалистов» в настройках и блок
«Комментарии» в карточке читают эти записи.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.jobs import enqueue
from app.models.ai_feedback import AiScoreFeedback, FeedbackKind, FeedbackStatus, ReviewOutcome
from app.models.job import BackgroundJob, JobKind
from app.models.log import LogLevel
from app.models.tender import Tender
from app.models.user import User, UserRole, is_tender_admin
from app.services import ai_conclusion_service, ai_profile_service
from app.services.audit import log_action

MIN_TEXT_LENGTH = 5
MAX_TEXT_LENGTH = 4000
# Сколько раз задача перечитывает очередь замечаний: пришедшее во время пересмотра
# обрабатывается тем же проходом, но бесконечно крутиться нельзя.
MAX_ROUNDS = 3


class FeedbackError(ValueError):
    """Замечание не принято — текст показывается пользователю как есть."""


class FeedbackConflict(FeedbackError):
    """Ответ уже на проверке или уже проверен — интерфейс показывает 409, а не 422."""


def _is_manager(user: User) -> bool:
    return user.role == UserRole.MANAGER.value


def awaiting_manager_answer(db: Session, tender_id: uuid.UUID) -> AiScoreFeedback | None:
    """Ответ менеджера по закупке, который ещё ждёт проверки (раздел 197)."""

    return db.scalar(
        select(AiScoreFeedback)
        .where(
            AiScoreFeedback.tender_id == tender_id,
            AiScoreFeedback.status == FeedbackStatus.AWAITING_REVIEW.value,
        )
        .order_by(AiScoreFeedback.created_at.desc())
        .limit(1)
    )


def create(
    db: Session, tender: Tender, *, kind: str, text: str | None, actor: User
) -> tuple[AiScoreFeedback, BackgroundJob | None]:
    if kind not in {item.value for item in FeedbackKind}:
        raise FeedbackError("Неизвестный вид ответа")
    cleaned = (text or "").strip()
    if kind == FeedbackKind.DISAGREE.value and len(cleaned) < MIN_TEXT_LENGTH:
        raise FeedbackError("Напишите, с чем вы не согласны — модель пересмотрит заключение по этому тексту")
    if len(cleaned) > MAX_TEXT_LENGTH:
        raise FeedbackError(f"Замечание длиннее {MAX_TEXT_LENGTH} символов — сократите его")

    score = ai_profile_service.get_current(db, tender.id)
    if score is None:
        raise FeedbackError("Заключения ещё нет — дождитесь разбора, затем ответьте на него")

    # Ответ менеджера (раздел 197) — и согласие, и несогласие — ждёт проверки администратора и
    # модели не передаётся. Пока один ответ менеджера по закупке на проверке, второй не
    # принимается: два одновременных ответа администратор разбирал бы вслепую.
    for_review = _is_manager(actor)
    if for_review:
        waiting = awaiting_manager_answer(db, tender.id)
        if waiting is not None:
            author = db.get(User, waiting.user_id) if waiting.user_id else None
            raise FeedbackConflict(
                f"Ответ от {author.full_name if author else 'менеджера'} уже на валидации — "
                "дождитесь решения проверяющего"
            )

    if for_review:
        status = FeedbackStatus.AWAITING_REVIEW.value
    elif kind == FeedbackKind.DISAGREE.value:
        status = FeedbackStatus.PENDING.value
    else:
        status = FeedbackStatus.RECORDED.value
    feedback = AiScoreFeedback(
        tender_id=tender.id,
        user_id=actor.id,
        kind=kind,
        text=cleaned or None,
        status=status,
        needs_review=for_review,
        score_before_id=score.id,
        before=ai_conclusion_service.snapshot(score),
    )
    db.add(feedback)
    db.flush()
    # Администратор, ответивший сам, решает этим и ответы менеджеров на проверке: они
    # остаются в архиве как «заменён ответом администратора».
    if is_tender_admin(actor):
        _replace_waiting(db, tender.id, by=feedback, actor=actor)
    log_action(
        db,
        component="ai_feedback",
        action=f"{kind}:{tender.external_id}",
        result=(
            "review" if for_review else "queued" if kind == FeedbackKind.DISAGREE.value else "success"
        ),
        level=LogLevel.INFO,
        details=cleaned[:500] or None,
        user_id=actor.id,
    )
    db.commit()
    db.refresh(feedback)

    job = None
    if status == FeedbackStatus.PENDING.value:
        job = enqueue(db, kind=JobKind.AI_FEEDBACK, tender=tender, actor=actor)
    return feedback, job


# --- проверка ответов менеджеров (раздел 197) -----------------------------------------------


def _replace_waiting(
    db: Session, tender_id: uuid.UUID, *, by: AiScoreFeedback, actor: User
) -> int:
    now = datetime.now(timezone.utc)
    items = list(
        db.scalars(
            select(AiScoreFeedback)
            .where(
                AiScoreFeedback.tender_id == tender_id,
                AiScoreFeedback.status == FeedbackStatus.AWAITING_REVIEW.value,
                AiScoreFeedback.id != by.id,
            )
            .with_for_update()
        )
    )
    for item in items:
        item.status = FeedbackStatus.REPLACED.value
        item.review_outcome = ReviewOutcome.REPLACED.value
        item.reviewed_by_id = actor.id
        item.reviewed_at = now
        item.replaced_by_id = by.id
    return len(items)


def _lock_for_review(db: Session, feedback_id: uuid.UUID, actor: User) -> AiScoreFeedback:
    """Ответ менеджера под блокировкой строки: два администратора, нажавшие одновременно,
    не примут и не отклонят один ответ дважды — второй увидит, кто успел первым."""

    if not is_tender_admin(actor):
        raise FeedbackError("Ответы менеджеров проверяет администратор или тендерный специалист")
    item = db.scalar(
        select(AiScoreFeedback).where(AiScoreFeedback.id == feedback_id).with_for_update()
    )
    if item is None or not item.needs_review:
        raise FeedbackError("Ответ не найден — обновите страницу")
    if item.status != FeedbackStatus.AWAITING_REVIEW.value:
        reviewer = db.get(User, item.reviewed_by_id) if item.reviewed_by_id else None
        db.rollback()
        raise FeedbackConflict(
            "Ответ уже проверен" + (f": {reviewer.full_name}" if reviewer else "")
        )
    return item


def accept(
    db: Session,
    feedback_id: uuid.UUID,
    *,
    actor: User,
    text: str | None = None,
    share_as_precedent: bool = True,
    note: str | None = None,
) -> tuple[AiScoreFeedback, BackgroundJob | None]:
    """Администратор согласен с ответом менеджера — как есть или поправив текст. С этой минуты
    ответ обычный: несогласие уходит модели на пересмотр и может стать прецедентом."""

    from app.services import tender_winner_service

    item = _lock_for_review(db, feedback_id, actor)
    tender = db.get(Tender, item.tender_id)
    if tender is None:
        raise FeedbackError("Закупка удалена")
    if text is not None:
        cleaned = text.strip()
        if item.kind == FeedbackKind.DISAGREE.value and len(cleaned) < MIN_TEXT_LENGTH:
            raise FeedbackError("Текст несогласия слишком короткий — модель пересмотрит заключение по нему")
        if len(cleaned) > MAX_TEXT_LENGTH:
            raise FeedbackError(f"Замечание длиннее {MAX_TEXT_LENGTH} символов — сократите его")
        if cleaned != (item.text or ""):
            item.original_text = item.text
            item.text = cleaned or None
    item.review_outcome = (
        ReviewOutcome.EDITED.value if item.original_text is not None else ReviewOutcome.ACCEPTED.value
    )
    item.reviewed_by_id = actor.id
    item.reviewed_at = datetime.now(timezone.utc)
    item.review_note = (note or "").strip() or None
    item.share_as_precedent = share_as_precedent

    rereview = item.kind == FeedbackKind.DISAGREE.value
    # Закупку, которая закончилась, пока ответ ждал проверки, повторно не разбирают
    # (раздел «Завершённые»): ответ принят в архив без пересмотра и прецедентом не станет.
    if rereview and tender_winner_service.is_finished(db, tender):
        rereview = False
        item.review_note = item.review_note or "Закупка завершена — принят без пересмотра"
    item.status = FeedbackStatus.PENDING.value if rereview else FeedbackStatus.RECORDED.value
    log_action(
        db,
        component="ai_feedback",
        action=f"review_accept:{tender.external_id}",
        result=item.review_outcome,
        level=LogLevel.INFO,
        details=(item.text or "")[:500] or None,
        user_id=actor.id,
    )
    db.commit()
    db.refresh(item)
    job = enqueue(db, kind=JobKind.AI_FEEDBACK, tender=tender, actor=actor) if rereview else None
    return item, job


def reject(
    db: Session, feedback_id: uuid.UUID, *, actor: User, note: str | None = None
) -> AiScoreFeedback:
    """Администратор не согласен с ответом менеджера: ответ остаётся в архиве, модели не
    передаётся. Причину менеджер увидит в уведомлении."""

    item = _lock_for_review(db, feedback_id, actor)
    item.status = FeedbackStatus.REJECTED.value
    item.review_outcome = ReviewOutcome.REJECTED.value
    item.reviewed_by_id = actor.id
    item.reviewed_at = datetime.now(timezone.utc)
    item.review_note = (note or "").strip()[:MAX_TEXT_LENGTH] or None
    tender = db.get(Tender, item.tender_id)
    log_action(
        db,
        component="ai_feedback",
        action=f"review_reject:{tender.external_id if tender else item.tender_id}",
        result="rejected",
        level=LogLevel.INFO,
        details=item.review_note,
        user_id=actor.id,
    )
    db.commit()
    db.refresh(item)
    return item


def replace(
    db: Session,
    feedback_id: uuid.UUID,
    *,
    actor: User,
    kind: str,
    text: str | None,
    share_as_precedent: bool = True,
) -> tuple[AiScoreFeedback, BackgroundJob | None]:
    """«Свой ответ»: администратор отвечает на заключение сам, ответ менеджера — «заменён»."""

    item = _lock_for_review(db, feedback_id, actor)
    tender = db.get(Tender, item.tender_id)
    if tender is None:
        raise FeedbackError("Закупка удалена")
    db.rollback()  # снять блокировку: `create` заменит ответ под своей
    own, job = create(db, tender, kind=kind, text=text, actor=actor)
    if own.kind == FeedbackKind.DISAGREE.value and own.share_as_precedent != share_as_precedent:
        own.share_as_precedent = share_as_precedent
        db.commit()
    db.refresh(own)
    return own, job


def _pending(db: Session, tender_id: uuid.UUID) -> list[AiScoreFeedback]:
    return list(
        db.scalars(
            select(AiScoreFeedback)
            .where(
                AiScoreFeedback.tender_id == tender_id,
                AiScoreFeedback.status.in_(
                    [FeedbackStatus.PENDING.value, FeedbackStatus.PROCESSING.value]
                ),
            )
            .order_by(AiScoreFeedback.created_at)
        )
    )


def resolve_pending(db: Session, tender: Tender, items: list[AiScoreFeedback] | None = None) -> int:
    """Прикладывает к ожидающим замечаниям текущее заключение как «после».

    Вызывается после любого пересчёта оценки, а не только из задачи пересмотра: «Обновить
    разбор» тоже учитывает все замечания, и оставлять их висеть «на пересмотре» было бы
    неправдой.
    """

    items = items if items is not None else _pending(db, tender.id)
    score = ai_profile_service.get_current(db, tender.id)
    if not items or score is None:
        return 0
    after = ai_conclusion_service.snapshot(score)
    response = (score.conclusion or {}).get("feedback_response")
    now = datetime.now(timezone.utc)
    for item in items:
        item.status = FeedbackStatus.APPLIED.value
        item.score_after_id = score.id
        item.after = after
        item.ai_response = response
        item.processed_at = now
        item.error = None
    db.commit()
    return len(items)


def process_pending(db: Session, tender: Tender, actor: User | None) -> str:
    """Тело задачи пересмотра: пересчитывает оценку, пока есть необработанные замечания."""

    # Очередь задач повторяет упавшую задачу (`MAX_ATTEMPTS`): замечания, помеченные ошибкой
    # первой попыткой, возвращаются в работу, иначе повтор нашёл бы пустую очередь и
    # отчитался бы успехом.
    recent = datetime.now(timezone.utc) - timedelta(minutes=15)
    for item in db.scalars(
        select(AiScoreFeedback).where(
            AiScoreFeedback.tender_id == tender.id,
            AiScoreFeedback.status == FeedbackStatus.ERROR.value,
            AiScoreFeedback.created_at >= recent,
        )
    ):
        item.status = FeedbackStatus.PENDING.value
    db.commit()

    processed = 0
    for _ in range(MAX_ROUNDS):
        items = _pending(db, tender.id)
        if not items:
            break
        for item in items:
            item.status = FeedbackStatus.PROCESSING.value
        db.commit()
        try:
            outcome = ai_profile_service.compute_profile_score(db, tender, actor=actor)
        except Exception as exc:  # noqa: BLE001 - ошибка записывается в само замечание
            db.rollback()
            logger.warning(f"Пересмотр заключения {tender.external_id} не удался: {exc}")
            for item in _pending(db, tender.id):
                item.status = FeedbackStatus.ERROR.value
                item.error = str(exc)[:1000]
                item.processed_at = datetime.now(timezone.utc)
            db.commit()
            raise
        processed += resolve_pending(db, tender, items)
        if outcome.messages:
            logger.info(f"Пересмотр {tender.external_id}: {'; '.join(outcome.messages)}")

    score = ai_profile_service.get_current(db, tender.id)
    label = (score.conclusion or {}).get("fit_label") if score else None
    return f"Учтено замечаний: {processed}" + (f"; заключение: {label}" if label else "")


def set_precedent(
    db: Session, tender: Tender, feedback_id: uuid.UUID, *, share: bool, actor: User
) -> AiScoreFeedback:
    """Переносить ли несогласие в похожие закупки (23.10.2026, раздел 71 ARCHITECTURE.md).
    Решает автор или администратор: замечание о частностях одной закупки («в этой
    документации нет СРО») чужому разбору только навредит."""

    item = db.get(AiScoreFeedback, feedback_id)
    if item is None or item.tender_id != tender.id:
        raise FeedbackError("Замечание не найдено — обновите карточку")
    if item.kind != FeedbackKind.DISAGREE.value:
        raise FeedbackError("Прецедентом бывает только несогласие")
    if item.user_id != actor.id and not is_tender_admin(actor):
        raise FeedbackError("Менять это может автор замечания, администратор или тендерный специалист")
    item.share_as_precedent = share
    log_action(
        db,
        component="ai_feedback",
        action=f"precedent_{'on' if share else 'off'}:{tender.external_id}",
        result="success",
        level=LogLevel.INFO,
        details=(item.text or "")[:500] or None,
        user_id=actor.id,
    )
    db.commit()
    db.refresh(item)
    return item


# --- чтение ---------------------------------------------------------------------------------


def serialize(
    item: AiScoreFeedback,
    user_name: str | None,
    tender: Tender | None = None,
    *,
    names: dict | None = None,
) -> dict:
    """`names` — id → (имя, есть ли аватар) для автора и проверившего; без него у автора только
    имя из запроса, а проверивший читается отдельно."""

    names = names or {}
    author = names.get(item.user_id)
    reviewer = names.get(item.reviewed_by_id) if item.reviewed_by_id else None
    return {
        "id": item.id,
        "tender_id": item.tender_id,
        "tender_title": tender.title if tender else None,
        "tender_external_id": tender.external_id if tender else None,
        "source_name": tender.source.name if tender and tender.source else None,
        "user_id": item.user_id,
        "user_name": user_name or (author[0] if author else None),
        "user_has_avatar": bool(author and author[1]),
        "kind": item.kind,
        "text": item.text,
        "status": item.status,
        "error": item.error,
        "before": item.before,
        "after": item.after,
        "ai_response": item.ai_response,
        "share_as_precedent": item.share_as_precedent,
        "created_at": item.created_at,
        "processed_at": item.processed_at,
        "needs_review": item.needs_review,
        "review_outcome": item.review_outcome,
        "reviewed_by_id": item.reviewed_by_id,
        "reviewed_by_name": reviewer[0] if reviewer else None,
        "reviewed_by_has_avatar": bool(reviewer and reviewer[1]),
        "reviewed_at": item.reviewed_at,
        "review_note": item.review_note,
        "original_text": item.original_text,
    }


def people_names(db: Session, items: list[AiScoreFeedback]) -> dict:
    ids = {i for item in items for i in (item.user_id, item.reviewed_by_id) if i}
    if not ids:
        return {}
    return {
        row.id: (row.full_name, row.avatar_updated_at is not None)
        for row in db.execute(
            select(User.id, User.full_name, User.avatar_updated_at).where(User.id.in_(ids))
        ).all()
    }


def list_for_tender(db: Session, tender: Tender) -> list[dict]:
    items = list(
        db.scalars(
            select(AiScoreFeedback)
            .where(AiScoreFeedback.tender_id == tender.id)
            .order_by(AiScoreFeedback.created_at.desc())
        )
    )
    names = people_names(db, items)
    return [serialize(item, None, tender, names=names) for item in items]


def list_all(
    db: Session, *, kind: str | None, limit: int, offset: int
) -> tuple[list[dict], int]:
    query = select(AiScoreFeedback, User.full_name, Tender).outerjoin(
        User, User.id == AiScoreFeedback.user_id
    ).join(Tender, Tender.id == AiScoreFeedback.tender_id)
    count_query = select(func.count()).select_from(AiScoreFeedback)
    if kind:
        query = query.where(AiScoreFeedback.kind == kind)
        count_query = count_query.where(AiScoreFeedback.kind == kind)
    rows = db.execute(
        query.order_by(AiScoreFeedback.created_at.desc()).limit(limit).offset(offset)
    ).all()
    total = db.scalar(count_query) or 0
    names = people_names(db, [item for item, _name, _tender in rows])
    return [serialize(item, name, tender, names=names) for item, name, tender in rows], total


# --- страница «Тендеры → Ответы» (раздел 197) ------------------------------------------------

# Вкладки страницы: на проверке, принятые (как есть и с правкой), отклонённые (и заменённые
# ответом администратора), все.
ANSWER_FILTERS = ("awaiting", "accepted", "rejected", "all")


def _answers_query(user: User, view: str):
    query = select(AiScoreFeedback).where(AiScoreFeedback.needs_review.is_(True))
    # Менеджер видит только свои ответы — со статусом проверки, без кнопок.
    if not is_tender_admin(user):
        query = query.where(AiScoreFeedback.user_id == user.id)
    if view == "awaiting":
        query = query.where(AiScoreFeedback.status == FeedbackStatus.AWAITING_REVIEW.value)
    elif view == "accepted":
        query = query.where(
            AiScoreFeedback.review_outcome.in_(
                [ReviewOutcome.ACCEPTED.value, ReviewOutcome.EDITED.value]
            )
        )
    elif view == "rejected":
        query = query.where(
            AiScoreFeedback.review_outcome.in_(
                [ReviewOutcome.REJECTED.value, ReviewOutcome.REPLACED.value]
            )
        )
    return query


def list_answers(
    db: Session, user: User, *, view: str, limit: int, offset: int
) -> tuple[list[dict], int, dict[str, int]]:
    """Ответы менеджеров с закупкой и текущим заключением: администратору — все, менеджеру —
    свои. Третье значение — сколько ответов в каждой вкладке (счётчики переключателя)."""

    from app.services.tender_winner_service import is_finished

    if view not in ANSWER_FILTERS:
        raise FeedbackError("Неизвестный раздел ответов")
    base = _answers_query(user, view)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    # Ждущие проверки — старые первыми (очередь), решённые — свежие первыми (архив).
    order = (
        AiScoreFeedback.created_at.asc()
        if view == "awaiting"
        else func.coalesce(AiScoreFeedback.reviewed_at, AiScoreFeedback.created_at).desc()
    )
    items = list(db.scalars(base.order_by(order).limit(limit).offset(offset)))
    counts = {
        key: db.scalar(select(func.count()).select_from(_answers_query(user, key).subquery())) or 0
        for key in ANSWER_FILTERS
    }

    names = people_names(db, items)
    tenders = {
        tender.id: tender
        for tender in db.scalars(select(Tender).where(Tender.id.in_({i.tender_id for i in items})))
    } if items else {}
    out: list[dict] = []
    for item in items:
        tender = tenders.get(item.tender_id)
        data = serialize(item, None, tender, names=names)
        current = ai_profile_service.get_current(db, item.tender_id)
        data["current"] = ai_conclusion_service.snapshot(current) if current else None
        # Заключение пересчитали после ответа — администратор должен видеть, что ответ был
        # на прежнюю версию.
        data["conclusion_changed"] = bool(
            current is not None and item.score_before_id is not None and current.id != item.score_before_id
        )
        data["tender"] = (
            {
                "id": tender.id,
                "title": tender.title,
                "number": tender.display_number or tender.external_id,
                "customer_name": tender.customer_name,
                "price": tender.price,
                "currency": tender.currency,
                "application_end": tender.application_end,
                "source_name": tender.source.name if tender.source else None,
                "finished": is_finished(db, tender),
            }
            if tender
            else None
        )
        out.append(data)
    return out, total, counts


def count_awaiting(db: Session, user: User) -> int:
    """Счётчик в меню: администратору — ответы на проверке, менеджеру — его ждущие ответы."""

    query = select(func.count()).select_from(AiScoreFeedback).where(
        AiScoreFeedback.status == FeedbackStatus.AWAITING_REVIEW.value
    )
    if not is_tender_admin(user):
        query = query.where(AiScoreFeedback.user_id == user.id)
    return db.scalar(query) or 0


def recent_decisions(db: Session, user: User, since: datetime) -> list[tuple[AiScoreFeedback, Tender | None, str | None, bool]]:
    """Решения по ответам менеджера — для центра уведомлений: ответ, закупка, кто решил и есть
    ли у него аватар."""

    rows = db.execute(
        select(AiScoreFeedback, Tender, User.full_name, User.avatar_updated_at)
        .outerjoin(Tender, Tender.id == AiScoreFeedback.tender_id)
        .outerjoin(User, User.id == AiScoreFeedback.reviewed_by_id)
        .where(
            AiScoreFeedback.user_id == user.id,
            AiScoreFeedback.needs_review.is_(True),
            AiScoreFeedback.reviewed_at >= since,
        )
        .order_by(AiScoreFeedback.reviewed_at.desc())
        .limit(20)
    ).all()
    return [(item, tender, name, avatar is not None) for item, tender, name, avatar in rows]
