"""«Рынок ПУ»: имя модификации и полные обозначения вместо модификаций (08.12.2026, раздел 172 ARCHITECTURE.md).

Замечание аналитика по предпросмотру НАРТИС-И100: «что тут меняется — наименование? с НАРТИС-И100-W112-2 на
НАРТИС-И100-W112-2-A1R1-230-5-100A-ST-RS485-RF2400/1-P1-HKLMOQ1V3-D?». В справочнике типа рядом с записями
аналитика («НАРТИС-И100-W112-2», «-W113-2», «-SP1») оказались «модификации» с именем полного обозначения — с
напряжением и током (2241, 2255–2257 — без комментария и МПИ, пачкой: «Синхронизация с ФГИС» заводит так
испытанные модификации из карточки типа; 1933, 1936 — ИИ 13.11, до проверки имени). Дальше они работали как
настоящие: ИИ видел их образцом («имена пиши так же, как у заведённых») и заводил новые такие же, их токены
отключали проверку имени (`_name_parameters` считал «230», «100A» допустимыми), а перепроверка переводила на
них 1,6 млн поверок с записи аналитика.

Одно правило для всех путей заведения — ИИ-разметки, скрипта по описанию типа, синхронизации с ФГИС:
имя модификации — значимые коды исполнения без тока и напряжения (`parameter_tokens`). Полное обозначение
(`raw_designation_ids`) — не образец для ИИ, не цель привязки и не шаблон `remap_auto`; уборка (`merge_plan`)
в песочнице переводит его написания на запись аналитика — через «Предпросмотр исправлений», а пустую
запись удаляет после принятия (`drop_empty`).

Почему не просто «есть ток в имени»: у ФОБОС аналитик сам называет модификации с током («ФОБОС 1 230В 5(80)А
IQOLM(1)-C» — 24 из 36), у «НАРТИС-Р1» — все три, у «Меркурий 230» 230 — номер модели. Полное обозначение —
это запись с током, когда у типа так названо меньшинство записей, а заводил её не человек.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from typing import Any, Iterable

from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.meter_market_normalize import modification_key

_PARAMETER_MEANING = re.compile(r"^\s*(базовый ток|максимальный ток|номинальн\w* (ток|напряжение)|класс точности)", re.IGNORECASE)
_CURRENT_TOKEN = re.compile(r"^\d+(?:\(\d+\))?[AАaа]$")  # целые амперы: «1.0A» у ЛЕ-3 — класс точности
_VOLTAGE_TOKENS = {"127", "220", "230", "380", "400", "3x230", "3х230", "57,7", "57.7"}
_NUMBER_TOKEN = re.compile(r"^\d+(?:\(\d+\))?$")
_SPLIT = re.compile(r"[\s\-–—]+")
# Доля записей типа с током в имени, начиная с которой это — манера аналитика, а не мусор (ФОБОС, НАРТИС-Р).
CONVENTION_SHARE = 0.5


def _tokens(name: str) -> list[str]:
    return [t for t in _SPLIT.split(name or "") if t]


def _voltage(token: str) -> bool:
    return token.replace("Х", "х").replace("X", "x") in _VOLTAGE_TOKENS


def is_raw_designation(name: str, notation: str | None = None) -> bool:
    """В имени ток («100A», «5(60)A») или напряжение с током следом («…-230-5-80»): так пишут полное обозначение
    прибора, а не модификацию. Токены обозначения типа не в счёт («Меркурий 230»)."""

    allowed = {modification_key(t) for t in _tokens(notation or "")}
    tokens = _tokens(name)
    for index, token in enumerate(tokens):
        if modification_key(token) in allowed:
            continue
        if _CURRENT_TOKEN.match(token):
            return True
        if _voltage(token) and index + 1 < len(tokens) and _NUMBER_TOKEN.match(tokens[index + 1]):
            return True
    return False


def parameter_tokens(
    name: str,
    notation: str | None,
    clean_names: Iterable[str] = (),
    code_entries: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Коды тока, напряжения и класса точности в имени новой модификации — причина её не заводить.

    Допустимы токены обозначения типа и чистых записей справочника (`clean_names` — без полных обозначений:
    иначе одна запись «…-230-5-100A-…» разрешала «230» и «100A» всем следующим). Параметры — по «Расшифровке
    кодов» типа (ток, напряжение, класс точности) и по общему виду тока и напряжения."""

    allowed: set[str] = set()
    for source in [notation or "", *clean_names]:
        allowed |= {modification_key(t) for t in _tokens(source)}
    parameters = {
        modification_key(entry["code"])
        for entry in code_entries or []
        if entry.get("code") and _PARAMETER_MEANING.search(entry.get("meaning") or "")
    }
    found = []
    for token in _tokens(name):
        key = modification_key(token)
        if not key or key in allowed:
            continue
        if key in parameters or _CURRENT_TOKEN.match(token) or _voltage(token):
            found.append(token)
    return found


