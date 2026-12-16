import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, LargeBinary, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class UserRole(str, enum.Enum):
    """Роль пользователя. Расширяемый enum (раздел 3, 7 ТЗ) — новые роли (тендерный
    отдел/продажи/руководство) добавляются как новые значения без миграции типа БД,
    так как колонка `role` хранится как обычная строка, а не нативный enum Postgres."""

    ADMIN = "admin"
    USER = "user"
    # Аналитик (29.10.2026): раздел «Аналитика» с отчётом «Рынок ПУ» и правка его справочника,
    # плюс «Тендеры», «Минутки», «Настройки», «Логирование». «Каталог продукции»,
    # «Пользователи», «Моя компания», «Приложения» и «Модели ИИ» ему закрыты — раздел 79
    # ARCHITECTURE.md. «Аналитика» с тех пор только у аналитика и администратора.
    ANALYST = "analyst"
    # Менеджер (15.12.2026, раздел 197 ARCHITECTURE.md): помощник тендерного специалиста. Видит
    # «Тендеры», «Каталог продукции» и «Мою компанию» (два последних — только просмотр) и свою
    # учётную запись. Разбирает закупки ИИ и отвечает на заключение, но ответ уходит модели
    # только после проверки администратором (`ai_feedback_service.accept`). Этапы, отметки
    # «Релевантна/Неактуальна», матрица — только просмотр. Что ему можно менять — список
    # `role_access.MANAGER_WRITES`, остальное сервер отклоняет сам.
    MANAGER = "manager"
    # Тендерный специалист (16.12.2026, раздел 203 ARCHITECTURE.md): в работе — как администратор
    # (тендеры, проверка ответов менеджеров, общие профили отбора, «Каталог продукции», «Моя
    # компания», «Настройки», «Приложения»), но без системных блоков: «Аналитика», «Пользователи»,
    # «Обновление», «Логирование», «Модели ИИ». Проверка «как администратор» — `is_tender_admin`,
    # системные блоки остаются за `deps.require_admin`.
    TENDER_SPECIALIST = "tender_specialist"


# Кто работает с закупками, каталогом и компанией с правами администратора (раздел 203).
TENDER_ADMIN_ROLES = frozenset({UserRole.ADMIN.value, UserRole.TENDER_SPECIALIST.value})


def is_tender_admin(user) -> bool:
    """Администратор или тендерный специалист: всё, кроме системных блоков. Проверки «только
    администратор» в работе с закупками, каталогом, компанией и ответами менеджеров идут через
    неё, а управление системой (пользователи, обновление, логи, модели ИИ) — по `UserRole.ADMIN`."""

    return user is not None and user.role in TENDER_ADMIN_ROLES


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    username: Mapped[str] = mapped_column(String(150), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(50), nullable=False, default=UserRole.USER.value)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Аватар (замечание 17.09.2026) — байтами прямо здесь: картинка уменьшена браузером до
    # 256 px и весит десятки килобайт, а `avatar_updated_at` — признак «аватар есть» и метка
    # для сброса кэша в интерфейсе. Раздача — `GET /users/{id}/avatar`.
    avatar: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    avatar_content_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    avatar_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Персональный выбор модели ИИ (18.09.2026): "yandex" | "deepseek" | "qwen" — см.
    # app/services/ai_provider_service.py. `NULL` — пользователь не выбирал, действует
    # системная модель по умолчанию из `ai_provider_settings`.
    ai_provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Последний заход (10.12.2026): вход или любое обращение с токеном, не чаще раза в 5 минут
    # (`deps.get_current_user`). `NULL` — ни разу не заходил.
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
