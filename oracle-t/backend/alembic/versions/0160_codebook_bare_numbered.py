"""«Рынок ПУ»: код интерфейса «Gn» без номера в обозначении — тот же «Gn» (17.12.2026, раздел 216).

Окно «Отметить расшифровку проверенной» у Меркурия 75755-19 предлагало заменить «GSM» модификации на «RS» у 181
обозначения «…PBR.G» (около 150 тыс. поверок): буква «G» без номера не находилась в справочнике («Gn — радиоинтерфейс
мобильной связи; n — стандарт/технология») и оставалась нерасшифрованной. Теперь она читается как «Gn» — стандарт не
известен, канал не решается кодом, обозначение остаётся с интерфейсом модификации. Миграция пересчитывает интерфейс,
исполнение и тип ПУ написаний по «Расшифровке кодов» тем же порядком, что ночью после загрузки; решения аналитика по
написаниям пересчёт не трогает (раздел 165).

Revision ID: 0160_codebook_bare_numbered
Revises: 0159_codebook_stated_features
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0160_codebook_bare_numbered"
down_revision: Union[str, None] = "0159_codebook_stated_features"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn, None)


def downgrade() -> None:
    pass
