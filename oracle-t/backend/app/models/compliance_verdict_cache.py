"""Память ответов модели матрицы соответствия (17.12.2026, раздел 225 ARCHITECTURE.md).

Одна строка — ответ модели на одно требование для одного производителя при одних и тех же
входных данных: ключ — отпечаток всего, что видит модель (`compliance_verdict_cache.cache_key`):
системный промпт, модель, полная карточка производителя, формулировка требования, позиция,
исправления специалистов. Изменилось что угодно из этого — ключ другой, модель спрашивается
заново. Разбор — `services/compliance_verdict_cache.py`.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ComplianceVerdictCache(Base):
    __tablename__ = "compliance_verdict_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    manufacturer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("manufacturers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # `RequirementVerdict` без номера: status, source, explanation, confidence.
    verdict: Mapped[dict] = mapped_column(JSONB, nullable=False)
    hits: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
