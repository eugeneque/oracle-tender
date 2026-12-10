import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.core.config import get_settings
from app.models.user import UserRole


def is_system_username(username: str) -> bool:
    """Системный администратор — учётная запись, которую система создаёт сама при первом
    запуске (`BOOTSTRAP_ADMIN_USERNAME` в `.env`). Его пароль живёт в `.env` и сбрасывается
    `reset_admin.py`; из интерфейса его не меняют (10.12.2026), чтобы `.env` и база не
    разошлись и доступ «последней надежды» не потерялся."""

    return username == get_settings().bootstrap_admin_username


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=150)
    password: str = Field(min_length=8, max_length=255)
    full_name: str = Field(min_length=1, max_length=255)
    role: UserRole = UserRole.USER


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    role: UserRole | None = None
    password: str | None = Field(default=None, min_length=8, max_length=255)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    full_name: str
    role: UserRole
    is_active: bool
    # Когда загружен аватар; `None` — аватара нет. Сами байты в ответ не входят: их отдаёт
    # `GET /users/{id}/avatar`, а эта метка нужна интерфейсу, чтобы перечитать картинку.
    avatar_updated_at: datetime | None = None
    last_seen_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_system(self) -> bool:
        return is_system_username(self.username)


class UserPasswordChange(BaseModel):
    """Новый пароль пользователя, который задаёт администратор (10.12.2026)."""

    password: str = Field(min_length=8, max_length=255)


class MeOut(UserOut):
    # Личный выбор модели ИИ; `None` — действует системная по умолчанию.
    ai_provider: str | None = None


class MeUpdate(BaseModel):
    """Что пользователь меняет у себя сам (замечание 17.09.2026): только имя. Логин и
    пароль сознательно не здесь — их меняет администратор в разделе «Пользователи»."""

    full_name: str = Field(min_length=1, max_length=255)


# ── Активность пользователя (10.12.2026, раздел 181) ─────────────────────────────────────


class UserActionOut(BaseModel):
    id: int
    created_at: datetime
    action: str
    label: str
    kind: str
    kind_label: str
    tender_id: uuid.UUID | None = None
    tender_title: str | None = None
    details: str | None = None


class UserActionsPage(BaseModel):
    total: int
    items: list[UserActionOut]


class ContributionDay(BaseModel):
    date: str
    count: int


class Contributions(BaseModel):
    days: list[ContributionDay]
    year_total: int
    month_total: int
    prev_month_total: int


class BusiestWeekday(BaseModel):
    # 0 — понедельник.
    weekday: int
    count: int


class AiArea(BaseModel):
    label: str
    calls: int
    tokens: int


class AiStats(BaseModel):
    month_calls: int
    month_tokens: int
    prev_month_calls: int
    prev_month_tokens: int
    total_calls: int
    areas: list[AiArea]


class WorkArea(BaseModel):
    key: str
    label: str
    available: bool
    total: int
    month: int
    last_at: datetime | None = None


class UserStats(BaseModel):
    last_seen_at: datetime | None = None
    contributions: Contributions
    busiest_weekday: BusiestWeekday | None = None
    longest_streak: int
    active_days: int
    ai: AiStats
    work: list[WorkArea]


class ActivityHeatmap(BaseModel):
    days: int
    # 7 строк (пн…вс) × 24 часа, по Москве.
    cells: list[list[int]]
    total: int
    previous_total: int
    active_users: int

