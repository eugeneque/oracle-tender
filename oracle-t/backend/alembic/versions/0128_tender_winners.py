"""Раздел «Завершённые»: победитель завершённой закупки (01.12.2026, раздел 148).

Пользователь: «Сова должна отслеживать законченные тендеры и показывать, кто в них победил» —
отдельным списком рядом с «Релевантными» и «Неактуальными». Таблица `tender_outcomes` для этого
не годится: у неё «производитель-победитель» (для истории AI-оценки), а здесь — поставщик, с
которым заключён договор, его ИНН и цена. Строка одна на закупку (у основной записи группы) и
заводится и без победителя: в ней срок следующей проверки, чтобы не опрашивать ЕИС каждый час.

Revision ID: 0128_tender_winners
Revises: 0127_codebook_design_phase
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0128_tender_winners"
down_revision: Union[str, None] = "0127_codebook_design_phase"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tender_winners",
        sa.Column(
            "tender_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenders.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("winner_name", sa.Text(), nullable=True),
        sa.Column("winner_inn", sa.String(12), nullable=True),
        sa.Column("winner_price", sa.Numeric(18, 2), nullable=True),
        sa.Column("is_ours", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("source", sa.String(20), nullable=True),
        sa.Column("contract_number", sa.String(30), nullable=True),
        sa.Column("concluded_on", sa.Date(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("found_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_tender_winners_next_check_at", "tender_winners", ["next_check_at"])


def downgrade() -> None:
    op.drop_index("ix_tender_winners_next_check_at", table_name="tender_winners")
    op.drop_table("tender_winners")
