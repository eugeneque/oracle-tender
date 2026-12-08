"""Профили отбора: у закупки без кода ОКПД2 в режиме «сужение» решают слова (08.12.2026, раздел 167).

Пользователь: личный профиль «трансформаторы» с кодом ОКПД2 и периодом с 01.01.2026 выгружал закупки лишь с
30.09 — код ОКПД2 есть почти только у ЕИС и канала Госплан, а режим `narrow` отбрасывал всё без кода.
Теперь известный код обязан совпасть, а при неизвестном решают слова (`relevance_service.match_profile`).
Затронутым профилям (сужение, есть и слова, и коды) поднимаем `rules_version`, чтобы совпадения
пересчитались по всем закупкам при следующем обращении. Общие профили работают в режиме `either` — их это
не касается.

Revision ID: 0138_profiles_okpd_unknown
Revises: 0137_market_twin_dismissals
Create Date: 2026-12-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0138_profiles_okpd_unknown"
down_revision: Union[str, None] = "0137_market_twin_dismissals"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "UPDATE relevance_profiles SET rules_version = rules_version + 1 "
        "WHERE okpd2_mode = 'narrow' AND coalesce(cardinality(okpd2_codes), 0) > 0 "
        "AND jsonb_array_length(coalesce(keywords, '[]'::jsonb)) > 0"
    ))


def downgrade() -> None:
    pass  # пересчёт совпадений откатывать нечего
