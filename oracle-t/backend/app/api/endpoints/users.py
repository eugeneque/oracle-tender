import urllib.parse
import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_admin
from app.db.session import get_db
from app.models.user import User, UserRole
from app.services import user_activity_service, user_report_pdf
from app.schemas.user import (
    ActivityHeatmap,
    UserActionsPage,
    UserStats,
    UserCreate,
    UserOut,
    UserPasswordChange,
    UserUpdate,
    is_system_username,
)
from app.services.user_service import (
    create_user,
    delete_user,
    get_user_by_id,
    is_last_active_admin,
    list_users,
    set_user_active,
    update_user,
)

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def get_users(
    db: Session = Depends(get_db), _admin: User = Depends(require_admin)
) -> list[User]:
    return list_users(db)


@router.get("/activity/heatmap", response_model=ActivityHeatmap)
def get_activity_heatmap(
    days: int = Query(30, ge=1, le=366),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> dict:
    """Когда пользуются системой: действия всех по дням недели и часам (раздел 181)."""

    return user_activity_service.heatmap(db, days=days)


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def post_user(
    payload: UserCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> User:
    try:
        return create_user(db, payload, admin)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Пользователь с таким логином уже существует",
        )


def _get_user_or_404(db: Session, user_id: uuid.UUID) -> User:
    user = get_user_by_id(db, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")
    return user


def _ensure_password_changeable(user: User) -> None:
    if is_system_username(user.username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Пароль системного администратора задаётся в .env на сервере "
                "и сбрасывается командой reset_admin.py"
            ),
        )


@router.get("/{user_id}", response_model=UserOut)
def get_user(
    user_id: uuid.UUID, db: Session = Depends(get_db), _admin: User = Depends(require_admin)
) -> User:
    return _get_user_or_404(db, user_id)


@router.get("/{user_id}/actions", response_model=UserActionsPage)
def get_user_actions(
    user_id: uuid.UUID,
    page: int = Query(0, ge=0),
    page_size: int = Query(10, ge=1, le=100),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> dict:
    """Лента «Последние действия» на странице пользователя (раздел 181)."""

    _get_user_or_404(db, user_id)
    return user_activity_service.actions_page(db, user_id, page=page, page_size=page_size)


@router.get("/{user_id}/stats", response_model=UserStats)
def get_user_stats(
    user_id: uuid.UUID, db: Session = Depends(get_db), _admin: User = Depends(require_admin)
) -> dict:
    """Активность за год, работа с ИИ и правки автозаполнения (раздел 181)."""

    return user_activity_service.user_stats(db, _get_user_or_404(db, user_id))


@router.get("/{user_id}/report.pdf")
def get_user_report_pdf(
    user_id: uuid.UUID,
    date_from: date | None = Query(default=None, description="Начало периода (день по Москве, включительно)"),
    date_to: date | None = Query(default=None, description="Конец периода (день по Москве, включительно)"),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> Response:
    """Статистика пользователя в PDF — то же, что на его странице, с датой, временем и автором
    отчёта в шапке (раздел 185), и все действия за период (без дат — за всё время, 14.12.2026).
    Выгрузка попадает в ленту действий автора (`export.user_report`)."""

    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="Начало периода позже его конца — поменяйте даты местами")
    user = _get_user_or_404(db, user_id)
    content = user_report_pdf.build(
        db, user, admin, is_system=is_system_username(user.username), date_from=date_from, date_to=date_to
    )
    stamp = datetime.now(user_report_pdf.MSK).strftime("%Y-%m-%d")
    file_name = f"Активность — {user.full_name} — {stamp}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"user-activity-{stamp}.pdf\"; filename*=UTF-8''{urllib.parse.quote(file_name)}"
            ),
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.patch("/{user_id}", response_model=UserOut)
def patch_user(
    user_id: uuid.UUID,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> User:
    user = _get_user_or_404(db, user_id)
    if payload.password:
        _ensure_password_changeable(user)
    demotes_admin = (
        payload.role is not None
        and payload.role != UserRole.ADMIN
        and user.role == UserRole.ADMIN.value
    )
    if demotes_admin:
        if user.id == admin.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Нельзя снять роль администратора с самого себя",
            )
        if is_last_active_admin(db, user):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Это последний активный администратор — сначала назначьте другого",
            )
    return update_user(db, user, payload, admin)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_user(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> Response:
    if user_id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Нельзя удалить самого себя",
        )
    user = _get_user_or_404(db, user_id)
    if is_last_active_admin(db, user):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Это последний активный администратор — сначала назначьте другого",
        )
    delete_user(db, user, admin)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{user_id}/password", response_model=UserOut)
def change_user_password(
    user_id: uuid.UUID,
    payload: UserPasswordChange,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> User:
    """Смена пароля администратором (10.12.2026): пользователь сам пароль не меняет (см.
    `MeUpdate`), а забытый раньше восстанавливался только удалением и созданием заново.
    Системному администратору — нельзя, см. `is_system_username`."""

    user = _get_user_or_404(db, user_id)
    _ensure_password_changeable(user)
    return update_user(db, user, UserUpdate(password=payload.password), admin)


@router.post("/{user_id}/block", response_model=UserOut)
def block_user(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> User:
    if user_id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Нельзя заблокировать самого себя",
        )
    user = _get_user_or_404(db, user_id)
    return set_user_active(db, user, is_active=False, actor=admin)


@router.post("/{user_id}/unblock", response_model=UserOut)
def unblock_user(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> User:
    user = _get_user_or_404(db, user_id)
    return set_user_active(db, user, is_active=True, actor=admin)


@router.get("/{user_id}/avatar")
def get_user_avatar(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> Response:
    """Аватар любого пользователя — для списка пользователей и подписей «кто поставил».
    Доступен всем вошедшим: аватар — публичное лицо в системе, а не личные данные."""

    user = _get_user_or_404(db, user_id)
    if not user.avatar:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Аватар не загружен")
    return Response(
        content=user.avatar,
        media_type=user.avatar_content_type or "application/octet-stream",
        headers={"Cache-Control": "private, max-age=3600"},
    )
