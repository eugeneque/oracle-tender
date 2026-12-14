"""«Рынок ПУ»: интерфейс НАРТИС-Р1/Р3 — только по коду в написании (14.12.2026, раздел 189).

Замечание аналитика: у «НАРТИС-Р1-С-1010-230-100-ZB» в отчёте «RS, ZigBee, Bluetooth», а должно быть «ZigBee» —
«в расшифровке верно, но подтягивает лишние интерфейсы». Запись справочника «(все модификации) — во всех
модификациях присутствуют RS-485 и Bluetooth» (сноска 2 описания типа) добавлялась к каждому расшифрованному
написанию. С этой версии разбор (`meter_market_code_decoder.interface_hits`) её не добавляет: интерфейс
написания — только закодированный в нём.

Без этого добавка «…-RS-BT» читалось бы как «RS»: кода «BT» в описании типа нет, так пишут поверители.
Миграция заводит запись «BT — Bluetooth» в «Расшифровку кодов» типов, где есть «(все модификации)» с Bluetooth,
а своей записи «BT» нет (у ЛЕ-2 «Bt» — съёмная батарея, поэтому не всем подряд). Затем интерфейс написаний
этих типов пересчитывается (решения аналитика и принятые им значения пересчёт не трогает, раздел 165).

Revision ID: 0148_nartis_r_interfaces
Revises: 0147_user_actions_relevance
Create Date: 2026-12-14
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0148_nartis_r_interfaces"
down_revision: Union[str, None] = "0147_user_actions_relevance"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BT_MEANING = "Радиоинтерфейс Bluetooth (так пишут поверители; отдельного кода в описании типа нет)"


def upgrade() -> None:
    conn = op.get_bind()
    type_ids = [
        r[0]
        for r in conn.execute(
            sa.text(
                "SELECT DISTINCT e.type_id FROM meter_market_code_entries e "
                "WHERE e.code ~* '^\\(\\s*все\\s+(модификации|исполнения)' AND e.meaning ~* 'bluetooth' "
                "AND NOT EXISTS (SELECT 1 FROM meter_market_code_entries b WHERE b.type_id = e.type_id AND upper(b.code) = 'BT')"
            )
        )
    ]
    for type_id in type_ids:
        conn.execute(
            sa.text("INSERT INTO meter_market_code_entries (type_id, code, meaning) VALUES (:t, 'BT', :m)"),
            {"t": type_id, "m": BT_MEANING},
        )
    # Пересчёт — всем типам с «(все модификации)» или номером модификации интерфейса «1–9» (разбор «ZB2»).
    affected = [
        r[0]
        for r in conn.execute(
            sa.text(
                "SELECT DISTINCT type_id FROM meter_market_code_entries "
                "WHERE code ~* '^\\(\\s*все\\s+(модификации|исполнения)' OR code ~ '^\\d\\s*[–—-]\\s*\\d$'"
            )
        )
    ]
    if affected and conn.execute(sa.text("SELECT count(*) FROM meter_market_variants")).scalar():
        from app.services import meter_market_interface as interface_rules

        interface_rules.apply_interface_codes(conn, affected)


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM meter_market_code_entries WHERE code = 'BT' AND meaning = :m"), {"m": BT_MEANING}
    )
