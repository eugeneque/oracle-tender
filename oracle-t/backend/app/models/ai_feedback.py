"""Ответ тендерного специалиста на заключение ИИ (28.09.2026).

Заключение ИИ — не справка, а позиция, с которой специалист соглашается или спорит. Спор
не должен оставаться устным: замечание сохраняется, уходит модели на пересмотр, и рядом
хранится, каким заключение было до замечания и каким стало после. Без этой пары нельзя ни
проверить, учла ли модель возражение, ни собрать из замечаний материал для правки промптов.

Замечания видят все — это общий архив по закупке, а не личные заметки. С 23.10.2026
несогласие ещё и уходит прецедентом в разбор похожих закупок
(`ai_conclusion_service.precedents_block`).

Ответ менеджера (15.12.2026, раздел 197 ARCHITECTURE.md) модели сразу не передаётся: он ждёт
проверки администратором (`awaiting_review`) на странице «Тендеры → Ответы». Принятый ответ
становится обычным — несогласие идёт на пересмотр и может стать прецедентом; отклонённый или
заменённый ответом администратора остаётся в архиве и в запросы к модели не попадает никогда.
Что модель видит, решает `MODEL_VISIBLE` — список, а не «всё, кроме»: новый статус по умолчанию
модели не виден.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class FeedbackKind(str, enum.Enum):
    AGREE = "agree"
    DISAGREE = "disagree"


class FeedbackStatus(str, enum.Enum):
    # Согласие ничего не пересчитывает — оно просто записано.
    RECORDED = "recorded"
    # Несогласие ждёт пересмотра, пересматривается, учтено или пересмотр не удался.
    PENDING = "pending"
    PROCESSING = "processing"
    APPLIED = "applied"
    ERROR = "error"
    # Ответ менеджера до проверки, отклонённый и заменённый ответом администратора — модели не
    # передаются (раздел 197).
    AWAITING_REVIEW = "awaiting_review"
    REJECTED = "rejected"
    REPLACED = "replaced"


# Несогласия, которые уходят модели в пересчёты этой закупки (`feedback_block`).
MODEL_VISIBLE = (
    FeedbackStatus.PENDING.value,
    FeedbackStatus.PROCESSING.value,
    FeedbackStatus.APPLIED.value,
    FeedbackStatus.ERROR.value,
)


class ReviewOutcome(str, enum.Enum):
    """Решение администратора по ответу менеджера."""

    ACCEPTED = "accepted"
    EDITED = "edited"  # принят с правкой текста; исходный — в `original_text`
    REJECTED = "rejected"
    REPLACED = "replaced"  # администратор ответил сам — `replaced_by_id`


class AiScoreFeedback(Base):
    __tablename__ = "ai_score_feedback"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tender_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Заключение до и после — снимками, а не только ссылками на `ai_profile_scores`: оценки
    # версионируются, но раздел «Ответы специалистов» должен читаться без сборки истории.
    score_before_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_profile_scores.id", ondelete="SET NULL"), nullable=True
    )
    score_after_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_profile_scores.id", ondelete="SET NULL"), nullable=True
    )
    before: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Что модель ответила на замечание: с чем согласилась, что изменила, где осталась при своём.
    ai_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Переносить ли несогласие в разбор похожих закупок прецедентом (23.10.2026, раздел 71
    # ARCHITECTURE.md). Замечание о частностях одной закупки автор выключает.
    share_as_precedent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    # Проверка ответа менеджера (раздел 197). `needs_review` остаётся и после решения: в архиве
    # видно, что ответ писал менеджер и кто его проверил.
    needs_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    review_outcome: Mapped[str | None] = mapped_column(String(20), nullable=True)
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Причина отклонения или пояснение администратора — менеджер видит её в уведомлении.
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Текст менеджера до правки администратором.
    original_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_score_feedback.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
