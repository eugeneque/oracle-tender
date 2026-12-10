import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class UserAction(Base):
    """Действие пользователя в системе (10.12.2026, раздел 181 ARCHITECTURE.md): лента «Последние
    действия», сетка активности и тепловая карта на «Пользователях».

    Отдельно от журнала `logs`: журнал чистится через 180 дней (раздел 5.9 ТЗ), а сетка активности
    — за год; и в журнале каждое обращение к API, а здесь — только то, что человек сделал руками
    (правила — `user_activity_rules`). Подпись не хранится — только ключ `action`."""

    __tablename__ = "user_actions"
    __table_args__ = (Index("ix_user_actions_user_created", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # Закупка, к которой относится действие, — для названия в ленте; без внешнего ключа: действие
    # остаётся в истории и после удаления закупки.
    tender_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
