"""«Рынок ПУ»: общие защиты «Расшифровки кодов» для всех производителей (14.12.2026, раздел 191).

После замечаний по НАРТИС-Р1 (раздел 189) и Энергомере (раздел 190) пользователь попросил, чтобы эти проблемы не
появились нигде более. Проверка базы нашла те же классы ошибок у других производителей:
- перечень-примеры в значении кода («Радиоканал (ZigBee, LoRa, NB-IoT, WiFi … и др.)» у Матрицы) давал все
  перечисленные каналы сразу — теперь это общий радиоканал «RF»;
- коды интерфейса после первой серии молча отбрасывались («AD11A.M1.1-FLRs-R»: «M1» — M-Bus, «Rs» терялся) —
  теперь запись аналитика учитывается, прочее идёт на согласование с подсказкой;
- «Gn — …; n — стандарт/технология» (Меркурий) давал «RF» — теперь согласование и подсказка внести «G4 — GSM»;
  точный код главнее семейства и в склеенной группе («B1» — крепление, а не Bluetooth «Bn» у РОТЕК);
- название модели «CE307» раскладывалось на коды C + E + … («RS-232» у всех CE307).

Миграция только пересчитывает интерфейс, исполнение и тип ПУ написаний всех типов по новым правилам. Решения
аналитика по написаниям (вручную, принятые в предпросмотре) пересчёт не трогает (раздел 165).

Revision ID: 0150_codebook_safeguards
Revises: 0149_energomera_module_codes
Create Date: 2026-12-14
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0150_codebook_safeguards"
down_revision: Union[str, None] = "0149_energomera_module_codes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn, None)


def downgrade() -> None:
    pass
