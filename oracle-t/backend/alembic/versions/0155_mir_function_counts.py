"""«Рынок ПУ»: исполнение МИР по позиции буквы S, цифры после кодов функций и интерфейса (16.12.2026, раздел 201).

Замечание аналитика по МИР С-07 (61678-15): у «…-G2R-S2T2HQ-G-D», «…-RR-S2T2LQ-D» в отчёте стояла DIN-рейка, а это
шкафные счётчики. «S2T2HQ» — функции (два слаботочных реле S2, два входа ТС T2, H, Q); S как «внутренняя установка на
DIN-рейку» бывает только в дополнительных функциях («…-S2T2LQ-SZ-D»). Группа с цифрами не раскладывалась на коды, и
исполнение бралось из модификации. Теперь разбор читает цифру после кода функции как количество, а код, у которого
исполнение задано в другой позиции, исполнения не даёт (`meter_market_code_decoder.group_role`).

Там же: «…-PZ1F-KNQ-E-D» по коду было «Ethernet» — «Z1» не читался, группа не раскладывалась, и интерфейсом
становилась «E» наружной установки. Цифра после буквы интерфейса — исполнение модуля, раз справочник типа так пишет
(«G2 — GSM (цифра — исполнение модуля)»): теперь «PLC, ZigBee, RF», как в описании типа.

Миграция пересчитывает интерфейс, исполнение и тип ПУ написаний по «Расшифровке кодов»; решения аналитика по
написаниям пересчёт не трогает (раздел 165).

Revision ID: 0155_mir_function_counts
Revises: 0154_document_listing_claim
Create Date: 2026-12-16
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0155_mir_function_counts"
down_revision: Union[str, None] = "0154_document_listing_claim"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn, None)


def downgrade() -> None:
    pass
