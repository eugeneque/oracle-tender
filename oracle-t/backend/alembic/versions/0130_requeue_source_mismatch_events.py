"""Bitrix24: вернуть в очередь события, отклонённые IDENTITY_SOURCE_MISMATCH (02.12.2026, раздел 150).

События, найденные записью-двойником (например, Тендерплан при сделке, заведённой с ЭТП ГПБ),
уходили с `lookup` двойника — с его площадкой и адресом, и портал отвечал «площадка не совпадает»
(сделка 2018: 14 событий 30.11). Теперь пакет адресуется от записи, с которой заведена сделка
(`bitrix_ai_service.deal_owner`), а уже доставленное двойником помечается `duplicate`. Ответы 4xx
сами не повторяются — эти события возвращаются в очередь; отправит их плановый проход наблюдения,
в том числе у закупок с остановленным наблюдением (`tender_monitor_service._send_leftovers`).

Revision ID: 0130_requeue_source_mismatch
Revises: 0129_requeue_scope_conflict
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0130_requeue_source_mismatch"
down_revision: Union[str, None] = "0129_requeue_scope_conflict"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE tender_events SET delivery = 'pending', error = NULL "
            "WHERE delivery = 'error' AND error LIKE '%IDENTITY_SOURCE_MISMATCH%'"
        )
    )


def downgrade() -> None:
    # Возвращать отказ портала незачем: повторная отправка либо пройдёт, либо запишет его снова.
    pass
