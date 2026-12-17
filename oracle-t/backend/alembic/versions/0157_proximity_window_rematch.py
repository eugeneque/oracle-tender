"""Пересчёт отбора после исправления окна «(слова)~N» (17.12.2026, раздел 210 ARCHITECTURE.md).

`relevance_service._fits_window` брал для каждого вхождения первого термина ближайшие вхождения
остальных и не находил подходящую комбинацию, когда ближайшее слово стояло по другую сторону.
Исправление только добавляет совпадения, поэтому сбрасываются отметки «не прошла»: их
пересчитывает проход при старте (`relevance_service.backfill`). Совпадения профилей
пересчитываются целиком при следующем открытии списка (`matched_at = NULL`).

Revision ID: 0157_proximity_window_rematch
Revises: 0156_heat_point_exclusions
Create Date: 2026-12-17
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0157_proximity_window_rematch"
down_revision: Union[str, None] = "0156_heat_point_exclusions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "UPDATE tenders SET passed_relevance_filter = NULL, matched_profile_id = NULL "
        "WHERE passed_relevance_filter IS FALSE"
    )
    op.execute("UPDATE relevance_profiles SET matched_at = NULL")


def downgrade() -> None:
    # Данных не меняет — только просит пересчитать; откатывать нечего.
    pass
