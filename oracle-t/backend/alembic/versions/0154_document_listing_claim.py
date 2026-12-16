"""Кто сейчас запрашивает перечень файлов закупки (16.12.2026, раздел 198).

На стенде весь API вставал, когда закупку с медленными файлами открывали несколько раз подряд:
каждое открытие шло к площадке за перечнем файлов и ждало чужую вставку. Теперь перечень
запрашивает один запрос — он ставит `listing_since`, остальные ждут его итога без обращения к
площадке (Госплан отвечает 429 на частые запросы). Пусто — никто не запрашивает: перечень получен
или получить не удалось (`error`). Отметка старше нескольких минут — запрос не дожил до конца,
перечень можно запросить снова.

Revision ID: 0154_document_listing_claim
Revises: 0153_manager_role
Create Date: 2026-12-16
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0154_document_listing_claim"
down_revision: Union[str, None] = "0153_manager_role"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "tender_document_checks", sa.Column("listing_since", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("tender_document_checks", "listing_since")
