"""«Правка закупки» в ленте действий — на деле отметка релевантности (14.12.2026).

Кнопки «Релевантна / Не релевантна» в карточке закупки сохраняли решение общей правкой карточки
(`PATCH /tenders/{id}`), и лента действий с PDF-отчётом показывали их как «Правка закупки» —
коллега спросила, не замечание ли это к ИИ. Фронт теперь идёт в `PATCH /tenders/{id}/relevance`
(«Отметка релевантности»), а старые записи переносятся здесь: общая правка, рядом с которой в
истории карточки тем же человеком записана смена `relevance_status`, — это была кнопка релевантности
(форма классификации это поле не присылает). Действие пишется после ответа, запись истории — внутри
запроса, отсюда окно «история не позже действия и не раньше чем за минуту».

Revision ID: 0147_user_actions_relevance
Revises: 0146_tender_lot_numbers
Create Date: 2026-12-14
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0147_user_actions_relevance"
down_revision: Union[str, None] = "0146_tender_lot_numbers"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE user_actions a SET action = 'tender.relevance'"
            " WHERE a.action = 'tender.edit' AND a.tender_id IS NOT NULL AND EXISTS ("
            "   SELECT 1 FROM tender_history h"
            "   WHERE h.tender_id = a.tender_id AND h.user_id = a.user_id"
            "     AND h.field_name = 'relevance_status'"
            "     AND h.created_at BETWEEN a.created_at - interval '1 minute' AND a.created_at + interval '1 second'"
            " )"
        )
    )


def downgrade() -> None:
    # Обратно не разделить: до миграции обе кнопки писались одним ключом, и это было ошибкой подписи.
    pass
