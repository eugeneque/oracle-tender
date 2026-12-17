"""Учебные процедуры площадок — не закупки (17.12.2026, раздел 226).

Сбербанк-АСТ отдаёт в общей выдаче «!!!-- Тест. Заявки не подавать --!!!» с датой размещения
29.09.2030. На боевом их 13; из-за них «Аналитика» строила график за 12 месяцев до сентября
2030. Сбор их больше не сохраняет (`tender_service.is_platform_test`), здесь удаляются уже
собранные — только те, к которым пользователи ничего не привязали (сделка Bitrix24, избранное,
отслеживание, разбор).

Revision ID: 0167_drop_platform_test_notices
Revises: 0166_compliance_verdict_cache
Create Date: 2026-12-17
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0167_drop_platform_test_notices"
down_revision: Union[str, None] = "0166_compliance_verdict_cache"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        r"""
        DELETE FROM tenders t
        WHERE t.title ~* '\mтест\w*\M.*(заявки\s+не\s+подавать|не\s+подавать\s+заявки)'
          AND NOT EXISTS (SELECT 1 FROM bitrix_deal_links b WHERE b.tender_id = t.id)
          AND NOT EXISTS (SELECT 1 FROM tender_bookmarks k WHERE k.tender_id = t.id)
          AND NOT EXISTS (SELECT 1 FROM tender_monitors m WHERE m.tender_id = t.id)
          AND NOT EXISTS (SELECT 1 FROM requirements r WHERE r.tender_id = t.id)
        """
    )


def downgrade() -> None:
    # Удалённые учебные процедуры не восстанавливаются: их снова принесёт только площадка,
    # а сбор их больше не сохраняет.
    pass