def _owned_ids(db: Session, mod_ids: list[int]) -> set[int]:
    """Записи, которые завёл или правил человек: «создал модификацию» в журнале правок, значение «вручную» или из
    Excel в проверках характеристик, ПП 890 «вручную». Такие уборка не трогает, даже с током в имени."""

    if not mod_ids:
        return set()
    rows = db.execute(
        text(
            "SELECT id FROM meter_market_modifications WHERE id = ANY(:ids) AND smart_890_source IN ('manual', 'import') "
            "UNION SELECT modification_id FROM meter_market_modification_attribute_reviews "
            "WHERE modification_id = ANY(:ids) AND source IN ('manual', 'import') "
            "UNION SELECT modification_id FROM meter_market_edits WHERE modification_id = ANY(:ids) AND variant_id IS NULL "
            # Новую модификацию аналитик принял в «Предпросмотре» — запись в журнале по имени, без id (раздел 161).
            "UNION SELECT m.id FROM meter_market_modifications m JOIN meter_market_edits e ON e.type_id = m.type_id "
            "AND e.action IN ('proposal_accept', 'proposal_agreed') AND e.user_id IS NOT NULL "
            "AND e.modification_id IS NULL AND e.variant_id IS NULL AND e.changes -> 'name' ->> 'after' = m.name "
            "WHERE m.id = ANY(:ids)"
        ),
        {"ids": mod_ids},
    ).scalars()
    return set(rows)


def raw_designation_ids(db: Session, type_ids: Iterable[int] | None = None) -> set[int]:
    """Полные обозначения вместо модификаций у типов `type_ids` (все — без аргумента)."""

    where, params = "TRUE", {}
    if type_ids is not None:
        where, params = "m.type_id = ANY(:t)", {"t": list(type_ids)}
    rows = db.execute(
        text(f"SELECT m.id, m.type_id, m.name, t.notation FROM meter_market_modifications m "
             f"JOIN meter_market_types t ON t.id = m.type_id WHERE {where}"),
        params,
    ).all()
    by_type: dict[int, list[tuple[int, bool]]] = defaultdict(list)
    for mod_id, type_id, name, notation in rows:
        by_type[type_id].append((mod_id, is_raw_designation(name, notation)))
    candidates = [
        mod_id
        for mods in by_type.values()
        if sum(raw for _, raw in mods) / len(mods) < CONVENTION_SHARE
        for mod_id, raw in mods
        if raw
    ]
    return set(candidates) - _owned_ids(db, candidates)


# Названия каналов связи — не коды обозначения: «НАРТИС-И300 SP31 RF ZigBee» ИИ собрал из расшифровки, в написании
# их нет («…-SN-RF2400/1-RF433/1-…»). Ключи — `modification_key` (регистр, омоглифы, без пунктуации).
_CHANNEL_KEYS = {"rf", "zigbee", "gsm", "rs", "bluetooth", "bt", "plc", "nbiot", "nbfi", "lorawan", "lora", "ethernet",
                 "wifi", "mbus", "lte", "mod", "rs485", "rs232", "can"}
_CHANNEL_PHRASES = re.compile(r"NB[-\s]?IoT|NB[-\s]?Fi|Wi[-\s]?Fi|M[-\s]?Bus|RS[-\s]?485|RS[-\s]?232", re.IGNORECASE)
_SPELLING_SPLIT = re.compile(r"[\s\-–—/.,;()]+")
_AI_COMMENT = ("Заведено ИИ", "Привязка ИИ")


