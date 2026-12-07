"""«Рынок ПУ»: проверка данных 07.12.2026 (раздел 158 ARCHITECTURE.md) — расшифровка кодов без подтверждения
аналитиком не перекрывает интерфейс модификации; название модели в обозначении — не коды.

1. `meter_market_types.codes_confirmed`. Отмечены типы, по которым аналитик уже разбирал интерфейс по коду:
   МИРТЕК, НАРТИС (у них и так таблица кодов `interface_codes` — она тоже считается проверкой) и ФОБОС
   («Телематические решения», замечания 07.12).
   У остальных расхождение кода с модификацией уходит «На согласование», в отчёте — модификация.
2. Пересчёт интерфейса, исполнения и типа ПУ по справочнику (у Энергомеры — её правила следом, как в ночной
   загрузке): «АТОМ» в «АТОМ 1 R7…» больше не раскладывается на коды A + T + O + M.
3. ПП 890 у МИРТЕК по уточнению аналитика 07.12.2026 (раздел 159): в РПП без P или D — «соответствует»; есть P,
   нет D, поверок с 2023 года больше 100 — «соответствует» и без РПП.

Ручные решения по обозначениям не трогаются. Повторный запуск безопасен.

Revision ID: 0133_codes_confirmed
Revises: 0132_market_analyst_07_12
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0133_codes_confirmed"
down_revision: Union[str, None] = "0132_market_analyst_07_12"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "meter_market_types",
        sa.Column("codes_confirmed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    conn = op.get_bind()
    conn.execute(sa.text(
        "UPDATE meter_market_types t SET codes_confirmed = true "
        "WHERE t.manufacturer_id IN ("
        "  SELECT id FROM meter_market_manufacturers WHERE name IN ('МИРТЕК', 'Завод НАРТИС', 'Телематические Решения', 'Телематические решения'))"
    ))
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn)
        interface_rules.apply_energomera_interfaces(conn)
        from app.services import meter_market_rules as rules

        rules.apply_mirtek_protocol(conn)


def downgrade() -> None:
    op.drop_column("meter_market_types", "codes_confirmed")
