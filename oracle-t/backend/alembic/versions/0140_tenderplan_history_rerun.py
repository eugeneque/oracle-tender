"""История Тендерплана — заново, поиском по условиям ключей (09.12.2026, раздел 171).

0139 собирала историю выдачей «по ключам» аккаунта. На живом API выяснилось, что Тендерплан заполнил эту
выдачу задним числом только с 10.03.2026 (ключи созданы 30.09): история «проходила» без ошибок, отметка
`history_from` ставилась, а январь–февраль в базу так и не попадали — в Excel начало года пустое. Теперь
история идёт поиском (актуальные + архив) по условиям тех же ключей. Отметка сбрасывается, чтобы ближайший
опрос прошёл период заново; уже собранные закупки не трогаются — повторно они просто обновятся.

Revision ID: 0140_tenderplan_history_rerun
Revises: 0139_source_history_from
Create Date: 2026-12-09
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0140_tenderplan_history_rerun"
down_revision: Union[str, None] = "0139_source_history_from"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE sources SET history_from = NULL WHERE type = 'tenderplan'")


def downgrade() -> None:
    # Отметку не восстановить — и не нужно: без неё опрос просто пройдёт историю ещё раз.
    pass
