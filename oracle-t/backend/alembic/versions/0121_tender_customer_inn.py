"""ИНН заказчика в закупке: единое значение для карточки и Bitrix24 (30.11.2026).

До этого реквизит существовал только внутри JSON-карточки ЕИС, поэтому интерфейс его не
показывал, а у коммерческих площадок без карточки ЕИС не было даже места для ручного ввода.

Revision ID: 0121_tender_customer_inn
Revises: 0120_meter_market_device_catalog_27_11
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.services.customer_identity_service import customer_inn_from_card

revision: str = "0121_customer_inn"
down_revision: Union[str, None] = "0120_device_catalog"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tenders", sa.Column("customer_inn", sa.String(length=12), nullable=True))

    connection = op.get_bind()
    rows = connection.execute(sa.text("SELECT tender_id, payload FROM tender_cards")).mappings()
    for row in rows:
        inn = customer_inn_from_card(row["payload"])
        if inn:
            connection.execute(
                sa.text("UPDATE tenders SET customer_inn = :inn WHERE id = :tender_id AND customer_inn IS NULL"),
                {"inn": inn, "tender_id": row["tender_id"]},
            )
    connection.execute(
        sa.text(
            "UPDATE tenders AS twin SET customer_inn = primary_tender.customer_inn "
            "FROM tenders AS primary_tender "
            "WHERE twin.analysis_tender_id = primary_tender.id "
            "AND twin.customer_inn IS NULL AND primary_tender.customer_inn IS NOT NULL"
        )
    )


def downgrade() -> None:
    op.drop_column("tenders", "customer_inn")
