"""«Рынок ПУ»: журнал правок аналитика с причинами (раздел 160 ARCHITECTURE.md).

Аналитик заполняет справочник сама. Чтобы ИИ-разметка училась на её решениях, каждая правка уже заполненного
значения пишется в `meter_market_edits`: было/стало, кто поставил прежнее значение и почему, причина правки и
вид ошибки. Таблица только пополняется; данные справочника миграция не меняет.

Revision ID: 0134_market_edit_journal
Revises: 0133_codes_confirmed
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0134_market_edit_journal"
down_revision: Union[str, None] = "0133_codes_confirmed"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "meter_market_edits",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("type_id", sa.Integer(), sa.ForeignKey("meter_market_types.id", ondelete="SET NULL"), nullable=True),
        sa.Column("modification_id", sa.Integer(), nullable=True),
        sa.Column("variant_id", sa.Integer(), nullable=True),
        sa.Column("changes", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("reason_kind", sa.String(20), nullable=True),
        sa.Column("context", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_index("ix_meter_market_edits_created_at", "meter_market_edits", ["created_at"])
    op.create_index("ix_meter_market_edits_type_id", "meter_market_edits", ["type_id"])


def downgrade() -> None:
    op.drop_table("meter_market_edits")
