"""«Рынок ПУ»: замечания аналитика 07.12.2026 (раздел 157 ARCHITECTURE.md).

1. Локализация: своя запись ГИСП исполнения главнее общей. «МИРТЕК-32-РУ D37-2 5-100» больше не берёт
   общую запись «МИРТЕК-32-РУ-D37-2» (12.03.2025) — его запись «…(5-100)» появилась 19.05.2025, и 207 поверок
   1 кв. 2025 г. уходят из учтённых. Сохранённая история ГИСП чистится сразу (`gisp.drop_shadowed_records`),
   следующий опрос реестра даст то же самое.
2. ПП 890 у МИРТЕК: обозначение, оборванное на дефисе («…-P2-HKMOQ1V3-», 143 поверки), — неполное, «соответствует».
3. ФОБОС: M(n)/SM(n) «с возможностью установки сменного модуля связи» — «mod» в интерфейсе.
4. Интерфейс в едином написании: «GSM, RS и NB-Fi» и «RS, GSM, NB-Fi» → «RS, GSM, NB-Fi», «+ mod» → «, mod» — у
   модификаций и ручных решений по обозначению (значения по коду и так в этом виде).

Повторный запуск безопасен; ручные решения ПП 890 не перезаписываются.

Revision ID: 0132_market_analyst_07_12
Revises: 0131_mirtek_analyst_04_12
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0132_market_analyst_07_12"
down_revision: Union[str, None] = "0131_mirtek_analyst_04_12"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT count(*) FROM meter_market_types")).scalar():
        return
    from app.services import meter_market_gisp as gisp
    from app.services import meter_market_interface as interface_rules
    from app.services import meter_market_rules as rules
    from app.services.meter_market_normalize import normalize_interface

    gisp.drop_shadowed_records(conn)
    rules.apply_mirtek_protocol(conn)

    for table, where in (
        ("meter_market_modifications", "interface IS NOT NULL"),
        ("meter_market_variants", "interface IS NOT NULL AND interface_source = 'manual'"),
    ):
        for row_id, value in conn.execute(sa.text(f"SELECT id, interface FROM {table} WHERE {where}")).all():
            canonical = normalize_interface(value)
            if canonical and canonical != value:
                conn.execute(sa.text(f"UPDATE {table} SET interface = :i WHERE id = :id"), {"i": canonical[:255], "id": row_id})

    fobos = [r[0] for r in conn.execute(sa.text("SELECT id FROM meter_market_types WHERE notation ILIKE '%ФОБОС%'"))]
    if fobos:
        interface_rules.apply_interface_codes(conn, fobos)


def downgrade() -> None:
    pass
