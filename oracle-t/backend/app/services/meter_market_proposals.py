"""«Рынок ПУ»: предпросмотр исправлений автозаполнения (07.12.2026, раздел 161 ARCHITECTURE.md).

Аналитик заполняет справочник сама; ИИ-разметку, которая писала прямо в справочник, она не приняла. Теперь
любой запуск автозаполнения — ИИ-разметка типа/производителя/пакета, «Расшифровать заново», «Пересчитать
разметку» — идёт в «песочнице»: отдельная транзакция, в которой разметка работает как раньше (со своими
commit/rollback — они становятся точками сохранения), снимок «до» и «после» и откат. Разница сохраняется
предложениями (`meter_market_proposals`), а аналитик в окне «Предпросмотр исправлений» видит её как в GitHub:
красным — что было, зелёным — что станет, синим — что заполнится впервые, — и принимает или отклоняет.

Правило аналитика (решение заказчика 07.12.2026): то, что ввела она сама, — истина.
- Ручное значение песочница не предлагает менять, даже если разметка «нашла» другое, и ничего не запоминает.
- При применении предложения значение сверяется с тем, что сейчас в справочнике: аналитик уже поставила то
  же — предложение «совпало» (ИИ определил верно, пример в журнал); поставила другое — её значение остаётся, а
  предложение молча отбрасывается («superseded», в журнал и в запросы ИИ не идёт).
- Отклонение — с причиной (как любая правка, раздел 160): оно идёт в журнал правок и в запросы ИИ-разметки.

Ночная разметка новых написаний (`run(preview=…)` из планировщика) пустое заполняет сразу — иначе отчёт до
разбора пестрит «н/д», — а перезапись уже заполненного оставляет на предпросмотр.

Пока песочница работает, строки, которые разметка обновила, заблокированы её транзакцией: правка той же
модификации в эти минуты подождёт окончания разбора типа. Поэтому песочница — на каждый тип отдельно.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.models.meter_market import (
    DESIGN_LABELS,
    MappedBy,
    MeterMarketEdit,
    MeterMarketMarkupRun,
    MeterMarketModification,
    MeterMarketProposal,
    MeterMarketType,
    MeterMarketVariant,
)
from app.services import meter_market_characteristics as characteristics
from app.services import meter_market_edits as edits
from app.services import meter_market_naming as naming
from app.services import meter_market_ownership as ownership
from app.services.meter_market_normalize import modification_key, normalize_interface

MOD_FIELDS = ("phase", "design", "interface", "mpi_years", "smart_890")
# Поле написания → колонки «кто поставил» и пояснения, которые переносятся вместе со значением.
VARIANT_FIELDS: dict[str, tuple[str, ...]] = {
    "smart_890": ("smart_890_source", "smart_890_note", "smart_890_at"),
    "interface": ("interface_source", "interface_note", "interface_suggested", "interface_review", "interface_at"),
    "design": ("design_note",),
    "phase": ("phase_note",),
}
_VARIANT_SOURCE = {"smart_890": "smart_890_source", "interface": "interface_source"}
_REVIEW_COLUMNS = ("source", "status", "confidence", "reason", "evidence")
# Порядок применения: модификация до привязки к ней.
_APPLY_ORDER = {"mod_new": 0, "mod_field": 1, "mapping": 2, "variant_field": 3}
STATUS_LABELS = {
    "pending": "ждёт решения",
    "accepted": "принято",
    "rejected": "отклонено",
    "agreed": "совпало с вашим",
    "superseded": "оставлено ваше",
    "replaced": "заменено новым запуском",
}


def _empty(value: Any) -> bool:
    return value is None or value in ("", "nd", "н/д")


def _same(a: Any, b: Any) -> bool:
    return a == b or (_empty(a) and _empty(b))


def _json(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


# ── Снимок справочника ──────────────────────────────────────────────────────────────────────────


def snapshot(db: Session, type_ids: list[int]) -> dict[str, dict[int, dict[str, Any]]]:
    """Модификации (с происхождением полей) и написания типов — то, что меняет автозаполнение."""

    mods: dict[int, dict[str, Any]] = {}
    for row in db.execute(
        text(
            "SELECT id, type_id, name, phase, design, interface, mpi_years, smart_890, smart_890_source, smart_890_note, "
            "comment FROM meter_market_modifications WHERE type_id = ANY(:t)"
        ),
        {"t": type_ids},
    ).mappings():
        mods[row["id"]] = {**dict(row), "review": {}}
    for row in db.execute(
        text(
            "SELECT r.modification_id, r.field_name, r.source, r.status, r.confidence, r.reason, r.evidence "
            "FROM meter_market_modification_attribute_reviews r JOIN meter_market_modifications m ON m.id = r.modification_id "
            "WHERE m.type_id = ANY(:t)"
        ),
        {"t": type_ids},
    ).mappings():
        if row["modification_id"] in mods:
            mods[row["modification_id"]]["review"][row["field_name"]] = {c: row[c] for c in _REVIEW_COLUMNS}
    columns = sorted({"id", "type_id", "raw", "norm_key", "modification_id", "mapped_by", *VARIANT_FIELDS,
                      *(c for cs in VARIANT_FIELDS.values() for c in cs)})
    variants = {
        row["id"]: {k: _json(v) for k, v in dict(row).items()}
        for row in db.execute(
            text(f"SELECT {', '.join(columns)} FROM meter_market_variants WHERE type_id = ANY(:t) AND excluded_reason IS NULL"),
            {"t": type_ids},
        ).mappings()
    }
    return {"mods": mods, "variants": variants}


def _counts(db: Session, type_ids: list[int]) -> dict[int, int]:
    return {
        row[0]: int(row[1])
        for row in db.execute(
            text(
                "SELECT v.id, coalesce(sum(mv.count), 0) FROM meter_market_variants v "
                "LEFT JOIN meter_verification_monthly mv ON mv.variant_id = v.id WHERE v.type_id = ANY(:t) GROUP BY v.id"
            ),
            {"t": type_ids},
        ).all()
    }


# ── Песочница ───────────────────────────────────────────────────────────────────────────────────


@contextmanager
def sandbox(db: Session) -> Iterator[Session]:
    """Отдельная сессия, всё сделанное в которой откатывается при выходе.

    `commit()`/`rollback()` внутри разметки становятся точками сохранения (`create_savepoint`), так что её
    обработка сбоев пачек работает как прежде. Учёт токенов и журнал ИИ пишутся мимо песочницы
    (`info["outside_bind"]`): расход на модель реальный, даже если предложения отклонят."""

    bind = db.get_bind()
    if isinstance(bind, Engine):
        connection = bind.connect()
        outer = connection.begin()
        outside: Any = bind
    else:  # тесты: сессия уже на соединении внутри транзакции теста
        connection = db.connection()
        outer = connection.begin_nested()
        outside = connection
    session = Session(bind=connection, join_transaction_mode="create_savepoint", autoflush=False)
    session.info["outside_bind"] = outside
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        if isinstance(bind, Engine):
            connection.close()


# ── Разница «до → после» ────────────────────────────────────────────────────────────────────────


def diff(
    before: dict[str, dict[int, dict[str, Any]]],
    after: dict[str, dict[int, dict[str, Any]]],
    counts: dict[int, int],
    marks: ownership.Touched | None = None,
    why: dict[tuple[str, int, str], dict[str, Any]] | None = None,
    parents: dict[tuple[int, str], int] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Предложения и «служебные» изменения (только пометки без смены значения — например, «ИИ не смог
    определить»), которые применяются сразу: значения они не трогают.

    `why` — объяснения модели из песочницы (`markup._remember_why`): к привязке написания и к новой
    модификации, в `meta["why"]` — подсказка «Почему» в предпросмотре (раздел 170). `parents` — новая запись
    «<модификация> (шкаф)» от скрипта (раздел 172): при принятии она берёт РПП, баллы и МПИ записи-родителя."""

    why = why or {}
    parents = parents or {}

    proposals: list[dict[str, Any]] = []
    silent: list[dict[str, Any]] = []
    mod_weight: dict[int, int] = defaultdict(int)
    for variant in after["variants"].values():
        if variant["modification_id"] is not None:
            mod_weight[variant["modification_id"]] += counts.get(variant["id"], 0)
    new_mods = {mid: mod for mid, mod in after["mods"].items() if mid not in before["mods"]}
    for mid, mod in new_mods.items():
        proposals.append({
            "kind": "mod_new", "type_id": mod["type_id"], "target_id": None, "new_key": modification_key(mod["name"]),
            "field": None, "label": mod["name"], "old_value": None,
            "new_value": {"name": mod["name"], **{f: mod[f] for f in MOD_FIELDS}, "smart_890_note": mod["smart_890_note"],
                          "comment": mod["comment"]},
            "old_source": None,
            "meta": {"review": mod["review"], "sandbox_id": mid,
                     "why": why.get(("mod", mod["type_id"], modification_key(mod["name"]))),
                     "clone_of": parents.get((mod["type_id"], modification_key(mod["name"])))},
            "weight": mod_weight.get(mid, 0),
        })
    for mid, old in before["mods"].items():
        new = after["mods"].get(mid)
        if new is None:
            continue
        for field in MOD_FIELDS:
            old_review = old["review"].get(field) or {}
            new_review = new["review"].get(field) or {}
            if ownership.mod_field_owned(old, field, marks):
                continue  # значение пользователя — истина; разница (если вдруг есть) забывается (раздел 165)
            if _same(old[field], new[field]):
                if new_review != old_review and _empty(new[field]):
                    silent.append({"kind": "mod_review", "target_id": mid, "field": field, "review": new_review})
                continue
            proposals.append({
                "kind": "mod_field", "type_id": old["type_id"], "target_id": mid, "new_key": None, "field": field,
                "label": old["name"], "old_value": old[field], "new_value": new[field],
                "old_source": old_review.get("source"),
                "meta": {"review": new_review, "old_review": old_review,
                         "smart_890_note": new["smart_890_note"] if field == "smart_890" else None},
                "weight": mod_weight.get(mid, 0),
            })
    for vid, old in before["variants"].items():
        new = after["variants"].get(vid)
        if new is None:
            continue
        weight = counts.get(vid, 0)
        remapped_to: str | None = None
        if (old["modification_id"] != new["modification_id"] and new["modification_id"]
                and not ownership.variant_field_owned(old, "modification", marks)):
            target = new["modification_id"]
            target_mod = after["mods"].get(target) or {}
            remapped_to = target_mod.get("name")
            meta: dict[str, Any] = {"mapped_by": new["mapped_by"], "target_name": target_mod.get("name"),
                                    "why": why.get(("variant", old["type_id"], old["norm_key"]))}
            if target in new_mods:
                meta["target_key"] = modification_key(target_mod.get("name") or "")
            else:
                meta["target_id"] = target
            proposals.append({
                "kind": "mapping", "type_id": old["type_id"], "target_id": vid, "new_key": None, "field": "modification",
                "label": old["raw"],
                "old_value": (before["mods"].get(old["modification_id"]) or {}).get("name") if old["modification_id"] else None,
                "new_value": target_mod.get("name"), "old_source": old["mapped_by"],
                "meta": {**meta, "old_id": old["modification_id"]}, "weight": weight,
            })
        for field, companions in VARIANT_FIELDS.items():
            source_column = _VARIANT_SOURCE.get(field)
            if ownership.variant_field_owned(old, field, marks):
                continue
            changed_value = not _same(old[field], new[field])
            changed_meta = any(old.get(c) != new.get(c) for c in companions if not c.endswith("_at"))
            if not changed_value:
                if changed_meta:
                    silent.append({"kind": "variant_meta", "target_id": vid, "field": field,
                                   "value": new[field], "before": old[field],
                                   "companions": {c: new.get(c) for c in companions}})
                continue
            note = next((new.get(c) for c in companions if c.endswith("_note") and new.get(c)
                         and new.get(c) != old.get(c)), None)
            proposals.append({
                "kind": "variant_field", "type_id": old["type_id"], "target_id": vid, "new_key": None, "field": field,
                "label": old["raw"], "old_value": old[field], "new_value": new[field],
                "old_source": old.get(source_column) if source_column else None,
                "meta": {"companions": {c: new.get(c) for c in companions},
                         # Значение написания меняется вслед за его привязкой — так и объясняем.
                         "why": {"reason": note, "by": new.get(source_column) if source_column else None} if note
                         else {"reason": f"следует из новой привязки к «{remapped_to}»", "by": "consequence"}
                         if remapped_to else None},
                "weight": weight,
            })
    return proposals, silent


