"""Раздел настроек «Ответы специалистов» (28.09.2026): все согласия и несогласия с
заключениями ИИ по всем закупкам — кто, когда, что написал, заключение до и после.

Страница «Тендеры → Ответы» (15.12.2026, раздел 197): ответы менеджеров и их проверка
администратором — принять (как есть или с правкой), отклонить, ответить самому."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_tender_admin
from app.db.session import get_db
from app.models.tender import Tender
from app.models.user import User
from app.schemas.tender import (
    AiFeedbackCreated,
    AiFeedbackOut,
    AiFeedbackPage,
    AnswerAccept,
    AnswerOut,
    AnswerPage,
    AnswerReject,
    AnswerReplace,
)
from app.schemas.job import BackgroundJobOut
from app.services import ai_feedback_service

router = APIRouter(prefix="/ai-feedback", tags=["ai-feedback"])


def _error(exc: ai_feedback_service.FeedbackError) -> HTTPException:
    code = (
        status.HTTP_409_CONFLICT
        if isinstance(exc, ai_feedback_service.FeedbackConflict)
        else status.HTTP_422_UNPROCESSABLE_ENTITY
    )
    return HTTPException(status_code=code, detail=str(exc))


def _created(db: Session, item, job) -> AiFeedbackCreated:
    names = ai_feedback_service.people_names(db, [item])
    tender = db.get(Tender, item.tender_id)
    return AiFeedbackCreated(
        feedback=AiFeedbackOut(**ai_feedback_service.serialize(item, None, tender, names=names)),
        job=BackgroundJobOut.model_validate(job, from_attributes=True) if job else None,
    )


@router.get("", response_model=AiFeedbackPage)
def list_feedback(
    kind: str | None = Query(default=None, description="agree или disagree"),
    limit: int = Query(default=30, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> AiFeedbackPage:
    items, total = ai_feedback_service.list_all(db, kind=kind, limit=limit, offset=offset)
    return AiFeedbackPage(items=[AiFeedbackOut(**item) for item in items], total=total)


@router.get("/answers", response_model=AnswerPage)
def list_answers(
    view: str = Query(default="awaiting", description="awaiting | accepted | rejected | all"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AnswerPage:
    """Ответы менеджеров: администратору — все, менеджеру — свои."""

    try:
        items, total, counts = ai_feedback_service.list_answers(
            db, user, view=view, limit=limit, offset=offset
        )
    except ai_feedback_service.FeedbackError as exc:
        raise _error(exc) from exc
    return AnswerPage(items=[AnswerOut(**item) for item in items], total=total, counts=counts)


@router.get("/answers/count")
def count_answers(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, int]:
    """Счётчик у пункта меню «Ответы»."""

    return {"awaiting": ai_feedback_service.count_awaiting(db, user)}


@router.post("/{feedback_id}/accept", response_model=AiFeedbackCreated)
def accept_answer(
    feedback_id: uuid.UUID,
    payload: AnswerAccept,
    db: Session = Depends(get_db),
    admin: User = Depends(require_tender_admin),
) -> AiFeedbackCreated:
    """Принять ответ менеджера (как есть или с правкой текста): несогласие уходит на пересмотр."""

    try:
        item, job = ai_feedback_service.accept(
            db,
            feedback_id,
            actor=admin,
            text=payload.text,
            share_as_precedent=payload.share_as_precedent,
            note=payload.note,
        )
    except ai_feedback_service.FeedbackError as exc:
        raise _error(exc) from exc
    return _created(db, item, job)


@router.post("/{feedback_id}/reject", response_model=AiFeedbackOut)
def reject_answer(
    feedback_id: uuid.UUID,
    payload: AnswerReject,
    db: Session = Depends(get_db),
    admin: User = Depends(require_tender_admin),
) -> AiFeedbackOut:
    """Отклонить ответ менеджера — модели он не передаётся."""

    try:
        item = ai_feedback_service.reject(db, feedback_id, actor=admin, note=payload.note)
    except ai_feedback_service.FeedbackError as exc:
        raise _error(exc) from exc
    names = ai_feedback_service.people_names(db, [item])
    return AiFeedbackOut(
        **ai_feedback_service.serialize(item, None, db.get(Tender, item.tender_id), names=names)
    )


@router.post("/{feedback_id}/replace", response_model=AiFeedbackCreated)
def replace_answer(
    feedback_id: uuid.UUID,
    payload: AnswerReplace,
    db: Session = Depends(get_db),
    admin: User = Depends(require_tender_admin),
) -> AiFeedbackCreated:
    """«Свой ответ» администратора вместо ответа менеджера."""

    try:
        item, job = ai_feedback_service.replace(
            db,
            feedback_id,
            actor=admin,
            kind=payload.kind,
            text=payload.text,
            share_as_precedent=payload.share_as_precedent,
        )
    except ai_feedback_service.FeedbackError as exc:
        raise _error(exc) from exc
    return _created(db, item, job)
