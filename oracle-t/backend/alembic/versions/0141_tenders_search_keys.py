"""Хранимые ключи склейки и поиска, индексы для списка (09.12.2026, раздел 175).

Задача — список, воронка, доска и Excel за несколько лет сбора (сотни тысяч закупок) быстрее
секунды. Замер на копии базы ×10 (215 тыс.): восемь типовых запросов не уложились в 25 минут.

- `twin_key` — ключ перепубликации «наименование|заказчик|день» у закупок без номера ЕИС
  (`tender_service._twin_key`, склейка канала «Все»). Вычислялся регулярками в каждом запросе по
  всей таблице: на 215 тыс. один подсчёт — 11 с, из них 8 на ключ.
- `search_text` — строка поиска по полям «Основного» (`tender_service.search_word_condition`):
  наименование, заказчик, ИНН, организатор, способ, номера, ОКПД2, названия регионов заказчика и
  поставки и площадки, «ё» → «е». Хранится, чтобы поиск `ILIKE '%слово%'` шёл по триграммному
  индексу, а не перебором (6–7 с на 215 тыс.). Регион и площадка раньше были отдельными ветками
  OR с подзапросами — из-за них Postgres не мог взять индекс; справочники регионов и площадок
  не переименовываются, поэтому названия можно держать в строке.

Оба поля пишет триггер `tenders_derived_keys` при вставке и правке записи; выражения повторяют
прежние SQL-выражения один в один (сверяет тест `test_stored_keys_match_expressions`).
Расширение `pg_trgm` — доверенное (PG 13+), владелец базы ставит его сам; если поставить не
вышло, миграция не падает — поиск работает как раньше, перебором.

Индексы — под фильтры и сортировку списка: даты размещения и окончания подачи, отметка человека
(её записи всегда участвуют в склейке), регионы (поиск по названию региона), `updated_at`
(досчёт совпадений профилей при каждом открытии списка).

Revision ID: 0141_tenders_search_keys
Revises: 0140_tenderplan_history_rerun
Create Date: 2026-12-09
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0141_tenders_search_keys"
down_revision: Union[str, None] = "0140_tenderplan_history_rerun"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DERIVED_KEYS_FUNCTION = r"""
CREATE OR REPLACE FUNCTION tenders_derived_keys() RETURNS trigger AS $$
DECLARE
    folded_title text := regexp_replace(replace(lower(coalesce(NEW.title, '')), 'ё', 'е'), '[^0-9a-zа-я]+', '', 'g');
    folded_customer text := regexp_replace(replace(lower(coalesce(NEW.customer_name, '')), 'ё', 'е'), '[^0-9a-zа-я]+', '', 'g');
BEGIN
    IF coalesce(NEW.registry_number, '') !~ '^(\d{19}|3\d{10})$'
       AND length(folded_title) > 0 AND length(folded_customer) > 0 THEN
        NEW.twin_key := concat(
            folded_title, '|', folded_customer, '|',
            CAST(coalesce(NEW.publish_date, CAST(NEW.created_at AS date)) AS varchar)
        );
    ELSE
        NEW.twin_key := NULL;
    END IF;
    NEW.search_text := replace(replace(concat_ws(' ',
        NEW.title, NEW.customer_name, NEW.customer_inn, NEW.organizer_name,
        NEW.procurement_method, NEW.external_id, NEW.registry_number, NEW.okpd2_code,
        (SELECT name FROM regions WHERE code = NEW.region_organizer_code),
        (SELECT name FROM regions WHERE code = NEW.region_delivery_code),
        (SELECT name FROM sources WHERE id = NEW.source_id)
    ), 'ё', 'е'), 'Ё', 'Е');
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

TRGM_INDEX = """
DO $$
BEGIN
    BEGIN
        CREATE EXTENSION IF NOT EXISTS pg_trgm;
    EXCEPTION WHEN others THEN
        RAISE NOTICE 'pg_trgm недоступно (%): поиск без индекса', SQLERRM;
    END;
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm') THEN
        CREATE INDEX IF NOT EXISTS ix_tenders_search_text_trgm ON tenders USING gin (search_text gin_trgm_ops);
    END IF;
END
$$;
"""


def upgrade() -> None:
    op.add_column("tenders", sa.Column("twin_key", sa.Text(), nullable=True))
    op.add_column("tenders", sa.Column("search_text", sa.Text(), nullable=True))
    op.execute(DERIVED_KEYS_FUNCTION)
    op.execute(
        "CREATE TRIGGER tenders_derived_keys BEFORE INSERT OR UPDATE ON tenders "
        "FOR EACH ROW EXECUTE FUNCTION tenders_derived_keys()"
    )
    # Заполнение существующих: пустой UPDATE прогоняет каждую строку через триггер
    # (`updated_at` не трогается — его ставит приложение, а не база).
    op.execute("UPDATE tenders SET twin_key = NULL")
    op.create_index(
        "ix_tenders_twin_key", "tenders", ["twin_key"], postgresql_where=sa.text("twin_key IS NOT NULL")
    )
    op.execute(TRGM_INDEX)
    op.create_index("ix_tenders_publish_date", "tenders", ["publish_date"])
    op.create_index("ix_tenders_application_end", "tenders", ["application_end"])
    # Профили отбора досчитывают совпадения при каждом открытии списка — по закупкам,
    # изменённым с прошлого раза (`relevance_profile_service._candidate_rows`); без индекса
    # это полный проход таблицы на каждый из 9 общих профилей (1,7 с на 215 тыс.).
    op.create_index("ix_tenders_updated_at", "tenders", ["updated_at"])
    op.create_index("ix_tenders_region_organizer_code", "tenders", ["region_organizer_code"])
    op.create_index("ix_tenders_region_delivery_code", "tenders", ["region_delivery_code"])
    op.create_index(
        "ix_tenders_relevance_marked_at",
        "tenders",
        ["relevance_marked_at"],
        postgresql_where=sa.text("relevance_marked_at IS NOT NULL"),
    )


def downgrade() -> None:
    for name in (
        "ix_tenders_relevance_marked_at",
        "ix_tenders_region_delivery_code",
        "ix_tenders_region_organizer_code",
        "ix_tenders_updated_at",
        "ix_tenders_application_end",
        "ix_tenders_publish_date",
        "ix_tenders_twin_key",
    ):
        op.drop_index(name, table_name="tenders")
    op.execute("DROP INDEX IF EXISTS ix_tenders_search_text_trgm")
    op.execute("DROP TRIGGER IF EXISTS tenders_derived_keys ON tenders")
    op.execute("DROP FUNCTION IF EXISTS tenders_derived_keys()")
    op.drop_column("tenders", "search_text")
    op.drop_column("tenders", "twin_key")
