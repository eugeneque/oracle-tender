"""«Рынок ПУ»: заполнители номера, пара модулей, скобки и каналы под другими названиями в «Расшифровке кодов»
(17.12.2026, разделы 211 и 213).

Проверка разбора по всем производителям (раздел 213) нашла общие места, где написание не читалось или читалось не так:
- «GX — GSM-модем (X — исполнение модема)» (НЕВА, 6 типов), «GSMХ», «IOXX», «X1X2X3X4X5» (РОКИП), «GSх», «Dх» с кириллической
  «х» (Ленэлектро) искались буквально — «RF5PC», «BSPIO22-G3E», «ORF3.D5», «4GR1OS00200» не раскладывались, интерфейс и
  исполнение по коду терялись; у НЕВА СТ4 модуль «BX» читается только после тире («B» в опциях — базовое исполнение);
- «XX/XX — два модуля через «/»» (НЕВА СП: «G3/R4»), буквы в скобках внутри группы (Ротек «OR(GN)S»), кавычки вокруг
  кода (ЭМИС «"ХК"»), номер модуля не указан («F2400» при коде «F2400/n» у Каскада);
- каналы под другими названиями: «EIA 485/232», «сотовый 2G (GPRS)», «3G (UMTS)», «ISM 430/860 МГц», «радио», «PLRF»;
- «Нет модификации» читалось кодами H + E + T.
Там же раздел 211: вторая R у Меркурия («PBR.L2») — RS485.

Миграция пересчитывает интерфейс, исполнение и тип ПУ написаний по «Расшифровке кодов» тем же порядком, что ночью после
загрузки; решения аналитика по написаниям пересчёт не трогает (раздел 165).

Revision ID: 0158_codebook_placeholders
Revises: 0157_proximity_window_rematch
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0158_codebook_placeholders"
down_revision: Union[str, None] = "0157_proximity_window_rematch"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn, None)


def downgrade() -> None:
    pass
