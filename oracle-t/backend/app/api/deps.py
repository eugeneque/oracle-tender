import uuid
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.user import User, UserRole
from app.services.user_service import get_user_by_id

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Неверные или отсутствующие учётные данные",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise unauthorized

    user = get_user_by_id(db, user_id)
    if user is None or not user.is_active:
        raise unauthorized
    _touch_last_seen(db, user)
    # Менеджеру можно менять только перечисленное (раздел 197): проверка здесь, а не на
    # роутерах, — её не забыть на новом эндпоинте.
    if user.role == UserRole.MANAGER.value:
        from app.services.role_access import manager_denial

        denial = manager_denial(request.method, request.url.path)
        if denial:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=denial)
    # Тендерному специалисту закрыты системные блоки (раздел 203). Большинство и так за
    # `require_admin`, но «Логирование» открыто на чтение и обычным ролям — закрываем здесь.
    elif user.role == UserRole.TENDER_SPECIALIST.value:
        from app.services.role_access import specialist_denial

        denial = specialist_denial(request.url.path)
        if denial:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=denial)
    return user


# «Последний заход» (10.12.2026): токен живёт 8 часов, и по одному входу не видно, что человек
# работал весь день. Отметка — не чаще раза в 5 минут, отдельным UPDATE с коммитом до работы
# эндпоинта (в сессии ещё ничего нет).
LAST_SEEN_STEP = timedelta(minutes=5)


def _touch_last_seen(db: Session, user: User) -> None:
    now = datetime.now(timezone.utc)
    if user.last_seen_at is not None and now - user.last_seen_at < LAST_SEEN_STEP:
        return
    try:
        db.execute(update(User).where(User.id == user.id).values(last_seen_at=now))
        db.commit()
    except Exception:  # noqa: BLE001 - отметка не должна мешать запросу
        db.rollback()


def require_role(*allowed_roles: UserRole):
    def dependency(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in {role.value for role in allowed_roles}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Недостаточно прав для выполнения действия",
            )
        return current_user

    return dependency


# Управление системой: пользователи, обновление, логирование, модели ИИ и их расход.
require_admin = require_role(UserRole.ADMIN)

# Работа «как администратор» с закупками, каталогом, компанией, настройками отбора и источников,
# приложениями и ответами менеджеров — администратор и тендерный специалист (раздел 203).
require_tender_admin = require_role(UserRole.ADMIN, UserRole.TENDER_SPECIALIST)


# Раздел «Аналитика» (дашборд тендеров и «Рынок ПУ») и правка справочника рынка ПУ — аналитик и
# администратор (29.10.2026): обычному пользователю раздел закрыт.
require_analytics = require_role(UserRole.ADMIN, UserRole.ANALYST)


def deny_analyst_catalog(request: Request, current_user: User = Depends(get_current_user)) -> User:
    """«Каталог продукции» аналитику закрыт. Кроме журнала опросов реестров допуска: его
    читает блок ГИСП/Россетей в «Настройках → Источники», а «Настройки» аналитику открыты."""

    path = request.url.path.removeprefix("/api")
    if current_user.role == UserRole.ANALYST.value and not (
        request.method == "GET" and path.startswith("/catalog/registries")
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Раздел «Каталог продукции» роли «Аналитик» недоступен",
        )
    return current_user


def parse_okpd2(values: list[str] | None) -> list[str]:
    """Префиксы ОКПД2 из query: некорректный код — 422, а не молча пустая выдача."""

    from app.services import okpd2_service

    try:
        return okpd2_service.clean_prefixes(values)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


def resolve_relevance_profiles(db, profile_ids, *, include_defaults: bool = False):
    """Профили для фильтра списка: досчитывает совпадения и собирает площадки каждого.

    Нет профиля — 404 с пояснением: молча отдать «ничего не подошло» значило бы показать
    пустой список вместо объяснения, что профиль удалили.
    """

    from sqlalchemy import select

    profile_ids = list(profile_ids or [])
    if include_defaults:
        # «Общие профили по умолчанию» — то, что раньше было галочкой «Только прошедшие
        # профиль»: действующие общие профили, тем же механизмом, что и выбранные вручную.
        from app.services import relevance_service

        profile_ids = [p.id for p in relevance_service.default_profiles(db)] + profile_ids
    if not profile_ids:
        return []

    from app.models.source import Source
    from app.services import relevance_profile_service
    from app.services.tender_service import ProfileScope

    result = []
    for profile_id in dict.fromkeys(profile_ids):
        profile = relevance_profile_service.prepare_for_filter(db, profile_id)
        if profile is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Профиль релевантности не найден — возможно, его удалили",
            )
        source_ids = None
        if profile.source_keys:
            source_ids = tuple(
                db.scalars(select(Source.id).where(Source.key.in_(profile.source_keys)))
            )
        result.append(ProfileScope(profile_id=profile.id, source_ids=source_ids))
    return result
