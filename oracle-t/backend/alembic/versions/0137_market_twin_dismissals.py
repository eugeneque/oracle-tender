"""«Рынок ПУ»: расхождения у одинаковых обозначений — отметка «так и должно быть» (08.12.2026, раздел 166).

Очередь «Расхождения» (`meter_market_twins`) собирает написания одного типа, которые совпадают с точностью до
пробелов, скобок, точек, косых черт и кириллицы/латиницы, но получают в отчёте разные интерфейс, исполнение,
тип ПУ или ПП 890. Если аналитик решила, что разница настоящая, группа скрывается — до тех пор, пока значения в
ней не изменятся (`signature` — отпечаток значений на момент решения).

Revision ID: 0137_market_twin_dismissals
Revises: 0136_codebook_bare_numbers
Create Date: 2026-12-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0137_market_twin_dismissals"
down_revision: Union[str, None] = "0136_codebook_bare_numbers"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "meter_market_twin_dismissals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("type_id", sa.Integer(), sa.ForeignKey("meter_market_types.id", ondelete="CASCADE"), nullable=False),
        sa.Column("twin_key", sa.String(500), nullable=False),
        sa.Column("signature", sa.String(64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("type_id", "twin_key", name="uq_meter_market_twin_dismissals_key"),
    )


def downgrade() -> None:
    op.drop_table("meter_market_twin_dismissals")
