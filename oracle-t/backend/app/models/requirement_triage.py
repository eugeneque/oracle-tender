"""Решение специалиста по требованию, которое ИИ не распознал или не определил (17.12.2026, раздел 228).

Созвон 17.12 (Холодов): вкладка «Требования» — не полный перечень, а список того, что разбор не
распознал (требование ни к одному параметру «Параметров для ПУ» не отнесено) или не определил
(у всех производителей «нет данных»). Специалист разбирает его по очереди, и решение должно
пригодиться дальше — «дообучение». Решение одно из трёх:

* `parameter` — отнести к параметру: модель получит подсказку параметра и его поля карточки;
* `meets_all` — типовое требование, которому отвечает любой прибор: исправления ячеек
  (`compliance_review_service`) с причиной «неверно понято требование» — прецеденты для всех;
* `not_product` — не о приборе (работы, участник, поставка): требование уходит из матрицы.

Снимок формулировки хранится, как у исправлений ячеек: повторный анализ пересоздаёт требования,
а похожие требования других закупок получают то же решение при извлечении
(`requirement_triage_service.Learned`).
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, SmallInteger, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TriageDecision(str, enum.Enum):
    PARAMETER = "parameter"
    MEETS_ALL = "meets_all"
    NOT_PRODUCT = "not_product"


class RequirementTriage(Base):
    __tablename__ = "requirement_triage"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tender_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requirements.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    # Номер параметра «Параметров для ПУ» — у `parameter`.
    parameter_no: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    # Вид требования — у `not_product`: service / participant / supply.
    kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    requirement_text: Mapped[str] = mapped_column(Text, nullable=False)
    requirement_key: Mapped[str] = mapped_column(Text, nullable=False)
    # Новое решение по тому же требованию гасит прежнее.
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true", index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
