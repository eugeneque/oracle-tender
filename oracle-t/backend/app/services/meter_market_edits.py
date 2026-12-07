"""«Рынок ПУ»: журнал правок аналитика с причинами — основа обучения ИИ-разметки (07.12.2026, раздел 160).

Справочник (модификации, ПП 890, интерфейсы, привязка обозначений, «Расшифровка кодов») заполняет аналитик.
Прежняя ИИ-разметка её не устроила, а почему — нигде не записывалось. Теперь:

- эндпоинт снимает слепок до и после правки (`snapshot`), `record` пишет только изменившиеся поля — с тем,
  кто поставил прежнее значение (ИИ, правило по коду, импорт, сама аналитик) и его объяснением;
- правка уже заполненного значения без причины не сохраняется (`ReasonRequired` → 422 с понятным текстом):
  аналитик пишет, почему меняет и что система сделала не так (`REASON_KINDS`);
- `lessons_block` — последние правки по типу в запрос ИИ-разметки: «было … (ИИ: …) → стало …, потому что …»;
- `journal`/`export_rows` — просмотр и выгрузка для разбора и дообучения.

Журнал только пополняется; отчёт от него не зависит.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.meter_market import DESIGN_LABELS, MeterMarketEdit

# Вид ошибки — что именно система сделала не так. Подписи — для окна правки и выгрузки.
REASON_KINDS: dict[str, str] = {
    "ai_wrong": "ИИ разметил неверно",
    "rule_wrong": "Правило или расшифровка кода дали неверно",
    "verifier": "Ошибка поверителя в обозначении",
    "source": "Неверные исходные данные (описание типа, ГИСП, импорт)",
    "clarify": "Уточнение — ошибки не было",
    "own_fix": "Исправляю своё прежнее решение",
    "other": "Другое",
}
REASON_MIN_CHARS = 5

# Поле → колонка «кто поставил» и «почему» у той же строки (для модификации — из таблицы проверок ИИ).
_VARIANT_FIELDS = {
    "modification": ("mapped_by", None),
    "smart_890": ("smart_890_source", "smart_890_note"),
    "interface": ("interface_source", "interface_note"),
    "design": (None, "design_note"),
    "phase": (None, "phase_note"),
}
_MODIFICATION_FIELDS = (
    "name", "phase", "design", "interface", "mpi_years", "comment", "in_rpp", "score", "rpp_included_at",
    "rpp_record_number", "smart_890",
)
_TYPE_FIELDS = ("review_status", "notation", "interface_codes", "codes_confirmed", "code_notes", "mpi_years")
# Подписи полей для журнала и запроса ИИ.
FIELD_LABELS = {
    "modification": "модификация", "smart_890": "ПП 890", "interface": "интерфейс", "design": "исполнение",
    "phase": "тип ПУ", "name": "наименование", "mpi_years": "МПИ", "comment": "комментарий", "in_rpp": "в РПП",
    "score": "баллы", "rpp_included_at": "дата РПП", "rpp_record_number": "номер РПП", "review_status": "решение по типу",
    "notation": "обозначение типа", "interface_codes": "таблица кодов интерфейса", "codes_confirmed": "расшифровка проверена",
    "code_notes": "свободная расшифровка", "code": "код", "meaning": "значение кода",
}
SOURCE_LABELS = {
    "ai": "ИИ", "manual": "аналитик", "rule": "правило по коду", "script": "скрипт", "import": "импорт Excel",
    "gisp": "ГИСП", "auto": "автопривязка", "description": "описание типа", "review": "на согласовании",
}


class ReasonRequired(HTTPException):
    def __init__(self, what: str) -> None:
        super().__init__(
            status_code=422,
            detail=f"Напишите, почему меняете {what}: причина нужна, чтобы ИИ-разметка училась на ваших правках",
        )


def _json(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def snapshot_variant(db: Session, variant_id: int) -> dict[str, Any] | None:
    row = db.execute(
        text(
            "SELECT v.id, v.type_id, v.raw, v.modification_id, v.mapped_by, m.name AS modification, "
            "v.smart_890, v.smart_890_source, v.smart_890_note, v.interface, v.interface_source, v.interface_note, "
            "v.interface_suggested, v.interface_review, "
            "v.design, v.design_note, v.phase, v.phase_note, t.mit_number, t.notation, f.name AS manufacturer, "
            "(SELECT coalesce(sum(count), 0) FROM meter_verification_monthly WHERE variant_id = v.id) AS count "
            "FROM meter_market_variants v JOIN meter_market_types t ON t.id = v.type_id "
            "LEFT JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id "
            "LEFT JOIN meter_market_modifications m ON m.id = v.modification_id WHERE v.id = :v"
        ),
        {"v": variant_id},
    ).mappings().first()
    if row is None:
        return None
    values = {
        "modification": row["modification"],
        "smart_890": row["smart_890"],
        "interface": row["interface"],
        "design": row["design"],
        "phase": row["phase"],
    }
    meta = {}
    for field, (source, note) in _VARIANT_FIELDS.items():
        meta[field] = {"source": row[source] if source else None, "note": row[note] if note else None}
    if row["interface_review"]:  # на согласовании: что предлагал код и почему не решилось само
        meta["interface"] |= {"source": "review", "suggested": row["interface_suggested"], "note": row["interface_review"]}
    context = {
        "raw": row["raw"], "modification": row["modification"], "mit_number": row["mit_number"],
        "notation": row["notation"], "manufacturer": row["manufacturer"], "count": int(row["count"]),
    }
    return {"kind": "variant", "id": row["id"], "type_id": row["type_id"], "modification_id": row["modification_id"],
            "values": values, "meta": meta, "context": context}


def snapshot_modification(db: Session, modification_id: int) -> dict[str, Any] | None:
    row = db.execute(
        text(
            f"SELECT m.id, m.type_id, {', '.join('m.' + f for f in _MODIFICATION_FIELDS)}, m.smart_890_source, "
            "m.smart_890_note, t.mit_number, t.notation, f.name AS manufacturer, "
            "(SELECT count(*) FROM meter_market_variants v WHERE v.modification_id = m.id) AS variants "
            "FROM meter_market_modifications m JOIN meter_market_types t ON t.id = m.type_id "
            "LEFT JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id WHERE m.id = :m"
        ),
        {"m": modification_id},
    ).mappings().first()
    if row is None:
        return None
    reviews = {
        r.field_name: r
        for r in db.execute(
            text("SELECT field_name, source, status, reason FROM meter_market_modification_attribute_reviews "
                 "WHERE modification_id = :m"),
            {"m": modification_id},
        )
    }
    meta = {}
    for field in _MODIFICATION_FIELDS:
        review = reviews.get(field)
        meta[field] = {"source": review.source if review else None, "note": review.reason if review else None}
    meta["smart_890"] = {"source": row["smart_890_source"], "note": row["smart_890_note"]}
    context = {"modification": row["name"], "mit_number": row["mit_number"], "notation": row["notation"],
               "manufacturer": row["manufacturer"], "variants": int(row["variants"])}
    return {"kind": "modification", "id": row["id"], "type_id": row["type_id"], "modification_id": row["id"],
            "values": {f: _json(row[f]) for f in _MODIFICATION_FIELDS}, "meta": meta, "context": context}


def snapshot_code_entry(db: Session, entry_id: int) -> dict[str, Any] | None:
    row = db.execute(
        text("SELECT e.id, e.type_id, e.code, e.meaning, t.mit_number, t.notation, f.name AS manufacturer "
             "FROM meter_market_code_entries e JOIN meter_market_types t ON t.id = e.type_id "
             "LEFT JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id WHERE e.id = :e"),
        {"e": entry_id},
    ).mappings().first()
    if row is None:
        return None
    return {"kind": "code_entry", "id": row["id"], "type_id": row["type_id"], "modification_id": None,
            "values": {"code": row["code"], "meaning": row["meaning"]}, "meta": {},
            "context": {"mit_number": row["mit_number"], "notation": row["notation"], "manufacturer": row["manufacturer"]}}


def snapshot_type(db: Session, type_id: int) -> dict[str, Any] | None:
    row = db.execute(
        text(f"SELECT t.id, {', '.join('t.' + f for f in _TYPE_FIELDS)}, t.mit_number, f.name AS manufacturer "
             "FROM meter_market_types t LEFT JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id WHERE t.id = :t"),
        {"t": type_id},
    ).mappings().first()
    if row is None:
        return None
    return {"kind": "type", "id": row["id"], "type_id": row["id"], "modification_id": None,
            "values": {f: _json(row[f]) for f in _TYPE_FIELDS}, "meta": {},
            "context": {"mit_number": row["mit_number"], "notation": row["notation"], "manufacturer": row["manufacturer"]}}


def _empty(value: Any) -> bool:
    """Пустое значение: заполнить его — не исправление, причина не нужна. «н/д»/«nd» — «нет данных»;
    «new» — тип ещё не рассматривали (решение «включить/исключить» не правит чужое)."""

    return value is None or value in ("", "nd", "н/д", "new")


def record(
    db: Session,
    *,
    user_id: Any,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    reason: str | None,
    reason_kind: str | None,
    what: str,
    require: bool = True,
    extra: dict[str, Any] | None = None,
) -> MeterMarketEdit | None:
    """Записать правку: только изменившиеся поля. Если хоть одно меняет заполненное значение, а причины нет —
    `ReasonRequired` (эндпоинт не коммитит, правка откатывается). Ничего не изменилось — ничего не пишем."""

    old = (before or {}).get("values", {})
    new = (after or {}).get("values", {})
    meta = (before or {}).get("meta", {})
    changes: dict[str, Any] = {}
    overrides = False
    for field in dict.fromkeys([*old, *new]):
        if old.get(field) == new.get(field):
            continue
        changes[field] = {"before": old.get(field), "after": new.get(field), **meta.get(field, {})}
        overrides = overrides or not _empty(old.get(field))
    if not changes:
        return None
    text_reason = (reason or "").strip()
    if require and overrides and len(text_reason) < REASON_MIN_CHARS:
        raise ReasonRequired(what)
    if reason_kind is not None and reason_kind not in REASON_KINDS:
        raise HTTPException(status_code=422, detail="Неизвестный вид причины правки")
    base = after or before or {}
    context = {**(before or {}).get("context", {}), **(after or {}).get("context", {}), **(extra or {})}
    entry = MeterMarketEdit(
        user_id=user_id,
        action=action,
        type_id=base.get("type_id"),
        modification_id=base.get("modification_id"),
        variant_id=base.get("id") if base.get("kind") == "variant" else None,
        changes=changes,
        reason=text_reason or None,
        reason_kind=reason_kind,
        context=context,
    )
    db.add(entry)
    db.flush()
    return entry


# ── Просмотр, выгрузка, уроки для ИИ ────────────────────────────────────────────────────────────


def _value(field: str, value: Any) -> str:
    if value is None or value == "":
        return "—"
    if field == "smart_890" or isinstance(value, bool):
        return "да" if value else "нет"
    if field == "design":
        # В журнале — словами, как в интерфейсе: «шкафное», а не «cabinet» (07.12.2026, раздел 163).
        return "не определено" if value == "nd" else DESIGN_LABELS.get(value, str(value))
    return str(value)


def describe(changes: dict[str, Any]) -> str:
    parts = []
    for field, change in changes.items():
        source = SOURCE_LABELS.get(change.get("source") or "", change.get("source"))
        was = _value(field, change.get("before"))
        if source:
            was += f" ({source}" + (f": {str(change['note'])[:160]}" if change.get("note") else "") + ")"
        parts.append(f"{FIELD_LABELS.get(field, field)}: {was} → {_value(field, change.get('after'))}")
    return "; ".join(parts)


def journal(
    db: Session,
    *,
    type_id: int | None = None,
    manufacturer: str | None = None,
    kind: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    where = ["true"]
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if type_id:
        where.append("e.type_id = :t")
        params["t"] = type_id
    if manufacturer:
        where.append("e.context->>'manufacturer' = :f")
        params["f"] = manufacturer
    if kind:
        where.append("e.reason_kind = :k")
        params["k"] = kind
    sql_where = " AND ".join(where)
    total = db.execute(text(f"SELECT count(*) FROM meter_market_edits e WHERE {sql_where}"), params).scalar()
    rows = db.execute(
        text(
            "SELECT e.id, e.created_at, e.action, e.type_id, e.modification_id, e.variant_id, e.changes, e.reason, "
            "e.reason_kind, e.context, u.full_name AS user_name, u.username AS user_email FROM meter_market_edits e "
            f"LEFT JOIN users u ON u.id = e.user_id WHERE {sql_where} ORDER BY e.created_at DESC, e.id DESC "
            "LIMIT :limit OFFSET :offset"
        ),
        params,
    ).mappings().all()
    items = [
        {
            **{k: r[k] for k in ("id", "action", "type_id", "modification_id", "variant_id", "changes", "reason",
                                 "reason_kind", "context")},
            "created_at": r["created_at"].isoformat(),
            "user": r["user_name"] or r["user_email"],
            "summary": describe(r["changes"]),
            "reason_label": REASON_KINDS.get(r["reason_kind"] or ""),
        }
        for r in rows
    ]
    stats = db.execute(
        text("SELECT reason_kind, count(*) FROM meter_market_edits GROUP BY reason_kind ORDER BY 2 DESC")
    ).all()
    return {
        "total": total,
        "items": items,
        "kinds": [{"kind": k, "label": REASON_KINDS.get(k or "", "без вида"), "count": n} for k, n in stats],
    }


def export_rows(db: Session) -> list[dict[str, Any]]:
    """Все правки — по строке на поле: удобно и для Excel, и как пары «вход → ответ» для дообучения."""

    rows = db.execute(
        text("SELECT e.id, e.created_at, e.action, e.changes, e.reason, e.reason_kind, e.context, "
             "coalesce(u.full_name, u.username) AS author FROM meter_market_edits e LEFT JOIN users u ON u.id = e.user_id "
             "ORDER BY e.created_at, e.id")
    ).mappings().all()
    out = []
    for r in rows:
        ctx = r["context"] or {}
        for field, change in (r["changes"] or {}).items():
            out.append({
                "edit_id": r["id"],
                "created_at": r["created_at"].isoformat(),
                "author": r["author"],
                "action": r["action"],
                "manufacturer": ctx.get("manufacturer"),
                "mit_number": ctx.get("mit_number"),
                "raw": ctx.get("raw"),
                "modification": ctx.get("modification"),
                "count": ctx.get("count"),
                "field": field,
                "before": change.get("before"),
                "before_source": change.get("source"),
                "before_note": change.get("note"),
                "after": change.get("after"),
                "reason_kind": r["reason_kind"],
                "reason": r["reason"],
            })
    return out


LESSONS_LIMIT = 25
LESSONS_FIELDS = {"modification", "smart_890", "interface", "design", "phase", "name", "mpi_years", "meaning", "code"}


def lessons_block(db: Session, type_id: int, *, limit: int = LESSONS_LIMIT) -> str | None:
    """Правки аналитика по типу (и по другим типам того же производителя) для запроса ИИ-разметки.

    Берутся правки с причиной: что стояло, кто поставил, на что заменено и почему. Сначала свой тип, затем
    производитель — коды и правила у линейки общие (раздел 157: ПП 890 у всех МИРТЕК по P и D)."""

    rows = db.execute(
        text(
            "SELECT e.changes, e.reason, e.reason_kind, e.context, (e.type_id = :t) AS own FROM meter_market_edits e "
            "WHERE e.reason IS NOT NULL AND (e.type_id = :t OR e.context->>'manufacturer' = "
            " (SELECT f.name FROM meter_market_types t JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id WHERE t.id = :t)) "
            "ORDER BY (e.type_id = :t) DESC, e.created_at DESC LIMIT :n"
        ),
        {"t": type_id, "n": limit},
    ).mappings().all()
    lines = []
    for r in rows:
        changes = {k: v for k, v in (r["changes"] or {}).items() if k in LESSONS_FIELDS}
        if not changes:
            continue
        ctx = r["context"] or {}
        subject = ctx.get("raw") or ctx.get("modification") or ctx.get("mit_number") or "—"
        where = "" if r["own"] else f" [{ctx.get('mit_number')}]"
        kind = REASON_KINDS.get(r["reason_kind"] or "")
        lines.append(f"- «{subject}»{where}: {describe(changes)}. Причина" + (f" ({kind.lower()})" if kind else "")
                     + f": {r['reason'][:400]}")
    if not lines:
        return None
    return "\n".join([
        "ПРАВКИ АНАЛИТИКА (решения человека — учитывай их и не повторяй исправленные ошибки; это примеры, а не "
        "написания для разметки):",
        *lines,
    ])