def _name_words(name: str) -> list[str]:
    glued = _CHANNEL_PHRASES.sub(lambda m: re.sub(r"[-\s]", "", m.group(0)), name or "")
    return [w for w in re.split(r"[\s,;]+", glued) if w and w.casefold() != "и"]


def channel_words(name: str) -> list[str]:
    """Слова-названия каналов в имени («RF», «ZigBee», «Bluetooth», «RS»)."""

    return [w for w in _name_words(name) if modification_key(w) in _CHANNEL_KEYS]


def without_channels(name: str) -> str:
    return " ".join(w for w in _name_words(name) if modification_key(w) not in _CHANNEL_KEYS)


def foreign_tokens(name: str, spelling: str, notation: str | None, clean_names: Iterable[str] = ()) -> list[str]:
    """Части имени новой модификации, которых нет ни в написании, ни в обозначении типа и чистых записях
    (09.12.2026, раздел 173). Название канала («RF», «ZigBee») допустимо, только если поверитель так и написал —
    отдельным кодом, а не частью «RF433/1»: модификацию определяют коды корпуса и исполнения, интерфейс —
    свойство написания (раздел 122), и ради другого канала запись не заводится."""

    spelling_key = modification_key(spelling)
    spelling_tokens = {modification_key(t) for t in _SPELLING_SPLIT.split(spelling or "") if t}
    allowed: set[str] = set()
    for source in [notation or "", *clean_names]:
        allowed |= {modification_key(t) for t in _tokens(source) if modification_key(t) not in _CHANNEL_KEYS}
    found = []
    for word in _name_words(name):
        for token in _tokens(word):
            key = modification_key(token)
            if not key:
                continue
            if key in _CHANNEL_KEYS:
                if key not in spelling_tokens:
                    found.append(token)
            elif key not in allowed and key not in spelling_key:
                found.append(token)
    return found


def interface_split_ids(db: Session, type_ids: Iterable[int] | None = None) -> dict[int, int]:
    """Записи, которые ИИ завёл ради другого интерфейса: «НАРТИС-И300 SP31 RF» при записи аналитика
    «НАРТИС-И300 SP31» (13.11.2026, до раздела 173). Признаки: комментарий ИИ («Заведено ИИ…», «Привязка ИИ…»),
    человек её не принимал и не правил, а без названий каналов имя совпадает с другой записью типа — она и
    родитель. {id записи: id родителя}. Записи аналитика с каналами в имени («SP31 RF RS» из Excel) не трогаем."""

    where, params = "TRUE", {}
    if type_ids is not None:
        where, params = "type_id = ANY(:t)", {"t": list(type_ids)}
    rows = db.execute(text(f"SELECT id, type_id, name, coalesce(comment, '') FROM meter_market_modifications WHERE {where}"),
                      params).all()
    by_key: dict[tuple[int, str], int] = {}
    made_by_ai = set()
    for mod_id, type_id, name, comment in rows:
        if comment.startswith(_AI_COMMENT):
            made_by_ai.add(mod_id)
        else:
            by_key.setdefault((type_id, modification_key(name)), mod_id)
    found: dict[int, int] = {}
    for mod_id, type_id, name, _comment in rows:
        if mod_id not in made_by_ai or not channel_words(name):
            continue
        parent = by_key.get((type_id, modification_key(without_channels(name))))
        if parent is not None and parent != mod_id:
            found[mod_id] = parent
    owned = _owned_ids(db, list(found))
    return {mod_id: parent for mod_id, parent in found.items() if mod_id not in owned}


def junk_ids(db: Session, type_ids: Iterable[int] | None = None) -> set[int]:
    """Не модификации: полные обозначения и записи ИИ ради другого интерфейса. Не образец, не цель, не шаблон."""

    type_ids = list(type_ids) if type_ids is not None else None
    return raw_designation_ids(db, type_ids) | set(interface_split_ids(db, type_ids))


def clean_modifications(mods: Iterable[Any], raw_ids: set[int]) -> list[Any]:
    return [mod for mod in mods if mod.id not in raw_ids]


