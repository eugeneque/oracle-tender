"""«Рынок ПУ»: предпросмотр исправлений автозаполнения (07.12.2026, раздел 161).

Аналитик заполняет справочник сама, и ИИ-разметка больше не пишет в него напрямую: запуск разметки
(«Разобрать», «Расшифровать заново», пакетная разметка, «Пересчитать разметку») выполняется в отдельной
транзакции, которая откатывается, а разница «было → стало» сохраняется предложениями. Аналитик принимает или
отклоняет их в окне «Предпросмотр исправлений»; отклонение с причиной идёт в журнал правок и в запросы ИИ.

`meter_market_markup_runs` — один запуск (кто, что, когда, итог); `meter_market_proposals` — одно изменение:
поле модификации, новая модификация, привязка написания или поле написания. Данные справочника миграция не
меняет.

Revision ID: 0135_market_proposals
Revises: 0134_market_edit_journal
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0135_market_proposals"
down_revision: Union[str, None] = "0134_market_edit_journal"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "meter_market_markup_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("state", sa.String(12), nullable=False, server_default="running"),
        sa.Column("stats", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_table(
        "meter_market_proposals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("meter_market_markup_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("type_id", sa.Integer(), sa.ForeignKey("meter_market_types.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("new_key", sa.Text(), nullable=True),
        sa.Column("field", sa.String(32), nullable=True),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("old_value", postgresql.JSONB(), nullable=True),
        sa.Column("new_value", postgresql.JSONB(), nullable=True),
        sa.Column("old_source", sa.String(16), nullable=True),
        sa.Column("meta", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("weight", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("reason_kind", sa.String(20), nullable=True),
    )
    op.create_index("ix_meter_market_proposals_run", "meter_market_proposals", ["run_id"])
    op.create_index("ix_meter_market_proposals_pending", "meter_market_proposals", ["type_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_meter_market_proposals_pending", table_name="meter_market_proposals")
    op.drop_index("ix_meter_market_proposals_run", table_name="meter_market_proposals")
    op.drop_table("meter_market_proposals")
    op.drop_table("meter_market_markup_runs")
