"""Исключения общих профилей: тепловые узлы и пункты, счётчики посетителей (16.12.2026).

Замечание тендерного специалиста 16.12.2026: в списке оказались «Оказание услуг по
обслуживанию приборов учета тепловых узлов и чистке каналов … расходомеров тепловых узлов»,
«… обслуживанию приборов учета ИТП для нужд АУ «МФЦ …»» и «Счетчик подсчета посетителей
iFLow …». Их пропускали широкие слова «прибор* учет*» и «счетчик*», а исключения «тепла» и
«теплов* энерги*» в таких названиях не встречаются. Слова дописываются к имеющимся
исключениям (правки администратора не затираются): тепловые — профилям, где уже есть
«тепла», про людей — где есть «медицин*» (рабочие группы). Отметки закупок с этими словами
в названии сбрасываются — их пересчитывает проход при старте (`relevance_service.backfill`).
Сбрасываются и отметки закупок с «ё»: отбор с этого дня считает её буквой «е».

Revision ID: 0156_heat_point_exclusions
Revises: 0155_mir_function_counts
Create Date: 2026-12-16
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0156_heat_point_exclusions"
down_revision: Union[str, None] = "0155_mir_function_counts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Копия `search_profile_data.HEAT_POINT_EXCLUSIONS`/`PEOPLE_COUNTER_EXCLUSIONS` на 16.12.2026:
# миграция не должна меняться вместе с кодом.
_HEAT = ["теплов* узл*", "теплов* пункт*", "итп"]
_PEOPLE = ["посетител*", "пассажир*"]
_GROUPS = ((_HEAT, "тепла"), (_PEOPLE, "медицин*"))


def _reset_marks() -> None:
    op.execute(
        "UPDATE tenders SET passed_relevance_filter = NULL, matched_profile_id = NULL "
        "WHERE title ~* '(тепловы\\w*\\s+(узл|пункт)|(^|[^[:alnum:]])итп([^[:alnum:]]|$)"
        "|посетител|пассажир)'"
    )
    # Отбор теперь считает «ё» буквой «е» (`relevance_service.tokenize`): названия с «ё»
    # («Поставка электросчётчиков …») раньше не совпадали с ключами «электросчетчик*».
    op.execute(
        "UPDATE tenders SET passed_relevance_filter = NULL, matched_profile_id = NULL "
        "WHERE title ~* 'ё' OR customer_name ~* 'ё' OR procurement_method ~* 'ё'"
    )
    op.execute("UPDATE relevance_profiles SET matched_at = NULL")


def upgrade() -> None:
    bind = op.get_bind()
    for words, marker in _GROUPS:
        for word in words:
            bind.execute(
                sa.text(
                    """
                    UPDATE relevance_profiles
                    SET exclusion_keywords = exclusion_keywords || to_jsonb(CAST(:w AS text)),
                        rules_version = rules_version + 1
                    WHERE is_default
                      AND exclusion_keywords @> jsonb_build_array(CAST(:m AS text))
                      AND NOT (exclusion_keywords @> jsonb_build_array(CAST(:w AS text)))
                    """
                ),
                {"w": word, "m": marker},
            )
    _reset_marks()


def downgrade() -> None:
    bind = op.get_bind()
    for words, _marker in _GROUPS:
        for word in words:
            bind.execute(
                sa.text(
                    """
                    UPDATE relevance_profiles
                    SET exclusion_keywords = exclusion_keywords - CAST(:w AS text),
                        rules_version = rules_version + 1
                    WHERE is_default AND exclusion_keywords @> jsonb_build_array(CAST(:w AS text))
                    """
                ),
                {"w": word},
            )
    _reset_marks()
