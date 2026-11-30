"""«Рынок ПУ»: структурированный ручной справочник расшифровки обозначений (30.11.2026).

Свободный `code_notes` не позволяет аналитику точно задать значение каждой буквы или составного
кода конкретного типа СИ. Таблица хранит пары «код — значение»; ИИ-разметка ставит их выше
описания типа, а старые текстовые заметки остаются резервом для ещё не перенесённых типов.

Revision ID: 0122_code_dictionary
Revises: 0121_customer_inn
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0122_code_dictionary"
down_revision: Union[str, None] = "0121_customer_inn"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "meter_market_code_entries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("type_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=100), nullable=False),
        sa.Column("meaning", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["type_id"], ["meter_market_types.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("type_id", "code", name="uq_meter_market_code_entries_type_code"),
    )
    op.create_index(
        "ix_meter_market_code_entries_type_id",
        "meter_market_code_entries",
        ["type_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_meter_market_code_entries_type_id", table_name="meter_market_code_entries")
    op.drop_table("meter_market_code_entries")