# ── Запуск ──────────────────────────────────────────────────────────────────────────────────────


def start_run(db: Session, *, kind: str, label: str, user_id: Any) -> MeterMarketMarkupRun:
    run = MeterMarketMarkupRun(kind=kind, label=label[:500], user_id=user_id, state="running", stats={})
    db.add(run)
    db.flush()
    return run


def finish_run(db: Session, run_id: int, *, stats: dict[str, Any], failed: bool = False) -> None:
    run = db.get(MeterMarketMarkupRun, run_id)
    if run is None:
        return
    pending = db.execute(
        text("SELECT count(*), coalesce(sum(weight), 0) FROM meter_market_proposals WHERE run_id = :r AND status = 'pending'"),
        {"r": run_id},
    ).one()
    run.stats = {**{k: v for k, v in stats.items() if isinstance(v, (int, float, str, bool))},
                 "proposals": int(pending[0]), "weight": int(pending[1])}
    run.state = "failed" if failed else "ready"
    run.finished_at = datetime.now(timezone.utc)
    db.flush()


def preview(
    db: Session,
    run_id: int,
    type_ids: list[int],
    work: Callable[[Session], dict[str, Any]],
    *,
    auto_fill: bool = False,
) -> dict[str, Any]:
    """Выполнить `work(session)` в песочнице и сохранить разницу предложениями запуска `run_id`.

    `auto_fill` — заполнение пустого применить сразу (ночная разметка). Возвращает статистику `work` и
    число предложений."""

    before_counts = _counts(db, type_ids)
    marks = ownership.touched(db, type_ids)
    with sandbox(db) as session:
        before = snapshot(session, type_ids)
        stats = work(session)
        session.flush()
        after = snapshot(session, type_ids)
        why = dict(session.info.get("markup_why") or {})
        parents = dict(session.info.get("mod_parent") or {})
    proposals, silent = diff(before, after, before_counts, marks, why, parents)
    _apply_silent(db, silent)
    saved = _save(db, run_id, proposals)
    applied = 0
    if auto_fill and saved:
        # Ночью сами применяются только заполнения пустого у существующих записей. Новая модификация и привязка
        # к ней — решение аналитика (раздел 172): так ночь заводила «модификации» с именем полного обозначения.
        fills = [p for p in saved if p.kind != "mod_new" and not (p.meta or {}).get("target_key") and _empty(p.old_value)]
        applied = decide(db, accept=[p.id for p in fills], reject=[], user_id=None, auto=True)["accepted"]
    db.flush()
    return {**stats, "proposals": len(saved) - applied, "auto_applied": applied}


