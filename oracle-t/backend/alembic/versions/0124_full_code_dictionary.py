"""«Рынок ПУ»: расшифровки кодов по остальным 98 описаниям типа и МИРТЕК-12-РУ к МИРТЕК (01.12.2026).

Первая попытка заполнить справочник (30.11.2026) разбирала текстовый слой PDF автоматически и дала
мусор: у многих описаний структура обозначения нарисована схемой, текст из неё извлекается вперемешку
(«0 — 2 3 0 В», потерянные токи 5(80)/5(100), обрезанные значения). Поэтому 80 типов переписаны
вручную по изображениям страниц «Структура условного обозначения», ещё 18 (таблицы исполнений РиМ,
СТЭМ-300, СЭБ, ПУЛЬСАР 3 и др.) сверены с PDF выборочно. Перечень сверен со списком аналитика
«Описания типа. Электроэнергия» — все 107 его кодов покрыты. 11 типов из 0123 здесь не повторяются.

Сознательно не заполнено: у SM409 (87581-22) в описании нет структуры обозначения; у МИР С-04/05/07
(61678-15) W в «KNQW» и цифры после S/T в «S2T2Q» в описании не расшифрованы (решение аналитика —
оставить пустыми). G2, G5, P2, Z1B, ZB у МИР записаны по разъяснению аналитика 27.11.2026.

Данные лежат в data/0124_code_dictionary.json (≈3200 пар — в .py было бы нечитаемо). Вставка
ON CONFLICT DO NOTHING: записи, уже заведённые или исправленные аналитиком в интерфейсе, не трогаются.

61891-15 (МИРТЕК-12-РУ) в исходном перечне числился за «Неро Электроникс», но изготовитель по реестру
и по поверкам 2026 — ООО «МИРТЕК»; перенос по решению пользователя, только если такой производитель есть.

Revision ID: 0124_full_code_dictionary
Revises: 0123_preloaded_codes
Create Date: 2026-12-01
"""

import json
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0124_full_code_dictionary"
down_revision: Union[str, None] = "0123_preloaded_codes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DATA = Path(__file__).parent / "data" / "0124_code_dictionary.json"


def _entries() -> dict[str, list[list[str]]]:
    return json.loads(DATA.read_text(encoding="utf-8"))


def upgrade() -> None:
    connection = op.get_bind()
    for mit_number, entries in _entries().items():
        type_id = connection.scalar(sa.text("SELECT id FROM meter_market_types WHERE mit_number = :m"), {"m": mit_number})
        if type_id is None:
            continue
        for code, meaning in entries:
            connection.execute(
                sa.text(
                    "INSERT INTO meter_market_code_entries (type_id, code, meaning) VALUES (:t, :c, :m) "
                    "ON CONFLICT (type_id, code) DO NOTHING"
                ),
                {"t": type_id, "c": code, "m": meaning},
            )
    connection.execute(
        sa.text(
            "UPDATE meter_market_types SET manufacturer_id = mf.id FROM meter_market_manufacturers mf "
            "WHERE meter_market_types.mit_number = '61891-15' AND mf.name = 'МИРТЕК'"
        )
    )


def downgrade() -> None:
    # Удаляем только пары, совпадающие с данными миграции, — правки аналитика остаются.
    # Перенос 61891-15 не откатывается: прежняя привязка к «Неро Электроникс» была ошибкой.
    connection = op.get_bind()
    for mit_number, entries in _entries().items():
        type_id = connection.scalar(sa.text("SELECT id FROM meter_market_types WHERE mit_number = :m"), {"m": mit_number})
        if type_id is None:
            continue
        for code, meaning in entries:
            connection.execute(
                sa.text("DELETE FROM meter_market_code_entries WHERE type_id = :t AND code = :c AND meaning = :m"),
                {"t": type_id, "c": code, "m": meaning},
            )
