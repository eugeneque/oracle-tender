"""«Рынок ПУ»: расхождения у одинаковых обозначений (08.12.2026, раздел 166).

Коллега находила ошибки разметки глазами: «230В 5(80)А IQOG(2)LM1-С» показывал «GSM, NB-Fi», а три соседних
«…LM(1)-C» — «GSM, NB-Fi, mod». Такие случаи видны и без человека: написания одного типа, которые совпадают с
точностью до пробелов, скобок, точек, косых черт, кавычек и кириллицы/латиницы («СЕ 307» и «CE307», «LM1» и
«LM(1)», «G/1» и «G1»), — это один и тот же прибор, и значения в отчёте у них должны совпадать. Если не
совпадают — почти всегда ошибка одного из написаний: опечатка поверителя, которую не прочитал справочник, или
неверная привязка к модификации.

Очередь сравнивает именно то, что попадает в отчёт (`meter_market_report.*_SQL`), сортирует по числу поверок и
предлагает значение большинства (по поверкам). Решение — `align`: поставить значение большинства остальным
написаниям группы как решение аналитика (с причиной и журналом правок), или `dismiss`: разница настоящая —
группа скрывается, пока значения в ней не изменятся.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.meter_market import DESIGN_LABELS
from app.services import meter_market_report as report
from app.services.meter_market_normalize import canonical_interface

FIELDS = ("interface", "design", "phase", "smart_890")
FIELD_TITLES = {"interface": "Интерфейс", "design": "Исполнение", "phase": "Тип ПУ", "smart_890": "ПП 890",
                "modification": "Модификация"}
# Что можно поставить всем написаниям группы одной кнопкой. Исполнение и тип ПУ у написания задаёт
# «Расшифровка кодов» или модификация — их выравнивает привязка к модификации большинства.
ALIGNABLE = ("interface", "smart_890", "modification")

_CYR_TO_LAT = str.maketrans("АВЕКМНОРСТХУ", "ABEKMHOPCTXY")
_NOISE = re.compile(r"[\s()\-.,/*'\"`«»]")
_PREFIX = re.compile(r"^(МОД|MOД|MOD)\.?\s*", re.I)


def twin_key(raw: str | None) -> str:
    """Ключ «одного и того же обозначения»: без регистра, кириллицы/латиницы, пробелов и знаков, без «мод.»."""

    value = _PREFIX.sub("", (raw or "").strip().upper())
    return _NOISE.sub("", value.translate(_CYR_TO_LAT))[:500]


def _value(field: str, value: Any) -> Any:
    if field == "interface":
        return canonical_interface(value) if value not in (None, "", "н/д") else None  # «н/д» и пусто — одно
    if field == "design":
        return None if value in (None, "", "nd") else value
    return value


def _label(field: str, value: Any) -> str:
    if value is None:
        return "н/д"
    if field == "design":
        return DESIGN_LABELS.get(value, value)
    if field == "smart_890":
        return "да" if value else "нет"
    return str(value)


def _signature(variants: list[dict[str, Any]]) -> str:
    data = sorted((v["id"], [v["values"][f]["value"] for f in FIELDS]) for v in variants)
    return hashlib.sha1(json.dumps(data, ensure_ascii=False, default=str).encode()).hexdigest()


def _rows(db: Session, type_id: int | None) -> list[dict[str, Any]]:
    where, params = "", {}
    if type_id is not None:
        where, params = "AND v.type_id = :t", {"t": type_id}
    return [dict(r) for r in db.execute(
        text(
            "SELECT v.id, v.raw, v.type_id, t.mit_number, t.notation, mf.name AS manufacturer, t.in_report, "
            "v.modification_id, m.name AS modification, "
            f"{report.INTERFACE_SQL} AS interface, "
            "CASE WHEN v.interface IS NOT NULL THEN coalesce(v.interface_source, 'rule') ELSE 'mod' END AS interface_source, "
            f"{report.DESIGN_SQL} AS design, CASE WHEN v.design IS NOT NULL THEN 'code' ELSE 'mod' END AS design_source, "
            f"{report.PHASE_SQL} AS phase, CASE WHEN v.phase IS NOT NULL THEN 'code' ELSE 'mod' END AS phase_source, "
            f"{report.SMART_SQL} AS smart_890, {report.SMART_SOURCE_SQL} AS smart_890_source, "
            "(SELECT coalesce(sum(mv.count), 0) FROM meter_verification_monthly mv WHERE mv.variant_id = v.id) AS count "
            "FROM meter_market_variants v JOIN meter_market_types t ON t.id = v.type_id "
            "LEFT JOIN meter_market_manufacturers mf ON mf.id = t.manufacturer_id "
            "LEFT JOIN meter_market_modifications m ON m.id = v.modification_id "
            f"WHERE v.excluded_reason IS NULL {where}"
        ),
        params,
    ).mappings()]


def _majority(variants: list[dict[str, Any]], field: str) -> Any:
    """Значение большинства по поверкам (при равенстве — у большего числа написаний)."""

    weight: dict[Any, list[int]] = defaultdict(lambda: [0, 0])
    for v in variants:
        value = v["modification_id"] if field == "modification" else v["values"][field]["value"]
        weight[value][0] += int(v["count"])
        weight[value][1] += 1
    return max(weight.items(), key=lambda item: (item[1][0], item[1][1]))[0]


def groups(db: Session, *, type_id: int | None = None, include_dismissed: bool = False) -> list[dict[str, Any]]:
    by_key: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
    for row in _rows(db, type_id):
        key = twin_key(row["raw"])
        if not key:
            continue
        row["values"] = {
            field: {"value": _value(field, row[field]), "source": row.get(f"{field}_source"),
                    "label": _label(field, _value(field, row[field]))}
            for field in FIELDS
        }
        by_key[(row["type_id"], key)].append(row)
    dismissed = {
        (r.type_id, r.twin_key): r.signature
        for r in db.execute(text("SELECT type_id, twin_key, signature FROM meter_market_twin_dismissals")).all()
    }
    result = []
    for (tid, key), variants in by_key.items():
        if len(variants) < 2:
            continue
        differing = [f for f in FIELDS if len({v["values"][f]["value"] for v in variants}) > 1]
        if not differing:
            continue
        signature = _signature(variants)
        if not include_dismissed and dismissed.get((tid, key)) == signature:
            continue
        variants.sort(key=lambda v: (-int(v["count"]), v["raw"]))
        first = variants[0]
        majority = {f: _majority(variants, f) for f in differing}
        mod_majority = _majority(variants, "modification")
        # Сколько поверок у написаний, отличающихся от большинства, — столько отчёта под вопросом.
        at_stake = sum(int(v["count"]) for v in variants
                       if any(v["values"][f]["value"] != majority[f] for f in differing))
        result.append({
            "key": key,
            "at_stake": at_stake,
            "type_id": tid,
            "mit_number": first["mit_number"],
            "notation": first["notation"],
            "manufacturer": first["manufacturer"],
            "in_report": first["in_report"],
            "count": sum(int(v["count"]) for v in variants),
            "fields": differing,
            "field_titles": [FIELD_TITLES[f] for f in differing],
            "majority": {f: {"value": majority[f], "label": _label(f, majority[f])} for f in differing},
            "majority_modification": {
                "id": mod_majority,
                "name": next((v["modification"] for v in variants if v["modification_id"] == mod_majority), None),
            },
            "signature": signature,
            "variants": [
                {"id": v["id"], "raw": v["raw"], "count": int(v["count"]), "modification_id": v["modification_id"],
                 "modification": v["modification"], "values": v["values"]}
                for v in variants
            ],
        })
    result.sort(key=lambda g: (-g["at_stake"], -g["count"], g["key"]))
    return result


def queue(db: Session, *, type_id: int | None = None, limit: int = 500) -> dict[str, Any]:
    found = groups(db, type_id=type_id)
    return {"items": found[:limit], "total": len(found)}


def count(db: Session) -> int:
    return len(groups(db))


def find(db: Session, type_id: int, key: str) -> dict[str, Any]:
    group = next((g for g in groups(db, type_id=type_id, include_dismissed=True) if g["key"] == key), None)
    if group is None:
        raise HTTPException(status_code=404, detail="Расхождение уже исчезло — обновите очередь")
    return group


def dismiss(db: Session, *, type_id: int, key: str, reason: str, user_id: Any) -> None:
    """Разница настоящая — скрыть группу, пока её значения не изменятся."""

    reason = (reason or "").strip()
    if len(reason) < 5:
        raise HTTPException(status_code=422, detail="Напишите, почему значения у этих обозначений и должны различаться")
    group = find(db, type_id, key)
    db.execute(
        text(
            "INSERT INTO meter_market_twin_dismissals (type_id, twin_key, signature, reason, user_id) "
            "VALUES (:t, :k, :s, :r, :u) ON CONFLICT (type_id, twin_key) DO UPDATE SET signature = :s, reason = :r, "
            "user_id = :u, created_at = now()"
        ),
        {"t": type_id, "k": key, "s": group["signature"], "r": reason[:2000], "u": user_id},
    )


def targets(group: dict[str, Any], field: str, source_variant_id: int | None = None) -> tuple[Any, list[dict[str, Any]]]:
    """Значение (как у написания `source_variant_id`, иначе — большинства) и написания группы, у которых оно другое.

    Большинство не всегда право (у «РиМ 489.30» верный «3ф» — у одной строки), поэтому образец выбирает человек."""

    if field not in ALIGNABLE:
        raise HTTPException(status_code=422, detail="Одной кнопкой выравниваются интерфейс, ПП 890 и привязка к модификации")
    source = None
    if source_variant_id is not None:
        source = next((v for v in group["variants"] if v["id"] == source_variant_id), None)
        if source is None:
            raise HTTPException(status_code=422, detail="Образец не из этой группы обозначений")
    if field == "modification":
        value = source["modification_id"] if source else group["majority_modification"]["id"]
        if value is None:
            raise HTTPException(status_code=422, detail="У образца нет привязки к модификации")
        return value, [v for v in group["variants"] if v["modification_id"] != value]
    if source is None and field not in group["majority"]:
        raise HTTPException(status_code=422, detail=f"{FIELD_TITLES[field]} в этой группе уже совпадает")
    value = source["values"][field]["value"] if source else group["majority"][field]["value"]
    return value, [v for v in group["variants"] if v["values"][field]["value"] != value]


def value_label(group: dict[str, Any], field: str, value: Any) -> str:
    if field == "modification":
        return next((v["modification"] for v in group["variants"] if v["modification_id"] == value), None) or "—"
    return _label(field, value)
