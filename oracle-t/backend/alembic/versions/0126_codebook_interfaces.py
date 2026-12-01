"""«Рынок ПУ»: интерфейс написаний — по справочнику расшифровки кодов (01.12.2026, раздел 144).

Справочник `meter_market_code_entries` заводился, чтобы его данные шли в отчёт и детализацию, а не только
подсказкой ИИ-разметке. Миграция пересчитывает интерфейс всех написаний новым правилом
`apply_interface_codes` (справочник + таблица кодов аналитика) и правит одну запись: у ФОБОС 3 (66754-17)
«нет символа W — счётчик с радиомодемом» без названия канала, а описание типа говорит «по радиоинтерфейсу
NB-Fi» — как у ФОБОС 1. Запись меняется, только если аналитик её ещё не правил.

Revision ID: 0126_codebook_interfaces
Revises: 0125_customer_inn_lookups
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0126_codebook_interfaces"
down_revision: Union[str, None] = "0125_customer_inn_lookups"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FOBOS3_W_OLD = "Модификация без радиомодема (нет символа W — счётчик с радиомодемом)"
FOBOS3_W_NEW = "Модификация без радиомодема (нет символа W — счётчик с радиомодемом NB-Fi)"


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE meter_market_code_entries e SET meaning = :new FROM meter_market_types t "
            "WHERE t.id = e.type_id AND t.mit_number = '66754-17' AND e.code = 'W' AND e.meaning = :old"
        ),
        {"new": FOBOS3_W_NEW, "old": FOBOS3_W_OLD},
    )
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn)
        interface_rules.apply_energomera_interfaces(conn)


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE meter_market_code_entries e SET meaning = :old FROM meter_market_types t "
            "WHERE t.id = e.type_id AND t.mit_number = '66754-17' AND e.code = 'W' AND e.meaning = :new"
        ),
        {"new": FOBOS3_W_NEW, "old": FOBOS3_W_OLD},
    )
