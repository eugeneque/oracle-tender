"""Память ответов модели матрицы соответствия (17.12.2026, раздел 225).

Матрица — около половины расхода на ИИ: закупка из 158 требований × 16 производителей —
~150 запросов по ~13 тыс. токенов. Отслеживание разбирает закупку заново при каждом
разъяснении (на боевом 821/2026 — три полных прохода за сутки), и модель снова отвечает
на те же требования к тем же карточкам. Ответ при тех же входных данных почти не меняется
(за всё время одно требование к одному производителю получило разные ответы в 11 случаях из
4238), поэтому он запоминается по отпечатку входа и берётся из памяти 30 дней.

Revision ID: 0166_compliance_verdict_cache
Revises: 0165_currency_upper
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0166_compliance_verdict_cache"
down_revision: Union[str, None] = "0165_currency_upper"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "compliance_verdict_cache",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column(
            "manufacturer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("manufacturers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("verdict", postgresql.JSONB(), nullable=False),
        sa.Column("hits", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_compliance_verdict_cache_manufacturer_id", "compliance_verdict_cache", ["manufacturer_id"])
    op.create_index("ix_compliance_verdict_cache_created_at", "compliance_verdict_cache", ["created_at"])


def downgrade() -> None:
    op.drop_table("compliance_verdict_cache")
