"""Сверка комплекта документов закупки с площадкой (15.12.2026, раздел 194).

У закупки 32616702045 (Тендерплан → ЕИС, 223-ФЗ) вкладка «Документы» была пуста, хотя в ЕИС лежит
«ТО АИИС КУЭ.rar». Перечень файлов не получался, а интерфейс писал «Документов нет — приложите файл».
Теперь причина показывается, а комплект документов повторно сверяется с площадкой: недокачанные
файлы докачиваются, новые (изменения, новая редакция ТЗ) дописываются. Таблица хранит, когда сверка
была последний раз и чем кончилась, — чтобы не ходить на площадку при каждом открытии карточки.

Revision ID: 0152_tender_document_checks
Revises: 0151_swappable_modules
Create Date: 2026-12-15
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0152_tender_document_checks"
down_revision: Union[str, None] = "0151_swappable_modules"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tender_document_checks",
        sa.Column(
            "tender_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenders.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("tender_document_checks")
