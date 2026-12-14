"""«Рынок ПУ»: чьё значение — пользователя или автоматики (08.12.2026, раздел 165).

Правило заказчика: действие пользователя выше автоматического. Автоматическая разметка (ИИ-разметка,
«Расшифровать заново», «Пересвести», ночная разметка, пересчёт по «Расшифровке кодов» и правилам) трогает
только то, чего пользователь не касался. Раньше защищалась лишь пометка «вручную» (`source = 'manual'`), и
мимо неё проходили:

- данные из Excel аналитика: у модификаций, заведённых импортом, нет записи о происхождении поля, — значит,
  поставил не ИИ и не скрипт, а человек;
- значения, которые пользователь принял в «Предпросмотре исправлений» или подтвердил в карточке прибора: у
  них остаётся пометка «ИИ», но решение уже человеческое (видно по журналу правок, раздел 160);
- ПП 890 модификации «вручную» по правилам аналитика: пометка лежит в `smart_890_source`, а предпросмотр
  смотрел только таблицу проверок характеристик.

Пользователь отдаёт значение автоматике обратно, только очистив его сам (последняя его правка поля —
пустое значение, например «вернуть решение ИИ» у ПП 890).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

# Источники, которые означают «поставил человек».
USER_SOURCES = frozenset({"manual", "import"})
# Поля модификации, у которых есть происхождение в таблице проверок характеристик.
MOD_FIELDS = ("phase", "design", "interface", "mpi_years", "smart_890")
# Правка всей модификации («создал модификацию») — защищает все её поля.
_WHOLE = "*"


def empty(value: Any) -> bool:
    return value is None or value in ("", "nd", "н/д")


@dataclass
class Touched:
    """Поля, решение по которым последним принял пользователь (по журналу правок)."""

    mods: dict[int, set[str]] = field(default_factory=dict)
    variants: dict[int, set[str]] = field(default_factory=dict)

    def mod(self, modification_id: int | None, name: str) -> bool:
        fields = self.mods.get(modification_id or 0, ())
        return name in fields or _WHOLE in fields

    def variant(self, variant_id: int | None, name: str) -> bool:
        return name in self.variants.get(variant_id or 0, ())


def _field_of(key: str) -> tuple[str, bool]:
    """Ключ журнала → (поле, решение пользователя «оставить за мной»).

    «interface:confirm» — подтвердил предложение ИИ, «interface:reject» — отклонил: в обоих случаях дальше
    решает он, а не автоматика (отклонённое не должно молча вернуться следующей ночью)."""

    name, _, action = key.partition(":")
    return name, bool(action)


def touched(db: Session | Connection, type_ids: Iterable[int] | None = None) -> Touched:
    """Журнал правок → поля, которые пользователь оставил за собой. Порядок важен: решает последняя правка."""

    where, params = "TRUE", {}
    if type_ids is not None:
        where, params = "type_id = ANY(:t)", {"t": list(type_ids)}
    result = Touched()
    rows = db.execute(
        text(f"SELECT action, modification_id, variant_id, changes FROM meter_market_edits WHERE {where} ORDER BY id"),
        params,
    ).all()
    for action, modification_id, variant_id, changes in rows:
        if variant_id is not None:
            target = result.variants.setdefault(variant_id, set())
        elif modification_id is not None:
            target = result.mods.setdefault(modification_id, set())
            if action == "modification_create":
                target.add(_WHOLE)
        else:
            continue  # тип, «Расшифровка кодов» — не значения написаний и модификаций
        for key, change in (changes or {}).items():
            name, decision = _field_of(key)
            after = change.get("after") if isinstance(change, dict) else None
            if decision or not empty(after):
                target.add(name)
            else:
                target.discard(name)  # очистил сам — отдал автоматике
    return result


def own_code_entries(db: Session | Connection, type_ids: Iterable[int]) -> dict[int, frozenset[str]]:
    """Коды «Расшифровки кодов», которые аналитик внесла или поправила сама (по журналу правок), — нормализованные.

    14.12.2026 (раздел 190): у CE208 «Расшифровка кодов» не отмечена проверенной, и расхождение кода с модификацией
    шло «На согласование» (раздел 158) — даже по записи, которую аналитик только что внесла: «вношу изменения в
    СЕ208, но они не подтягиваются к приборам». Проверка нужна записям, заведённым по описаниям типа скриптом;
    свою запись аналитик уже проверила. Код записи — из изменения «code» или из контекста журнала (с 14.12); у
    старых правок одного значения — по совпадению значения с нынешней записью типа."""

    from app.services.meter_market_code_decoder import normalize

    ids = list(type_ids)
    if not ids:
        return {}
    meanings: dict[tuple[int, str], set[str]] = {}
    for type_id, code, meaning in db.execute(
        text("SELECT type_id, code, meaning FROM meter_market_code_entries WHERE type_id = ANY(:t)"), {"t": ids}
    ).all():
        meanings.setdefault((type_id, meaning.strip()), set()).add(code)
    result: dict[int, set[str]] = {}
    for type_id, changes, context in db.execute(
        text("SELECT type_id, changes, context FROM meter_market_edits "
             "WHERE action IN ('code_entry_add', 'code_entry_edit') AND type_id = ANY(:t) ORDER BY id"),
        {"t": ids},
    ).all():
        found: set[str] = set()
        code = ((changes or {}).get("code") or {}).get("after") or (context or {}).get("code")
        if code:
            found.add(code)
        else:
            meaning = ((changes or {}).get("meaning") or {}).get("after")
            found |= meanings.get((type_id, (meaning or "").strip()), set())
        result.setdefault(type_id, set()).update(normalize(c.strip()) for c in found)
    return {type_id: frozenset(codes) for type_id, codes in result.items()}


def touched_one(db: Session | Connection, *, modification_id: int | None = None, variant_id: int | None = None,
                name: str) -> bool:
    """То же для одного места — на момент решения по предложению (пользователь мог тронуть его после запуска)."""

    column, value = ("variant_id", variant_id) if variant_id is not None else ("modification_id", modification_id)
    rows = db.execute(
        text(f"SELECT action, modification_id, variant_id, changes FROM meter_market_edits WHERE {column} = :v ORDER BY id"),
        {"v": value},
    ).all()
    owned = False
    for action, _mod, _var, changes in rows:
        if action == "modification_create" and variant_id is None:
            owned = True
            continue
        for key, change in (changes or {}).items():
            field_name, decision = _field_of(key)
            if field_name != name:
                continue
            after = change.get("after") if isinstance(change, dict) else None
            owned = decision or not empty(after)
    return owned


def mod_field_owned(mod: dict[str, Any], name: str, marks: Touched | None) -> bool:
    """Значение модификации принадлежит пользователю: `mod` — строка слепка с `review` по полям."""

    if marks is not None and marks.mod(mod.get("id"), name):
        return True
    review = (mod.get("review") or {}).get(name) or {}
    source = review.get("source")
    if name == "smart_890":
        source = mod.get("smart_890_source") or source
    if source in USER_SOURCES:
        return True
    # Происхождения нет, а значение есть — модификация из Excel аналитика (до учёта источников).
    return source is None and not empty(mod.get(name))


def variant_field_owned(variant: dict[str, Any], name: str, marks: Touched | None) -> bool:
    if marks is not None and marks.variant(variant.get("id"), name):
        return True
    source_column = {"modification": "mapped_by", "smart_890": "smart_890_source", "interface": "interface_source"}.get(name)
    return bool(source_column and variant.get(source_column) in USER_SOURCES)
