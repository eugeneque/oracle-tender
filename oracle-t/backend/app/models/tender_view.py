"""Просмотр закупки (15.12.2026, раздел 197 ARCHITECTURE.md): счётчик «глаз» на вкладке
«Информация» и кто смотрел.

Просмотром считается карточка, открытая не меньше 20 секунд (засекает интерфейс): пролистывание
списка стрелками открывает десятки карточек на мгновение, и такой счётчик ничего бы не значил.
Повторный просмотр того же человека в пределах `tender_view_service.REPEAT_WINDOW` не считается.
Пишется по записи, у которой хранится разбор (`tender_twins.subject`), — у двойников один счётчик.
"""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TenderView(Base):
    __tablename__ = "tender_views"
    __table_args__ = (
        Index("ix_tender_views_tender_viewed", "tender_id", "viewed_at"),
        Index("ix_tender_views_user_tender", "user_id", "tender_id", "viewed_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tender_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenders.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    viewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