def parent_of(name: str, candidates: Iterable[tuple[int, str]]) -> int | None:
    """Чистая запись, которой полное обозначение продолжает имя: самый длинный ключ-префикс
    («НАРТИС-И100-W112-2-A1R1-…» → «НАРТИС-И100-W112-2», не «…-W112»)."""

    key = modification_key(name)
    best: tuple[int, int] | None = None
    for mod_id, mod_name in candidates:
        mod_key = modification_key(mod_name)
        if mod_key and mod_key != key and key.startswith(mod_key) and (best is None or len(mod_key) > best[1]):
            best = (mod_id, len(mod_key))
    return best[0] if best else None


def merge_plan(db: Session, type_ids: Iterable[int] | None = None) -> list[dict[str, Any]]:
    """Что уборка сделает: полное обозначение или запись ИИ ради интерфейса → запись аналитика, число написаний и
    поверок. `kind`: `raw` — полное обозначение, `interface` — запись ради другого канала связи. Только чтение."""

    type_ids = list(type_ids) if type_ids is not None else None
    splits = interface_split_ids(db, type_ids)
    raw_ids = raw_designation_ids(db, type_ids) | set(splits)
    if not raw_ids:
        return []
    rows = db.execute(
        text(
            "SELECT m.id, m.type_id, m.name, m.design, m.interface, t.mit_number, f.name AS manufacturer, "
            "(SELECT count(*) FROM meter_market_variants v WHERE v.modification_id = m.id) AS variants, "
            "(SELECT coalesce(sum(mv.count), 0) FROM meter_market_variants v JOIN meter_verification_monthly mv "
            " ON mv.variant_id = v.id WHERE v.modification_id = m.id) AS verifications "
            "FROM meter_market_modifications m JOIN meter_market_types t ON t.id = m.type_id "
            "LEFT JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id WHERE m.id = ANY(:ids) ORDER BY f.name, t.mit_number, m.name"
        ),
        {"ids": list(raw_ids)},
    ).mappings().all()
    clean: dict[int, list[tuple[int, str, str, str | None]]] = defaultdict(list)
    for mod_id, type_id, name, design, interface in db.execute(
        text("SELECT id, type_id, name, design, interface FROM meter_market_modifications WHERE type_id = ANY(:t)"),
        {"t": list({r["type_id"] for r in rows})},
    ).all():
        if mod_id not in raw_ids:
            clean[type_id].append((mod_id, name, design, interface))
    plan = []
    for row in rows:
        siblings = clean[row["type_id"]]
        parent_id = splits.get(row["id"]) or parent_of(row["name"], [(m[0], m[1]) for m in siblings])
        parent = next((m for m in siblings if m[0] == parent_id), None)
        plan.append({
            **dict(row),
            "kind": "interface" if row["id"] in splits else "raw",
            "variants": int(row["variants"]),
            "verifications": int(row["verifications"]),
            "parent_id": parent_id,
            "parent_name": parent[1] if parent else None,
            "parent_design": parent[2] if parent else None,
            "parent_interface": parent[3] if parent else None,
        })
    return plan


