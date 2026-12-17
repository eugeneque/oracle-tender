"""«Рынок ПУ»: ПП 890 Инкотекса по модели Меркурия в обозначении (17.12.2026, раздел 220).

Аналитик 17.12.2026: «Меркурий 204, 208, 234, 238, 150, 350 соответствуют ПП РФ 890 — на все эти ПУ», «Меркурий 230 —
не соответствуют». Аналитик отметила типы кнопкой «ПП 890 всех модификаций → Все соответствуют», но под 75755-19
(Меркурий 204/208/234/238) поверители записали и Меркурий 230/231/236 — у каждого своя модификация, и кнопка дала им
«да». Теперь решение по типу не ложится на модификации чужих моделей (`rules.modification_outside_type`), а ПП 890
написаний Инкотекса решает модель в обозначении (`rules.apply_incotex_smart`).

Миграция снимает с модификаций чужих моделей у типов Инкотекса ручное «да», поставленное решением по типу (примечание
`TYPE_NOTE` — только оно; ручное решение по самой модификации не трогается), и выставляет правило по написаниям.

Revision ID: 0163_incotex_smart_by_model
Revises: 0162_model_name_interface
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0163_incotex_smart_by_model"
down_revision: Union[str, None] = "0162_model_name_interface"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TYPE_NOTE = "Решение аналитика для всех модификаций типа"  # reason в `dictionary.set_type_smart`


def upgrade() -> None:
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        return
    from app.services import meter_market_rules as rules

    rows = conn.execute(
        sa.text(
            "SELECT m.id, m.name, t.notation FROM meter_market_modifications m "
            "JOIN meter_market_types t ON t.id = m.type_id JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id "
            "WHERE f.name ILIKE :f AND m.smart_890_source = 'manual' AND m.smart_890_note = :n"
        ),
        {"f": rules.INCOTEX_LIKE, "n": TYPE_NOTE},
    ).all()
    foreign = [mod_id for mod_id, name, notation in rows if rules.modification_outside_type(name, notation)]
    if foreign:
        conn.execute(
            sa.text(
                "UPDATE meter_market_modifications SET smart_890 = NULL, smart_890_source = NULL, smart_890_note = NULL, "
                "smart_890_at = NULL, updated_at = now() WHERE id = ANY(:ids)"
            ),
            {"ids": foreign},
        )
        conn.execute(
            sa.text(
                "DELETE FROM meter_market_modification_attribute_reviews "
                "WHERE modification_id = ANY(:ids) AND field_name = 'smart_890' AND source = 'manual'"
            ),
            {"ids": foreign},
        )
    rules.apply_incotex_smart(conn)


def downgrade() -> None:
    pass
