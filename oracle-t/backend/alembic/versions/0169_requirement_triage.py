"""Решения специалиста по нераспознанным требованиям (17.12.2026, раздел 228).

Вкладка «Требования» показывает то, что разбор не распознал (параметр не определён) или не
определил (у всех производителей «нет данных»). Решение специалиста — отнести к параметру,
«соответствуют все», «не о приборе» — хранится снимком формулировки и применяется к похожим
требованиям других закупок при извлечении (`requirement_triage_service`).

Revision ID: 0169_requirement_triage
Revises: 0168_akulov_registry_accuracy
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0169_requirement_triage"
down_revision: Union[str, None] = "0168_akulov_registry_accuracy"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "requirement_triage",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tender_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "requirement_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("requirements.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("parameter_no", sa.SmallInteger(), nullable=True),
        sa.Column("kind", sa.String(20), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("requirement_text", sa.Text(), nullable=False),
        sa.Column("requirement_key", sa.Text(), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_requirement_triage_tender_id", "requirement_triage", ["tender_id"])
    op.create_index("ix_requirement_triage_is_current", "requirement_triage", ["is_current"])


def downgrade() -> None:
    op.drop_table("requirement_triage")