def merge(db: Session, type_ids: Iterable[int] | None = None) -> dict[str, int]:
    """Уборка в песочнице: написания полного обозначения (кроме размеченных вручную) переходят к записи
    аналитика, интерфейс полного обозначения остаётся у написания (отчёт берёт его раньше модификации), а
    другое исполнение («шкаф» при «DIN» у записи) уводит в «<запись> (шкаф)» — как у скрипта, раздел 172.
    Без чистой записи-родителя ничего не делаем: решит аналитик. Сама пустая запись удаляется при принятии
    (`drop_empty`), а в предпросмотре видна каждая перепривязка со своей причиной."""

    from app.services import meter_market_characteristics as characteristics
    from app.models.meter_market import MeterMarketModification

    stats = {"merged": 0, "merge_variants": 0}
    for item in merge_plan(db, type_ids):
        if item["parent_id"] is None or not item["variants"]:
            continue
        parent = db.get(MeterMarketModification, item["parent_id"])
        target = parent
        if item["design"] not in (None, "", "nd") and parent.design not in (None, "", "nd") and item["design"] != parent.design:
            target = characteristics.design_sibling(db, parent, item["design"], reason=(
                f"«{item['name']}» — полное обозначение, исполнение у него другое, чем у «{parent.name}»"
            ), by="cleanup")
        what = (
            f"«{item['name']}» — запись, которую ИИ завёл только ради другого канала связи; модификацию определяют "
            "корпус и исполнение, а интерфейс берётся из кода в написании"
            if item["kind"] == "interface"
            else f"«{item['name']}» — полное обозначение прибора (с током и напряжением), а не модификация"
        )
        reason = (
            f"{what}: написание переходит к «{target.name}»"
            + (f", интерфейс «{item['interface']}» остаётся у написания" if item["interface"] else "")
        )
        variants = db.execute(
            text("SELECT id, norm_key, interface, interface_source FROM meter_market_variants "
                 "WHERE modification_id = :m AND mapped_by IS DISTINCT FROM 'manual'"),
            {"m": item["id"]},
        ).mappings().all()
        for variant in variants:
            remember_why(db, "variant", item["type_id"], variant["norm_key"], reason, "high", by="cleanup")
            params = {"v": variant["id"], "m": target.id}
            interface_sql = ""
            if item["interface"] and variant["interface"] is None and variant["interface_source"] not in ("manual", "import"):
                interface_sql = ", interface = :i, interface_source = 'rule', interface_note = :n"
                params |= {"i": item["interface"], "n": f"Из записи «{item['name']}» (уборка справочника)"[:1000]}
            db.execute(
                text(f"UPDATE meter_market_variants SET modification_id = :m, mapped_by = 'auto'{interface_sql} WHERE id = :v"),
                params,
            )
        stats["merged"] += 1
        stats["merge_variants"] += len(variants)
    db.flush()
    return stats


def drop_empty(db: Session, type_ids: Iterable[int]) -> int:
    """Удалить полные обозначения, у которых не осталось написаний (после принятия уборки)."""

    raw_ids = junk_ids(db, type_ids)
    if not raw_ids:
        return 0
    dropped = db.execute(
        text("DELETE FROM meter_market_modifications m WHERE m.id = ANY(:ids) "
             "AND NOT EXISTS (SELECT 1 FROM meter_market_variants v WHERE v.modification_id = m.id) RETURNING m.name"),
        {"ids": list(raw_ids)},
    ).scalars().all()
    for name in dropped:
        logger.info(f"Рынок ПУ: удалена запись «{name}» (уборка справочника) — написаний у неё не осталось")
    return len(dropped)


def remember_why(db: Session, kind: str, type_id: int, key: str, reason: str | None, confidence: str | None,
                 *, by: str = "ai") -> None:
    """Объяснение к привязке написания (`kind="variant"`, ключ — norm_key) или к новой модификации (`"mod"`,
    ключ — modification_key): `proposals.preview` забирает его из `db.info` песочницы в подсказку «Почему»
    (раздел 170). `by` — кто решил: `ai`, `script` (скрипт по описанию типа), `cleanup` (уборка справочника)."""

    value = (reason or "").strip()
    if value:
        db.info.setdefault("markup_why", {})[(kind, type_id, key)] = {
            "reason": value[:500], "confidence": (confidence or "").strip().lower() or None, "by": by,
        }


def main(argv: list[str]) -> int:
    """`python -m app.services.meter_market_naming find [--types 86199-22,…]` — полные обозначения по всем
    производителям и куда их сольёт уборка. Ничего не меняет; уборку запускает «Пересвести» (в предпросмотр)."""

    from app.db.session import SessionLocal

    if not argv or argv[0] != "find":
        print(main.__doc__)
        return 2
    numbers = argv[argv.index("--types") + 1].split(",") if "--types" in argv else None
    with SessionLocal() as db:
        type_ids = None
        if numbers:
            type_ids = list(db.execute(text("SELECT id FROM meter_market_types WHERE mit_number = ANY(:n)"), {"n": numbers}).scalars())
        plan = merge_plan(db, type_ids)
    for item in plan:
        target = f"→ {item['parent_name']}" if item["parent_name"] else "→ записи-родителя нет, решает аналитик"
        print(f"{item['manufacturer'] or '—'} | {item['mit_number']} | {item['id']} {item['name']} | "
              f"{item['variants']} написаний, {item['verifications']} поверок {target}")
    print(f"Всего: {len(plan)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
