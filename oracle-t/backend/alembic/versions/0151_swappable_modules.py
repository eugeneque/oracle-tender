"""«Рынок ПУ»: сменный модуль, коды с «x», «SPDS», «0PR1» — пересчёт по «Расшифровке кодов» (15.12.2026, раздел 192).

Замечания аналитика 15.12.2026:
- «CE210 C10.746.B SPDS+см.м2GS04» — должно быть «Bluetooth + mod (GSM)», а правка справочника не применялась: тип
  обозначен просто «СЕ», и «CE210» разбирался на C (картоприёмник) + E (Ethernet); код «Bx» (x — антенна) искался
  буквально «BX» и одиночная «B» не находилась; «SPDS» давал PLC по букве P; сменный модуль после «+см.» не читался;
- «мод. СЕ208 C4.846.2.0PR1.QUDVFZ BPL03» — «замена брака», а у «…OPR1…BPL03» — «RF, PLC»: запись аналитика
  «BPL03 — замена брака» не называет канал и молча не применялась (раздел 193); ноль вместо буквы O в «0PR1».
Те же причины нашлись и у других: коды «Gxxy» Милура и «Ax» Ленэлектро не находились ни в одном обозначении.

Код решает это сам (`meter_market_code_decoder`); миграция пересчитывает интерфейс, исполнение и тип ПУ написаний всех
типов. Решения аналитика по написаниям (вручную, принятые в предпросмотре) пересчёт не трогает (раздел 165).

Revision ID: 0151_swappable_modules
Revises: 0150_codebook_safeguards
Create Date: 2026-12-15
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0151_swappable_modules"
down_revision: Union[str, None] = "0150_codebook_safeguards"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn, None)


def downgrade() -> None:
    pass
