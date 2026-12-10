"""СПОДЭС у моделей Энергомеры с «SPDs» в обозначении (10.12.2026, раздел 183).

Замечание тендерного специалиста 12.10.2026 (п.4): «CE210 C10.746.B SPDS» — «СПОДЭС: —», хотя
поддержка есть. Руководства Энергомеры закрыты для роботов, а суффикс «SPDs» в обозначении
исполнения и есть указание производителя на СПОДЭС. Обход сайта теперь пишет это сам
(`designation_facts`), миграция заполняет уже заведённые модели: только пустое поле, ручные,
подтверждённые и прочитанные из документов значения не трогаются.

Revision ID: 0144_energomera_spodes
Revises: 0143_registry_poll_snapshot
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0144_energomera_spodes"
down_revision: Union[str, None] = "0143_registry_poll_snapshot"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

VALUE = "есть (SPDs в обозначении модели)"
_WORD = r"(^|[^0-9A-Za-zА-Яа-яЁё])SPDS($|[^0-9A-Za-zА-Яа-яЁё])"


def upgrade() -> None:
    op.execute(
        f"""
        INSERT INTO product_characteristics
            (product_id, group_name, field_name, value, source, verified_by_user, ai_extracted)
        SELECT p.id, 'Протоколы обмена', 'СПОДЭС', '{VALUE}', 'manufacturer_site', false, false
        FROM products p
        JOIN manufacturers m ON m.id = p.manufacturer_id
        WHERE coalesce(m.brand_name, m.legal_name) ILIKE '%нергомер%'
          AND (p.model_name ~* '{_WORD}' OR coalesce(p.model_code, '') ~* '{_WORD}')
        ON CONFLICT (product_id, group_name, field_name) DO UPDATE
            SET value = EXCLUDED.value, source = EXCLUDED.source, ai_extracted = false,
                confidence = NULL, updated_at = now()
            WHERE coalesce(btrim(product_characteristics.value), '') = ''
        """
    )


def downgrade() -> None:
    op.execute(
        f"DELETE FROM product_characteristics WHERE field_name = 'СПОДЭС' AND value = '{VALUE}' "
        "AND source = 'manufacturer_site' AND NOT verified_by_user"
    )
