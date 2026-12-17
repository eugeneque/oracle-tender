"""ИИ-отбор: когда модель не смогла ответить по закупке (17.12.2026).

Пачка ИИ-отбора берёт самые свежие непроверенные закупки и останавливается после трёх сбоев подряд. Закупка,
по которой модель не ответила, оставалась непроверенной и в следующий раз снова шла первой: при temperature=0
модель отвечала той же негодной формой, и пачка снова останавливалась на ней же. На боевом с 12.12.2026
проверялось 4–46 закупок в день вместо 600–1200, очередь выросла до 12 тыс. Время сбоя уводит закупку в конец
очереди на несколько часов (`ai_relevance_service.RETRY_AFTER`), «не проверено» при этом не меняется.

Revision ID: 0164_ai_relevance_failed_at
Revises: 0163_incotex_smart_by_model
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0164_ai_relevance_failed_at"
down_revision: Union[str, None] = "0163_incotex_smart_by_model"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tenders", sa.Column("ai_relevance_failed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("tenders", "ai_relevance_failed_at")
