"""Источник помнит, с какой даты собраны его закупки (08.12.2026, раздел 171).

Канал «Тендерплан» опрашивается инкрементально: первый опрос — за последние 30 дней, дальше — с прошлого
опроса. Его подключили 30.09, и закупок, размещённых раньше сентября, в базе не было: профиль «с 01.01.2026»
находил только осень. Теперь опрос сам один раз проходит выдачу за период (`list_history`) и запоминает
начало покрытого периода в `history_from` — следующий опрос снова идёт только вперёд. NULL — история ещё
не собиралась (у Тендерплана после обновления это так и есть: догрузка случится на ближайшем опросе).

Revision ID: 0139_source_history_from
Revises: 0138_profiles_okpd_unknown
Create Date: 2026-12-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0139_source_history_from"
down_revision: Union[str, None] = "0138_profiles_okpd_unknown"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("history_from", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("sources", "history_from")
