"""ИНН заказчика с rusprofile.ru: итоги поиска по наименованию и месту (01.12.2026).

В карточке 44-ФЗ на ЕИС реквизита «ИНН» нет вовсе — только наименование, адрес и контакты, —
поэтому у всех закупок 44-ФЗ ИНН заказчика оставался пустым даже после разбора. Его ищем на
rusprofile.ru по наименованию и подтверждаем индексом/регионом (раздел 143 ARCHITECTURE.md).
Таблица хранит итог по заказчику: один заказчик — десятки закупок, а сайт — чужой.

Revision ID: 0125_customer_inn_lookups
Revises: 0124_full_code_dictionary
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0125_customer_inn_lookups"
down_revision: Union[str, None] = "0124_full_code_dictionary"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "customer_inn_lookups",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("lookup_key", sa.String(length=700), nullable=False, unique=True),
        sa.Column("customer_name", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("inn", sa.String(length=12), nullable=True),
        sa.Column("card_id", sa.String(length=20), nullable=True),
        sa.Column("candidates", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("customer_inn_lookups")