def _apply_silent(db: Session, silent: list[dict[str, Any]]) -> None:
    for item in silent:
        if item["kind"] == "mod_review":
            mod = db.get(MeterMarketModification, item["target_id"])
            if mod is None or not _empty(getattr(mod, item["field"])):
                continue
            review = characteristics._review(db, mod.id, item["field"])
            if review is not None and review.source in ownership.USER_SOURCES:
                continue
            if ownership.touched_one(db, modification_id=mod.id, name=item["field"]):
                continue
            data = item["review"]
            if not data:
                continue
            if review is None:
                characteristics.mark_unresolved(db, mod, item["field"], source=data.get("source") or "ai",
                                                reason=data.get("reason") or "", confidence=data.get("confidence"))
            else:
                for column in _REVIEW_COLUMNS:
                    setattr(review, column, data.get(column) if column != "evidence" else data.get(column) or [])
        elif item["kind"] == "variant_meta":
            variant = db.get(MeterMarketVariant, item["target_id"])
            if variant is None or not _same(getattr(variant, item["field"]), item["before"]):
                continue
            source_column = _VARIANT_SOURCE.get(item["field"])
            if source_column and getattr(variant, source_column) in ownership.USER_SOURCES:
                continue
            if ownership.touched_one(db, variant_id=variant.id, name=item["field"]):
                continue
            for column, value in item["companions"].items():
                setattr(variant, column, _parse_at(value) if column.endswith("_at") else value)
    db.flush()


