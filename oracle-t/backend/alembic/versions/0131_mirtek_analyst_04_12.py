"""«Рынок ПУ»: замечания аналитика по МИРТЕК 04.12.2026 («комментарии 04.12.26.docx», раздел 155).

1. ПП 890 по написанию МИРТЕК — ответ аналитика 23.11, подтверждённый 04.12: нужны и Pn, и D, но
   отклоняются только явные случаи (полное обозначение без P или D); неполное — «соответствует»; нет только D
   у локализованного прибора с большим числом поверок — ошибка поверителя, «соответствует»; написание без
   типа корпуса («Без модификации») — тоже неполное, «соответствует».
2. Коды аналитика в «Расшифровку кодов» всех типов МИРТЕК: 2400/2 и 2400/3 — ZigBee, 2400/6 — Bluetooth,
   G/5 — NB-IoT. Таблица каналов — у всех четырёх типов МИРТЕК (у 32-РУ её не было, и написание без кода
   интерфейса брало интерфейс модификации вместо «н/д»).
3. Поверки под чужим ГРСИ переносятся под номер СИ из обозначения вместе с модификацией: МИРТЕК — по типу,
   названному в обозначении («МИРТЕК-32-РУ-D37-2-…» под 12-РУ), остальные производители — по модели из
   «Обозначения» своих типов («ЛЕ-3 …» под ЛЕ-2).

Повторный запуск безопасен; ручные решения не перезаписываются.

Revision ID: 0131_mirtek_analyst_04_12
Revises: 0130_requeue_source_mismatch
Create Date: 2026-12-04
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0131_mirtek_analyst_04_12"
down_revision: Union[str, None] = "0130_requeue_source_mismatch"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_types")).scalar():
        from app.services import meter_market_interface as interface_rules
        from app.services import meter_market_rules as rules

        rules.apply_foreign_types(conn)
        rules.apply_mirtek_body_mods(conn)  # перенесённые под 12-РУ — к модификациям корпусов
        interface_rules.apply_mirtek_codes(conn)
        interface_rules.apply_mirtek_analyst_codes(conn)
        interface_rules.apply_interface_codes(conn)  # и исполнение/тип ПУ по справочнику своего типа
        rules.apply_mirtek_protocol(conn)


def downgrade() -> None:
    pass
