"""«Рынок ПУ»: номер кода без скобок в написании — тот же код справочника (08.12.2026, раздел 164).

Коллега: «230В 5(80)А IQOG(2)LM1-С» (ФОБОС 1) показывал «Шкафное» и «GSM, NB-Fi» без mod — поверитель
написал «LM1» вместо «LM(1)», справочник кода «M(n)» не узнавал, и интерфейс с исполнением брались из
модификации. Теперь `meter_market_code_decoder` запасным ходом читает «M1» как «M(1)», «G2» как «G(2)».
Пересчёт интерфейса и исполнения по справочнику — тот же, что ночью после загрузки; ручные решения
не трогаются. Повторный запуск ничего не меняет.

Revision ID: 0136_codebook_bare_numbers
Revises: 0135_market_proposals
Create Date: 2026-12-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0136_codebook_bare_numbers"
down_revision: Union[str, None] = "0135_market_proposals"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_code_entries")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn)


def downgrade() -> None:
    pass  # данные: пересчёт по справочнику, откатывать нечего
