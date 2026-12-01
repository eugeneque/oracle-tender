"""«Рынок ПУ»: исполнение и тип ПУ написаний — по справочнику расшифровки кодов (01.12.2026, раздел 145).

Пользователь: исполнение — часть того, что расшифровывается в условном обозначении, значит и его, как
интерфейс (раздел 144), надо брать из справочника «Расшифровка кодов», а не из модификации. Колонки у
написания: `design`/`phase` (пусто — справочник не определил, отчёт берёт модификацию) и пояснение, по
каким кодам решено. Значения заполняются тем же пересчётом, что интерфейс.

Revision ID: 0127_codebook_design_phase
Revises: 0126_codebook_interfaces
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0127_codebook_design_phase"
down_revision: Union[str, None] = "0126_codebook_interfaces"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("meter_market_variants", sa.Column("design", sa.String(10), nullable=True))
    op.add_column("meter_market_variants", sa.Column("design_note", sa.Text(), nullable=True))
    op.add_column("meter_market_variants", sa.Column("phase", sa.String(10), nullable=True))
    op.add_column("meter_market_variants", sa.Column("phase_note", sa.Text(), nullable=True))
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_code_decoder as decoder

        decoder.apply_attributes(conn)


def downgrade() -> None:
    for column in ("phase_note", "phase", "design_note", "design"):
        op.drop_column("meter_market_variants", column)
