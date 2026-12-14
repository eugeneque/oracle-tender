"""«Рынок ПУ»: Энергомера — код модуля связи из «Расшифровки кодов» главнее букв и зашитых правил (14.12.2026, раздел 190).

Замечание аналитика по CE208: «внесла GB04 в расшифровку — она почему-то не сработала», «вношу изменения в СЕ208, но
они не подтягиваются к приборам». Причины:
- разбор брал первую серию кодов интерфейса («OGR1» — RF, GSM) и до кода модуля в конце («GB04») не доходил;
- правило Энергомеры (раздел 128) шло после справочника и перекрывало его: «GB04» → «Bluetooth, GSM», а где оно
  молчало — стирало интерфейс по справочнику (у «…BPL03» в отчёте оставалось «замена брака» из модификации);
- справочник CE208 не отмечен проверенным, и даже свежая запись аналитика уходила «На согласование».

Код теперь решает это сам (`meter_market_interface.decide`); миграция только пересчитывает интерфейс написаний всех
типов Энергомеры. Решения аналитика по написаниям (вручную, принятые в предпросмотре) пересчёт не трогает.

Revision ID: 0149_energomera_module_codes
Revises: 0148_nartis_r_interfaces
Create Date: 2026-12-14
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0149_energomera_module_codes"
down_revision: Union[str, None] = "0148_nartis_r_interfaces"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    type_ids = [
        r[0]
        for r in conn.execute(
            sa.text(
                "SELECT t.id FROM meter_market_types t JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id "
                "WHERE f.name = 'Энергомера'"
            )
        )
    ]
    if type_ids and conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn, type_ids)


def downgrade() -> None:
    pass
