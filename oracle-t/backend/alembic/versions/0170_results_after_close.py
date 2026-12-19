"""Итоги закупки после «завершена»: договор без поставщика, наблюдение до итогов (19.12.2026, раздел 231).

Вопросы Bitrix24 по сделке 2092 (закупка 32616651940): протокол № 1577 от 10.12 и договор от 16.12
в СОВУ не попали.

* Наблюдение останавливалось, как только статус закупки становился «завершена», — по 223-ФЗ это
  бывает раньше итогового протокола. Теперь закрытая закупка остаётся под наблюдением, пока не
  известен итог (итоговый протокол, договор) или не прошло 60 дней после срока подачи
  (`tender_monitor_service.awaiting_results`) — у закупок с номером ЕИС: их итоги приходят из
  открытых данных. Миграция включает обратно автоматическое наблюдение, остановленное так за
  последние 60 дней, если итога нет и человек его не выключал;
  в слепок ставится `results_pending`: при смене источника карточки протоколы и договоры, которых
  Bitrix24 ещё не получал, сообщаются событиями, а не молча запоминаются.
* Договор 223-ФЗ в открытых данных ЕИС — без поставщика, и проверка победителя отбрасывала его
  целиком. Теперь договор хранится и без победителя: цена, состояние, срок исполнения и откуда
  взят победитель — новые колонки `tender_winners`.

Revision ID: 0170_results_after_close
Revises: 0169_requirement_triage
Create Date: 2026-12-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0170_results_after_close"
down_revision: Union[str, None] = "0169_requirement_triage"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tender_winners", sa.Column("winner_source", sa.String(20), nullable=True))
    op.add_column("tender_winners", sa.Column("contract_price", sa.Numeric(18, 2), nullable=True))
    op.add_column("tender_winners", sa.Column("contract_status", sa.String(60), nullable=True))
    op.add_column("tender_winners", sa.Column("execution_end", sa.Date(), nullable=True))
    # Прежние записи: победитель был только с поставщиком из договора или из протокола.
    op.execute(
        "update tender_winners set winner_source = source, "
        "contract_price = case when source = 'contract' then winner_price end "
        "where winner_name is not null"
    )
    # Наблюдение, остановленное на «завершена» раньше итогов: автоматическое, за последние
    # 60 дней после срока подачи, без итогового протокола и договора, не выключенное человеком.
    op.execute(
        """
        update tender_monitors m
           set enabled = true,
               snapshot = coalesce(m.snapshot, '{}'::jsonb) || '{"results_pending": true}'::jsonb
          from tenders t
         where t.id = m.tender_id
           and not m.enabled
           and m.auto
           and t.status = 'completed'
           and t.application_end > now() - interval '60 days'
           and length(regexp_replace(coalesce(t.registry_number, t.external_id, ''), '\\D', '', 'g')) in (11, 19)
           and not exists (
               select 1 from tender_protocol_results r
                where r.tender_id = coalesce(t.analysis_tender_id, t.id)
                  and r.payload -> 'lots' @> '[{"final": true}]'::jsonb)
           and not exists (
               select 1 from tender_winners w
                where w.tender_id = coalesce(t.analysis_tender_id, t.id)
                  and (w.winner_name is not null or w.contract_number is not null))
           and coalesce(m.snapshot -> 'card_contracts', '{}'::jsonb) = '{}'::jsonb
           and not exists (
               select 1 from logs l where l.action = 'disable_monitoring:' || t.external_id)
        """
    )


def downgrade() -> None:
    for column in ("execution_end", "contract_status", "contract_price", "winner_source"):
        op.drop_column("tender_winners", column)
