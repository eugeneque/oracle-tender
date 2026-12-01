"""Bitrix24: вернуть в очередь события, отклонённые IDENTITY_EVENT_SCOPE_CONFLICT (01.12.2026, раздел 149).

Портал отклонял пакеты событий многолотовых закупок, сделки которых заведены одиночной карточкой
(`SINGLE`, до лотовых сделок 22.11.2026): события уходили адресованными общей карточке процедуры.
Адресация исправлена (`bitrix_ai_service.linked_record_type`), а ответы 4xx у нас сами не
повторяются (ошибка данных) — эти события возвращаются в очередь, мониторинг отправит их заново.

Revision ID: 0129_requeue_scope_conflict
Revises: 0128_tender_winners
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0129_requeue_scope_conflict"
down_revision: Union[str, None] = "0128_tender_winners"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE tender_events SET delivery = 'pending', error = NULL "
            "WHERE delivery = 'error' AND error LIKE '%IDENTITY_EVENT_SCOPE_CONFLICT%'"
        )
    )


def downgrade() -> None:
    # Возвращать отказ портала незачем: повторная отправка либо пройдёт, либо запишет его снова.
    pass
