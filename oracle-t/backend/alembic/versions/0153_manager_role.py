"""Роль «Менеджер»: проверка его ответов, просмотры закупок, автор разбора (15.12.2026, раздел 197).

Менеджер помогает тендерному специалисту: разбирает закупки ИИ и отвечает на заключение. Его
ответ модели сразу не уходит — его проверяет администратор (принять, поправить, отклонить или
ответить сам). Для этого у ответа появляются поля проверки.

Вкладка «Информация» карточки показывает, кто работал с закупкой: версии разбора с автором
(`ai_profile_scores.calculated_by_id` — задачи `background_jobs` чистятся ночью и автора не
сохраняют), просмотры (`tender_views`) и действия из `user_actions` — им нужен индекс по
закупке: раньше их читали только по пользователю.

Revision ID: 0153_manager_role
Revises: 0152_tender_document_checks
Create Date: 2026-12-15
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0153_manager_role"
down_revision: Union[str, None] = "0152_tender_document_checks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "ai_score_feedback",
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("ai_score_feedback", sa.Column("review_outcome", sa.String(20), nullable=True))
    op.add_column(
        "ai_score_feedback",
        sa.Column(
            "reviewed_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "ai_score_feedback", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("ai_score_feedback", sa.Column("review_note", sa.Text(), nullable=True))
    op.add_column("ai_score_feedback", sa.Column("original_text", sa.Text(), nullable=True))
    op.add_column(
        "ai_score_feedback",
        sa.Column(
            "replaced_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ai_score_feedback.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    # Очередь «На проверке» и счётчик в меню читаются часто, а ответов менеджеров — доля.
    op.create_index(
        "ix_ai_score_feedback_needs_review",
        "ai_score_feedback",
        ["created_at"],
        postgresql_where=sa.text("needs_review"),
    )

    op.add_column(
        "ai_profile_scores",
        sa.Column(
            "calculated_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    op.create_table(
        "tender_views",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "tender_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "viewed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_tender_views_tender_viewed", "tender_views", ["tender_id", "viewed_at"])
    op.create_index(
        "ix_tender_views_user_tender", "tender_views", ["user_id", "tender_id", "viewed_at"]
    )

    op.create_index(
        "ix_user_actions_tender_created",
        "user_actions",
        ["tender_id", "created_at"],
        postgresql_where=sa.text("tender_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_user_actions_tender_created", table_name="user_actions")
    op.drop_index("ix_tender_views_user_tender", table_name="tender_views")
    op.drop_index("ix_tender_views_tender_viewed", table_name="tender_views")
    op.drop_table("tender_views")
    op.drop_column("ai_profile_scores", "calculated_by_id")
    op.drop_index("ix_ai_score_feedback_needs_review", table_name="ai_score_feedback")
    for column in (
        "replaced_by_id",
        "original_text",
        "review_note",
        "reviewed_at",
        "reviewed_by_id",
        "review_outcome",
        "needs_review",
    ):
        op.drop_column("ai_score_feedback", column)
