"""«Рынок ПУ»: «признак: Есть/Нет» в «Расшифровке кодов» читается по ответу (17.12.2026, раздел 214).

Замечание аналитика по 84811-22 СЭБ-1ТМ.04: у исполнения «…; внешнее питание RS-485: Нет; радиомодем: Нет» стояло
«интерфейс: RS, RF» — из значения брались названия каналов, а «Нет» после двоеточия не читалось. Так же у ещё восьми
типов НЗиФ и ТЕ (СЭБ-1ТМ.04Т/.05, ПСЧ-4ТМ.06/.07, СЭТ-4ТМ.03МК, ТЕ1000/2000/3000): 109 из 217 таких записей
справочника получали лишние каналы. Миграция пересчитывает интерфейс, исполнение и тип ПУ написаний по «Расшифровке
кодов» тем же порядком, что ночью после загрузки; решения аналитика по написаниям пересчёт не трогает (раздел 165).

Revision ID: 0159_codebook_stated_features
Revises: 0158_codebook_placeholders
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0159_codebook_stated_features"
down_revision: Union[str, None] = "0158_codebook_placeholders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn, None)


def downgrade() -> None:
    pass
