"""Номер лота у закупок одной процедуры на площадке (10.12.2026).

Тендерплан отдаёт каждый лот процедуры не из ЕИС отдельной закупкой с общим номером процедуры
(«RAD260047485» — шесть разных трансформаторов РусГидро на ЭТП РАД), номера лота в его API нет.
В списке и Excel шесть строк с одним номером выглядели дублями, а канал «Все» склеивал их по
номеру в одну строку — пять лотов пропадали из вида.

`tenders.lot_no` — порядковый номер записи среди записей той же площадки с тем же номером
(по `external_id`, у Тендерплана это ObjectId — порядок появления лотов); у единственной
записи — NULL. Показывается как «RAD260047485 (2)». Новые лоты нумерует
`tender_service._renumber_lots`, здесь — уже собранные.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0146_tender_lot_numbers"
down_revision: Union[str, None] = "0145_org_form_twins_verification"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tenders", sa.Column("lot_no", sa.SmallInteger(), nullable=True))
    op.execute(
        """
        UPDATE tenders t SET lot_no = lots.n
        FROM (
            SELECT id,
                   row_number() OVER (PARTITION BY source_id, registry_number ORDER BY external_id, id) AS n,
                   count(*) OVER (PARTITION BY source_id, registry_number) AS total
            FROM tenders
            WHERE registry_number IS NOT NULL
        ) lots
        WHERE lots.id = t.id AND lots.total > 1
        """
    )


def downgrade() -> None:
    op.drop_column("tenders", "lot_no")
