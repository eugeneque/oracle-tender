"""Строки последнего опроса реестра допуска и версия правил сопоставления (10.12.2026, раздел 183).

Замечание тендерного специалиста 20.11.2026: «с реестром ПП 719 пока беда». Исправления
сопоставления (13.11 — по корпусу, 17.11 — по хвосту обозначения) меняли код, но не данные:
автоматические записи о допуске пересчитывались только следующим опросом реестра, а он — по
понедельникам ночью или по кнопке. 17.11 исправление выкатили во вторник, 20.11 (пятница)
специалист смотрел карточки со старыми привязками от 11.11 — «вся продукция к одной записи».

- `admission_registry_polls.rows` — разобранные строки выгрузки (несколько сотен у ГИСП по
  нашим ОКПД2, ~250 у Россетей): после обновления правил модели пересопоставляются с ними сразу,
  без сети и без ожидания понедельника.
- `admission_registry_polls.rules_version` — версия правил сопоставления, по которым разложен
  опрос (`registry_polling.MATCH_RULES_VERSION`); расхождение с текущей — сигнал пересчитать.

Revision ID: 0143_registry_poll_snapshot
Revises: 0142_user_actions
Create Date: 2026-12-10
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0143_registry_poll_snapshot"
down_revision: Union[str, None] = "0142_user_actions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("admission_registry_polls", sa.Column("rows", postgresql.JSONB(), nullable=True))
    op.add_column("admission_registry_polls", sa.Column("rules_version", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("admission_registry_polls", "rules_version")
    op.drop_column("admission_registry_polls", "rows")