def _parse_at(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return value


def _save(db: Session, run_id: int, proposals: list[dict[str, Any]]) -> list[MeterMarketProposal]:
    saved = []
    for data in proposals:
        # Прежнее ожидающее предложение по тому же месту заменяется новым запуском.
        same_place = (
            "type_id = :t AND kind = :k AND status = 'pending' AND "
            + ("new_key = :nk" if data["kind"] == "mod_new" else "target_id = :tid AND field IS NOT DISTINCT FROM :f")
        )
        db.execute(
            text(f"UPDATE meter_market_proposals SET status = 'replaced', decided_at = now() WHERE {same_place}"),
            {"t": data["type_id"], "k": data["kind"], "nk": data["new_key"], "tid": data["target_id"], "f": data["field"]},
        )
        proposal = MeterMarketProposal(run_id=run_id, status="pending", **data)
        db.add(proposal)
        saved.append(proposal)
    db.flush()
    return saved


# ── Решение аналитика ───────────────────────────────────────────────────────────────────────────


def _context(db: Session, proposal: MeterMarketProposal) -> dict[str, Any]:
    row = db.execute(
        text(
            "SELECT t.mit_number, t.notation, f.name AS manufacturer FROM meter_market_types t "
            "LEFT JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id WHERE t.id = :t"
        ),
        {"t": proposal.type_id},
    ).mappings().first() or {}
    context: dict[str, Any] = {**dict(row), "count": proposal.weight, "proposal_run": proposal.run_id}
    if proposal.kind in ("mapping", "variant_field"):
        context["raw"] = proposal.label
    else:
        context["modification"] = proposal.label
    return context


def _journal(db: Session, proposal: MeterMarketProposal, action: str, *, user_id: Any, kept: Any = None) -> None:
    """Пример для обучения: принятое/совпавшее — «ИИ прав», отклонённое — «ИИ предложил X, верно Y, потому что…»."""

    field = proposal.field or "modification"
    review = (proposal.meta or {}).get("review") or {}
    note = review.get("reason") if isinstance(review, dict) else None
    if action == "proposal_reject":
        change = {"before": proposal.new_value if proposal.kind != "mod_new" else proposal.label,
                  "after": kept if proposal.kind != "mod_new" else None, "source": "ai", "note": note}
    else:
        change = {"before": proposal.old_value, "after": proposal.new_value if proposal.kind != "mod_new" else proposal.label,
                  "source": proposal.old_source, "note": note}
    db.add(MeterMarketEdit(
        user_id=user_id,
        action=action,
        type_id=proposal.type_id,
        modification_id=proposal.target_id if proposal.kind == "mod_field" else None,
        variant_id=proposal.target_id if proposal.kind in ("mapping", "variant_field") else None,
        changes={field if proposal.kind != "mod_new" else "name": change},
        reason=proposal.reason,
        reason_kind=proposal.reason_kind,
        context=_context(db, proposal),
    ))


def _current(db: Session, proposal: MeterMarketProposal) -> tuple[bool, Any]:
    """(значение ручное?, текущее значение) того места, которое меняет предложение."""

    if proposal.kind == "mod_field":
        mod = db.get(MeterMarketModification, proposal.target_id)
        if mod is None:
            return True, None
        review = characteristics._review(db, mod.id, proposal.field)
        owned = (review is not None and review.source in ownership.USER_SOURCES) \
            or (proposal.field == "smart_890" and mod.smart_890_source in ownership.USER_SOURCES) \
            or ownership.touched_one(db, modification_id=mod.id, name=proposal.field)
        return owned, getattr(mod, proposal.field)
    variant = db.get(MeterMarketVariant, proposal.target_id)
    if variant is None:
        return True, None
    if proposal.kind == "mapping":
        owned = variant.mapped_by in ownership.USER_SOURCES or ownership.touched_one(db, variant_id=variant.id, name="modification")
        return owned, variant.modification_id
    source_column = _VARIANT_SOURCE.get(proposal.field)
    owned = bool(source_column and getattr(variant, source_column) in ownership.USER_SOURCES) \
        or ownership.touched_one(db, variant_id=variant.id, name=proposal.field)
    return owned, getattr(variant, proposal.field)


def _find_new_mod(db: Session, proposal: MeterMarketProposal) -> MeterMarketModification | None:
    # Имя могли поправить до принятия (раздел 172): ищем и по ключу предложения, и по новому имени.
    keys = {proposal.new_key, modification_key((proposal.new_value or {}).get("name") or "")} - {"", None}
    for mod in db.scalars(select(MeterMarketModification).where(MeterMarketModification.type_id == proposal.type_id)):
        if modification_key(mod.name) in keys:
            return mod
    return None


def _create_mod(db: Session, proposal: MeterMarketProposal) -> tuple[MeterMarketModification, bool]:
    existing = _find_new_mod(db, proposal)
    if existing is not None:
        return existing, False
    data = proposal.new_value or {}
    meter_type = db.get(MeterMarketType, proposal.type_id)
    mod = MeterMarketModification(
        type_id=proposal.type_id,
        name=data.get("name") or proposal.label,
        design="nd",
        mpi_years=meter_type.mpi_years if meter_type else None,
        comment=data.get("comment"),
    )
    parent = db.get(MeterMarketModification, (proposal.meta or {}).get("clone_of") or 0)
    if parent is not None and parent.type_id == proposal.type_id:
        # «<модификация> (шкаф)» — та же запись аналитика с другим исполнением: РПП, баллы, МПИ — её.
        for column in parent.__table__.columns:
            if column.name not in {"id", "name", "created_at", "updated_at", "comment", *MOD_FIELDS}:
                setattr(mod, column.name, getattr(parent, column.name))
        mod.mpi_years = parent.mpi_years
    db.add(mod)
    db.flush()
    reviews = (proposal.meta or {}).get("review") or {}
    for field in MOD_FIELDS:
        value = data.get(field)
        if _empty(value):
            continue
        review = reviews.get(field) or {}
        characteristics.apply_attribute(
            db, mod, field, value,
            source=review.get("source") or characteristics.AttributeSource.AI.value,
            status=review.get("status") or characteristics.AttributeReviewStatus.PENDING.value,
            reason=review.get("reason") or "", evidence=review.get("evidence") or [], confidence=review.get("confidence"),
        )
    if data.get("smart_890_note") and mod.smart_890 is not None:
        mod.smart_890_note = data["smart_890_note"]
    db.flush()
    return mod, True


def _apply(db: Session, proposal: MeterMarketProposal, created: dict[str, int]) -> str:
    """Применить одно предложение. Возвращает итоговый статус: accepted | agreed | superseded."""

    if proposal.kind == "mod_new":
        mod, made = _create_mod(db, proposal)
        created[proposal.new_key or ""] = mod.id
        return "accepted" if made else "agreed"
    manual, current = _current(db, proposal)
    if proposal.kind == "mapping":
        meta = proposal.meta or {}
        target = meta.get("target_id")
        if target is None:
            key = meta.get("target_key") or ""
            target = created.get(key)
            if target is None:
                parent = db.scalars(
                    select(MeterMarketProposal).where(
                        MeterMarketProposal.type_id == proposal.type_id, MeterMarketProposal.kind == "mod_new",
                        MeterMarketProposal.new_key == key, MeterMarketProposal.status.in_(("pending", "accepted", "agreed")),
                    ).order_by(MeterMarketProposal.id.desc())
                ).first()
                if parent is None:
                    return "superseded"
                mod, made = _create_mod(db, parent)
                if parent.status == "pending":
                    parent.status = "accepted" if made else "agreed"
                    parent.decided_at = datetime.now(timezone.utc)
                target = created[key] = mod.id
        if current == target:
            return "agreed"
        if manual or current != meta.get("old_id"):
            return "superseded"
        variant = db.get(MeterMarketVariant, proposal.target_id)
        variant.modification_id = target
        variant.mapped_by = meta.get("mapped_by") or "ai"
        db.flush()
        return "accepted"
    if _same(current, proposal.new_value):
        return "agreed"
    if manual or not _same(current, proposal.old_value):
        return "superseded"
    if proposal.kind == "mod_field":
        mod = db.get(MeterMarketModification, proposal.target_id)
        review = (proposal.meta or {}).get("review") or {}
        characteristics.apply_attribute(
            db, mod, proposal.field, proposal.new_value,
            source=review.get("source") or characteristics.AttributeSource.AI.value,
            status=review.get("status") or characteristics.AttributeReviewStatus.PENDING.value,
            reason=review.get("reason") or "", evidence=review.get("evidence") or [], confidence=review.get("confidence"),
        )
        if proposal.field == "smart_890" and (proposal.meta or {}).get("smart_890_note"):
            mod.smart_890_note = proposal.meta["smart_890_note"][:500]
        when = datetime.now(timezone.utc)
        note = f"Принято из предпросмотра ({when:%d.%m.%Y}): {edits.FIELD_LABELS.get(proposal.field, proposal.field)} " \
               f"«{edits._value(proposal.field, proposal.old_value)}» → «{edits._value(proposal.field, proposal.new_value)}»"
        mod.comment = (f"{mod.comment}\n{note}" if mod.comment else note)[:1000]
    else:
        variant = db.get(MeterMarketVariant, proposal.target_id)
        setattr(variant, proposal.field, proposal.new_value)
        for column, value in ((proposal.meta or {}).get("companions") or {}).items():
            setattr(variant, column, _parse_at(value) if column.endswith("_at") else value)
    db.flush()
    return "accepted"


def decide(
    db: Session,
    *,
    accept: list[int],
    reject: list[int],
    user_id: Any,
    reason: str | None = None,
    reason_kind: str | None = None,
    auto: bool = False,
    rejections: list[tuple[list[int], str | None, str | None]] | None = None,
    renames: dict[int, str] | None = None,
) -> dict[str, int]:
    """Принять и отклонить предложения. Отклонение — с причиной (раздел 160); принятие сверяется с тем, что
    сейчас в справочнике (см. докстринг модуля). `rejections` — (ids, причина, вид) у каждой отмеченной ошибки
    своя (08.12.2026); `reject` + `reason` — прежняя форма, одна причина на всех."""

    why: dict[int, tuple[str, str | None]] = {}
    for group_ids, group_reason, group_kind in [*(rejections or []), *([(reject, reason, reason_kind)] if reject else [])]:
        text_reason = (group_reason or "").strip()
        if len(text_reason) < edits.REASON_MIN_CHARS:
            raise HTTPException(status_code=422, detail="Напишите, почему отклоняете: причина нужна, чтобы ИИ не повторял ошибку")
        if group_kind is not None and group_kind not in edits.REASON_KINDS:
            raise HTTPException(status_code=422, detail="Неизвестный вид причины правки")
        for pid in group_ids:
            if pid in why:
                raise HTTPException(status_code=422, detail="Одно предложение отмечено ошибкой с двумя разными причинами")
            why[pid] = (text_reason, group_kind)
    reject = list(why)
    ids = set(accept) | set(reject)
    if set(accept) & set(reject):
        raise HTTPException(status_code=422, detail="Одно и то же предложение нельзя и принять, и отклонить")
    rows = {p.id: p for p in db.scalars(select(MeterMarketProposal).where(MeterMarketProposal.id.in_(ids)))}
    result = {"accepted": 0, "agreed": 0, "superseded": 0, "rejected": 0, "skipped": 0}
    now = datetime.now(timezone.utc)
    rejected_keys: dict[tuple[int, str], tuple[str, str | None]] = {}
    for pid in reject:
        proposal = rows.get(pid)
        if proposal is None or proposal.status != "pending":
            result["skipped"] += 1
            continue
        _, kept = _current(db, proposal) if proposal.kind != "mod_new" else (False, None)
        proposal.status = "rejected"
        proposal.decided_at = now
        proposal.decided_by = user_id
        proposal.reason, proposal.reason_kind = why[pid]
        if proposal.kind == "mapping" and isinstance(kept, int):
            kept_mod = db.get(MeterMarketModification, kept)
            kept = kept_mod.name if kept_mod else None
        _journal(db, proposal, "proposal_reject", user_id=user_id, kept=kept)
        result["rejected"] += 1
        if proposal.kind == "mod_new":
            rejected_keys[(proposal.type_id, proposal.new_key or "")] = why[pid]
    # Отклонённая новая модификация — отклонены и привязки к ней, с её причиной.
    for (type_id, key), (text_reason, kind) in rejected_keys.items():
        for child in db.scalars(select(MeterMarketProposal).where(
            MeterMarketProposal.type_id == type_id, MeterMarketProposal.kind == "mapping",
            MeterMarketProposal.status == "pending", MeterMarketProposal.meta["target_key"].astext == key,
        )):
            child.status = "rejected"
            child.decided_at = now
            child.decided_by = user_id
            child.reason = text_reason
            child.reason_kind = kind
            result["rejected"] += 1
    _rename(db, rows, renames or {})
    created: dict[str, int] = {}
    to_accept = sorted((rows[i] for i in accept if i in rows), key=lambda p: (_APPLY_ORDER.get(p.kind, 9), p.id))
    for proposal in to_accept:
        if proposal.status != "pending":
            result["skipped"] += 1
            continue
        status = _apply(db, proposal, created)
        proposal.status = status
        proposal.decided_at = now
        proposal.decided_by = user_id
        result[status] += 1
        if status == "superseded":
            continue  # аналитик поставила своё — её значение истина, предложение не запоминаем
        if not auto:
            _journal(db, proposal, "proposal_accept" if status == "accepted" else "proposal_agreed", user_id=user_id)
    db.flush()
    # Полное обозначение, от которого ушли все написания, — пустая запись: удаляем (уборка, раздел 172).
    moved_types = {p.type_id for p in to_accept if p.kind == "mapping" and p.status == "accepted"}
    if moved_types:
        result["dropped"] = naming.drop_empty(db, moved_types)
        db.flush()
    return result


def _rename(db: Session, rows: dict[int, MeterMarketProposal], renames: dict[int, str]) -> None:
    """Имя новой модификации, поправленное аналитиком до принятия (раздел 172). Проверка та же, что у разметки:
    без тока и напряжения. Привязки к ней получают новое имя в подсказке; ключ предложения прежний."""

    for pid, raw_name in renames.items():
        proposal = rows.get(int(pid))
        if proposal is None or proposal.kind != "mod_new" or proposal.status != "pending":
            continue
        name = re.sub(r"\s+", " ", raw_name or "").strip()[:500]
        if not name:
            raise HTTPException(status_code=422, detail="Название модификации не может быть пустым")
        meter_type = db.get(MeterMarketType, proposal.type_id)
        notation = meter_type.notation if meter_type else None
        if naming.is_raw_designation(name, notation):
            raise HTTPException(
                status_code=422,
                detail=f"«{name}» похоже на полное обозначение прибора: в названии модификации не нужны ток и напряжение",
            )
        if name == (proposal.new_value or {}).get("name"):
            continue
        proposal.new_value = {**(proposal.new_value or {}), "name": name}
        proposal.label = name
        for child in db.scalars(select(MeterMarketProposal).where(
            MeterMarketProposal.type_id == proposal.type_id, MeterMarketProposal.kind == "mapping",
            MeterMarketProposal.status == "pending", MeterMarketProposal.meta["target_key"].astext == proposal.new_key,
        )):
            child.meta = {**(child.meta or {}), "target_name": name}
            child.new_value = name
    db.flush()


# ── Чтение для окна ─────────────────────────────────────────────────────────────────────────────


def summary(db: Session) -> dict[str, Any]:
    rows = db.execute(
        text(
            "SELECT r.id, r.label, r.kind, r.created_at, r.finished_at, r.state, count(p.id) AS pending, "
            "coalesce(sum(p.weight), 0) AS weight FROM meter_market_markup_runs r "
            "JOIN meter_market_proposals p ON p.run_id = r.id AND p.status = 'pending' "
            "GROUP BY r.id ORDER BY r.created_at DESC LIMIT 50"
        )
    ).mappings().all()
    return {
        "pending": sum(int(r["pending"]) for r in rows),
        "runs": [{**dict(r), "pending": int(r["pending"]), "weight": int(r["weight"])} for r in rows],
    }


_COMMENT_PREFIX = re.compile(
    r"^(?:Заведено ИИ по структуре условного обозначения \(\d{2}\.\d{2}\.\d{4}\)|Привязка ИИ по обозначению):\s*"
)


def _why(kind: str, meta: dict[str, Any], new_value: Any) -> dict[str, Any]:
    """Подсказка «Почему» у предложения (08.12.2026, раздел 170): текст, кто решил (`ai` — модель, `script` /
    `rule` — правило по коду, `auto` — шаблон названия, `consequence` — следствие новой привязки) и уверенность.
    У предложений до 08.12 объяснения модели к привязке не сохранялось — у новой модификации оно есть в
    комментарии, его и берём."""

    review = meta.get("review") if kind == "mod_field" else None
    if isinstance(review, dict) and review.get("reason"):
        return {"why": review["reason"], "why_by": review.get("source") or "ai", "why_confidence": review.get("confidence")}
    stored = meta.get("why") if isinstance(meta.get("why"), dict) else {}
    if stored.get("reason"):
        by = stored.get("by") or "ai"
        return {"why": stored["reason"], "why_by": by, "why_confidence": stored.get("confidence")}
    if kind == "mod_new" and isinstance(new_value, dict) and new_value.get("comment"):
        text_value = _COMMENT_PREFIX.sub("", str(new_value["comment"]).split("\n")[-1]).strip()
        if text_value:
            return {"why": text_value, "why_by": "ai", "why_confidence": None}
    if kind == "mapping" and meta.get("mapped_by") == MappedBy.AUTO.value:
        return {"why": f"Написание совпало с шаблоном названия «{meta.get('target_name') or '—'}» или с уже размеченным "
                       "написанием того же исполнения.", "why_by": "auto", "why_confidence": None}
    return {"why": None, "why_by": None, "why_confidence": None}


_DIFF_FIELDS = ("phase", "design", "interface", "mpi_years", "smart_890", "in_rpp")
_DIFF_LABELS = {"phase": "Тип ПУ", "design": "Исполнение", "interface": "Интерфейс", "mpi_years": "МПИ",
                "smart_890": "ПП 890", "in_rpp": "РПП"}


def _type_label(kind: str, change: str) -> str:
    if kind == "mod_new":
        return "Новая модификация"
    if kind == "mapping":
        return "Привязка написания" if change == "fill" else "Перенос написания"
    if kind == "mod_field":
        return "Заполнение характеристики" if change == "fill" else "Исправление характеристики"
    return "Заполнение у написания" if change == "fill" else "Исправление у написания"


def _attrs_diff(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """Характеристики, которые у написания поменяются вместе с записью. РПП у новой записи неизвестен до
    ближайшего опроса ГИСП — не показываем, чтобы не пугать «да → нет»."""

    result = []
    for field in _DIFF_FIELDS:
        if field not in after:
            continue
        old, new = before.get(field), after.get(field)
        if field == "interface":
            same = normalize_interface(old or "") == normalize_interface(new or "")
        else:
            same = _same(old, new) or (_empty(old) and _empty(new))
        if same:
            continue
        shown = (lambda v: None if v is None else ("в реестре" if v else "нет")) if field == "in_rpp" else \
            (lambda v, f=field: _display(f, v))
        result.append({"field": field, "label": _DIFF_LABELS[field], "old": shown(old), "new": shown(new)})
    return result


def _display(field: str | None, value: Any) -> str | None:
    if value is None:
        return None
    if field == "design":
        return None if value == "nd" else DESIGN_LABELS.get(value, value)
    if field == "smart_890" or isinstance(value, bool):
        return "соответствует" if value else "не соответствует"
    if field == "mpi_years":
        return f"{value} лет"
    return str(value) if not _empty(value) else None


def listing(db: Session, *, run_id: int | None = None, type_id: int | None = None, status: str = "pending") -> dict[str, Any]:
    """Предложения, сгруппированные по типу и модификации (новой или существующей), тяжёлые — первыми."""

    conditions = ["p.status = :s"]
    params: dict[str, Any] = {"s": status}
    if run_id is not None:
        conditions.append("p.run_id = :r")
        params["r"] = run_id
    if type_id is not None:
        conditions.append("p.type_id = :t")
        params["t"] = type_id
    rows = db.execute(
        text(
            "SELECT p.*, t.mit_number, t.notation, f.name AS manufacturer, v.modification_id AS variant_mod, "
            "v.interface AS variant_interface "
            "FROM meter_market_proposals p JOIN meter_market_types t ON t.id = p.type_id "
            "LEFT JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id "
            "LEFT JOIN meter_market_variants v ON v.id = p.target_id AND p.kind IN ('mapping', 'variant_field') "
            f"WHERE {' AND '.join(conditions)} ORDER BY p.type_id, p.weight DESC, p.id LIMIT 5000"
        ),
        params,
    ).mappings().all()
    mod_names = {
        r[0]: r[1] for r in db.execute(
            text("SELECT id, name FROM meter_market_modifications WHERE id = ANY(:ids)"),
            {"ids": list({r["variant_mod"] for r in rows if r["variant_mod"]} | {r["target_id"] for r in rows if r["kind"] == "mod_field"})},
        ).all()
    }
    # Что меняет перенос написания (раздел 174): характеристики старой и новой записи — из справочника, у новой
    # модификации — из её предложения. Аналитик видел только «имя → имя» и не понимал, что исправляется.
    mapping_rows = [r for r in rows if r["kind"] == "mapping"]
    mod_ids = {(r["meta"] or {}).get(k) for r in mapping_rows for k in ("old_id", "target_id")} - {None}
    mod_attrs = {
        row["id"]: dict(row) for row in db.execute(
            text(f"SELECT id, {', '.join(_DIFF_FIELDS)} FROM meter_market_modifications WHERE id = ANY(:ids)"),
            {"ids": list(mod_ids)},
        ).mappings()
    } if mod_ids else {}
    new_mods = {(r["type_id"], r["new_key"]): r["new_value"] or {} for r in rows if r["kind"] == "mod_new"}
    junk = naming.junk_ids(db, list({r["type_id"] for r in mapping_rows})) if mapping_rows else set()
    # Интерфейс в отчёте — сначала у написания (раздел 122): его же правка из этого запуска, иначе нынешний.
    spelling_interface = {r["target_id"]: r["new_value"] for r in rows if r["kind"] == "variant_field" and r["field"] == "interface"}
    types: dict[int, dict[str, Any]] = {}
    for r in rows:
        entry = types.setdefault(r["type_id"], {
            "type_id": r["type_id"], "mit_number": r["mit_number"], "notation": r["notation"],
            "manufacturer": r["manufacturer"], "groups": {}, "count": 0, "weight": 0,
        })
        meta = r["meta"] or {}
        if r["kind"] == "mod_new":
            group_key, group_label, group_new = f"new:{r['new_key']}", r["label"], True
        elif r["kind"] == "mod_field":
            group_key, group_label, group_new = f"mod:{r['target_id']}", mod_names.get(r["target_id"], r["label"]), False
        elif r["kind"] == "mapping":
            if meta.get("target_key"):
                group_key, group_label, group_new = f"new:{meta['target_key']}", meta.get("target_name") or r["new_value"], True
            else:
                group_key, group_label, group_new = f"mod:{meta.get('target_id')}", meta.get("target_name") or r["new_value"], False
        else:
            mod_id = r["variant_mod"]
            group_key, group_label, group_new = (f"mod:{mod_id}", mod_names.get(mod_id, "Без модификации"), False) if mod_id \
                else ("none", "Без модификации", False)
        group = entry["groups"].setdefault(group_key, {"key": group_key, "label": group_label, "is_new": group_new,
                                                       "items": [], "weight": 0})
        review = meta.get("review") if r["kind"] != "mod_new" else None
        item = {
            "id": r["id"], "kind": r["kind"], "field": r["field"], "label": r["label"],
            "field_label": edits.FIELD_LABELS.get(r["field"] or "", "модификация") if r["kind"] != "mod_new" else "новая модификация",
            "old": _display(r["field"], r["old_value"]) if r["kind"] != "mod_new" else None,
            "new": _display(r["field"], r["new_value"]) if r["kind"] != "mod_new" else r["label"],
            "change": "fill" if r["kind"] == "mod_new" or _empty(r["old_value"]) else "change",
            "old_source": edits.SOURCE_LABELS.get(r["old_source"] or "", r["old_source"]),
            **_why(r["kind"], meta, r["new_value"]),
            "evidence": ((review or {}).get("evidence") or [])[:3] if isinstance(review, dict) else [],
            "confidence": (review or {}).get("confidence") if isinstance(review, dict) else None,
            "weight": r["weight"],
            "status": r["status"],
        }
        item["type_label"] = _type_label(r["kind"], item["change"])
        if r["kind"] == "mapping":
            before = mod_attrs.get(meta.get("old_id")) or {}
            after = mod_attrs.get(meta.get("target_id")) if meta.get("target_id") else \
                new_mods.get((r["type_id"], meta.get("target_key")), {})
            item["diff"] = _attrs_diff(before, after or {}) if before else []
            own = spelling_interface.get(r["target_id"], r["variant_interface"])
            if own:
                # Интерфейс написания главнее записи: от переноса он не меняется.
                item["diff"] = [d for d in item["diff"] if d["field"] != "interface"]
            item["old_junk"] = meta.get("old_id") in junk
        if r["kind"] == "mod_new":
            values = r["new_value"] or {}
            reviews = meta.get("review") or {}
            item["fields"] = [
                {"field": f, "label": edits.FIELD_LABELS.get(f, f), "value": _display(f, values.get(f)),
                 "why": (reviews.get(f) or {}).get("reason")}
                for f in MOD_FIELDS if _display(f, values.get(f))
            ]
            group["items"].insert(0, item)
        else:
            group["items"].append(item)
        # Вес группы — поверки модификации; у её привязок он тот же, поэтому берётся большее, а не сумма.
        if r["kind"] in ("mod_field", "mod_new"):
            group["mod_weight"] = max(group.get("mod_weight", 0), r["weight"])
        else:
            group["map_weight"] = group.get("map_weight", 0) + r["weight"]
        group["weight"] = max(group.get("mod_weight", 0), group.get("map_weight", 0))
        entry["count"] += 1
        entry["weight"] += r["weight"] if r["kind"] in ("mapping", "variant_field") else 0
    result = []
    for entry in types.values():
        for group in entry["groups"].values():
            # Привязка к новой модификации без своего объяснения — объяснение самой модификации.
            created = next((i for i in group["items"] if i["kind"] == "mod_new" and i["why"]), None)
            for item in group["items"]:
                if created and item["kind"] == "mapping" and not item["why"]:
                    item.update(why=created["why"], why_by=created["why_by"], why_confidence=created["why_confidence"])
        groups = sorted(entry["groups"].values(), key=lambda g: -g["weight"])
        result.append({**entry, "groups": groups})
    result.sort(key=lambda e: -e["weight"])
    total = sum(e["count"] for e in result)
    return {"types": result, "total": total,
            "fills": sum(1 for e in result for g in e["groups"] for i in g["items"] if i["change"] == "fill"),
            "changes": sum(1 for e in result for g in e["groups"] for i in g["items"] if i["change"] == "change")}
