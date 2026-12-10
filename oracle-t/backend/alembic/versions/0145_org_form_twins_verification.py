"""Дубли с разной формой собственности; поверка без поставки — не наша (10.12.2026, раздел 184).

Замечания руководителя тендерного отдела (≈13.11.2026), сверка 10.12.2026:

- Дубли «Запрос ТКП на счётчик электрической энергии» Рязанской НПК: у Тендерплана заказчик
  «АКЦИОНЕРНОЕ ОБЩЕСТВО "РЯЗАНСКАЯ НЕФТЕПЕРЕРАБАТЫВАЮЩАЯ КОМПАНИЯ"», у ТЭК-Торга —
  «АО "Рязанская нефтеперерабатывающая компания"». Ключ перепубликации (раздел 90, хранится с
  0141) сравнивал заказчика побуквенно, и две записи одной закупки в «Всех» не сводились.
  SQL-функция `fold_org_name` сокращает форму собственности до свёртки; триггер
  `tenders_derived_keys` берёт заказчика через неё, ключи записей без номера ЕИС пересчитываются.
  Перечень форм — тот же, что `tender_service.ORG_FORMS` (сверяет тест).
- Поверка: «закупки только на поверку не берём» — а правило ИИ-отбора ставило им «да» без
  модели. Правило исправлено в коде; здесь — открытые закупки с таким «да», которых человек не
  отмечал: проверка сбрасывается, и ближайший опрос решает их заново новым правилом.

Revision ID: 0145_org_form_twins_verification
Revises: 0144_energomera_spodes
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0145_org_form_twins_verification"
down_revision: Union[str, None] = "0144_energomera_spodes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ORG_FORMS = (
    ("непубличное акционерное общество", "ао"),
    ("публичное акционерное общество", "пао"),
    ("закрытое акционерное общество", "зао"),
    ("открытое акционерное общество", "оао"),
    ("акционерное общество", "ао"),
    ("общество с ограниченной ответственностью", "ооо"),
    ("федеральное государственное унитарное предприятие", "фгуп"),
    ("государственное унитарное предприятие", "гуп"),
    ("муниципальное унитарное предприятие", "муп"),
)


def _fold_org_name_sql() -> str:
    # Пробелы по краям — чтобы форма в начале и в конце строки ловилась тем же шаблоном
    # «не буква/цифра — форма — не буква/цифра».
    expr = r"' ' || regexp_replace(replace(lower(coalesce(value, '')), 'ё', 'е'), '\s+', ' ', 'g') || ' '"
    for full, short in ORG_FORMS:
        expr = rf"regexp_replace({expr}, '([^0-9a-zа-я]){full}([^0-9a-zа-я])', '\1{short}\2', 'g')"
    body = f"regexp_replace({expr}, '[^0-9a-zа-я]+', '', 'g')"
    return (
        "CREATE OR REPLACE FUNCTION fold_org_name(value text) RETURNS text "
        f"LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$ SELECT {body} $$;"
    )


def _derived_keys_function(customer_expr: str) -> str:
    return rf"""
CREATE OR REPLACE FUNCTION tenders_derived_keys() RETURNS trigger AS $$
DECLARE
    folded_title text := regexp_replace(replace(lower(coalesce(NEW.title, '')), 'ё', 'е'), '[^0-9a-zа-я]+', '', 'g');
    folded_customer text := {customer_expr};
BEGIN
    IF coalesce(NEW.registry_number, '') !~ '^(\d{{19}}|3\d{{10}})$'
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


NEW_CUSTOMER = "fold_org_name(NEW.customer_name)"
OLD_CUSTOMER = r"regexp_replace(replace(lower(coalesce(NEW.customer_name, '')), 'ё', 'е'), '[^0-9a-zа-я]+', '', 'g')"
# Пустой UPDATE прогоняет строки через триггер; у записей с номером ЕИС ключа нет и не будет.
RECOMPUTE = r"UPDATE tenders SET twin_key = NULL WHERE coalesce(registry_number, '') !~ '^(\d{19}|3\d{10})$'"

RECHECK_VERIFICATION = r"""
UPDATE tenders SET ai_relevance_checked_at = NULL
WHERE ai_relevant IS TRUE
  AND relevance_marked_at IS NULL
  AND (application_end IS NULL OR application_end > now())
  AND title ~* 'поверк'
  AND title !~* '(поставк|приобретени|закупк|замен|монтаж|установк|ремонт)'
"""


def upgrade() -> None:
    op.execute(_fold_org_name_sql())
    op.execute(_derived_keys_function(NEW_CUSTOMER))
    op.execute(RECOMPUTE)
    op.execute(RECHECK_VERIFICATION)


def downgrade() -> None:
    op.execute(_derived_keys_function(OLD_CUSTOMER))
    op.execute(RECOMPUTE)
    op.execute("DROP FUNCTION IF EXISTS fold_org_name(text)")
