"""Код валюты закупок — заглавными (17.12.2026, раздел 222).

Тендерплан отдаёт код валюты строчными («rub», «eur»), и у 35,6 тыс. закупок на боевом валюта была «rub». Код сравнивает
её с «RUB»: НДС по документации не считался («Валюта закупки не RUB», `price_vat_service.vat22`), блок `pricing` не
уходил в Bitrix24, в поле валюты сделки уходило «rub», а в списке вместо «₽» было «rub». Новые записи приводит
`adapters.base.TenderSummary`, миграция — сохранённые. Событий отслеживания это не создаёт: валюта в слепке есть, но
событие даёт только смена цены.

Revision ID: 0165_currency_upper
Revises: 0164_ai_relevance_failed_at
Create Date: 2026-12-17
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0165_currency_upper"
down_revision: Union[str, None] = "0164_ai_relevance_failed_at"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE tenders SET currency = upper(currency) WHERE currency <> upper(currency)")


def downgrade() -> None:
    pass
