"""«Рынок ПУ»: код интерфейса внутри названия модели — часть названия (17.12.2026, раздел 218).

«СЭБ-1ТМ.04» (84811-22) раскладывался на «СЭБ» + «1ТМ» + «04», и «04» находился в «Расшифровке кодов» как код модуля
«04 — Коммуникатор 3G»: окно «Отметить расшифровку проверенной» предлагало заменить RS модификации на GSM. Теперь
внутри названия модели из обозначения типа коды интерфейса не читаются (`code_decoder._inside_model_name`). Миграция
пересчитывает интерфейс, исполнение и тип ПУ написаний по «Расшифровке кодов», как 0158–0161; решения аналитика по
написаниям пересчёт не трогает (раздел 165).

Revision ID: 0162_model_name_interface
Revises: 0161_seb_feature_columns
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0162_model_name_interface"
down_revision: Union[str, None] = "0161_seb_feature_columns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn, None)


def downgrade() -> None:
    pass
