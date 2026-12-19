"""«Или аналог»: старое пояснение матрицы «документация не говорит» (19.12.2026, раздел 231).

С 03.12.2026 (раздел 152) «или аналог» рядом с моделью — эквивалент допущен, и строка Bitrix24
передаёт `equivalent_allowed = Да`. Но пояснение вердикта по эталону ТЗ хранится в матрице и
меняется только при её пересчёте, а завершённые закупки не пересчитываются: в пакете сделки 2092
от 17.12 в одной строке стояли «эквивалент допущен» и «допустим ли эквивалент, документация не
говорит — проверить». Здесь пояснение правится там, где в формулировке самого требования прямо
сказано «или аналог/эквивалент» (`tz_reference.EQUIVALENT_ALLOWED_RE`): текст и уверенность — как
у правила `compliance_service` для допущенного эквивалента. Вердикт («частично») не меняется.

Revision ID: 0171_or_analog_explanation
Revises: 0170_results_after_close
Create Date: 2026-12-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0171_or_analog_explanation"
down_revision: Union[str, None] = "0170_results_after_close"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = "допустим ли эквивалент, документация не говорит — проверить"
NEW = "эквивалент допускается — соответствие эталону доказать по паспорту прибора"


def upgrade() -> None:
    from app.services.tz_reference import EQUIVALENT_ALLOWED_RE

    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "select e.id, e.explanation, r.text, r.normalized_text from compliance_matrix_entries e "
            "join requirements r on r.id = e.requirement_id where e.explanation like :old"
        ),
        {"old": f"%{OLD}%"},
    ).all()
    ids = [
        row.id
        for row in rows
        if EQUIVALENT_ALLOWED_RE.search(row.text or "") or EQUIVALENT_ALLOWED_RE.search(row.normalized_text or "")
    ]
    for start in range(0, len(ids), 1000):
        bind.execute(
            sa.text(
                "update compliance_matrix_entries set explanation = left(replace(explanation, :old, :new), 300), "
                "confidence = 0.7 where id = any(:ids)"
            ),
            {"old": OLD, "new": NEW, "ids": ids[start : start + 1000]},
        )


def downgrade() -> None:
    pass
