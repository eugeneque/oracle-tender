"""«Аналитика → Рынок ПУ»: отчёт по поверкам ФГИС «Аршин» и его справочник (раздел 79
ARCHITECTURE.md). Раздел «Аналитика» — у ролей «Аналитик» и «Администратор» (проверка на
включении роутера, `require_analytics`); они же правят справочник."""

from __future__ import annotations

import io
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_admin, require_analytics
from app.db.session import get_db
from app.models.meter_market import MeterMarketManufacturer, MeterMarketModification, MeterMarketType
from app.models.user import User
from app.schemas.meter_market import (
    CodeEntryIn,
    ConfirmCodesIn,
    GroupIn,
    ManufacturerIn,
    ModificationFromVariantIn,
    ModificationIn,
    ThresholdsIn,
    TypeCreateIn,
    TypeIn,
    EditReason,
    ProposalDecisionIn,
    REASON_FIELDS,
    TypeSmartIn,
    TypesMarkupIn,
    TwinAlignIn,
    TwinDismissIn,
    VariantInterfaceIn,
    VariantSmartIn,
    VariantMapIn,
)
from app.services import meter_market_characteristics as characteristics
from app.services import meter_market_dictionary as dictionary
from app.services import meter_market_edits as edits
from app.services import meter_market_naming as naming
from app.services import meter_market_proposals as proposals
from app.services import meter_market_explain as explain
from app.services import meter_market_report as report
from app.services import meter_market_twins as twins
from app.services.audit import log_action
from app.services.meter_market_import import import_file

router = APIRouter(prefix="/meter-market", tags=["meter-market"])

SOURCE_NOTE = "по данным ФГИС «Аршин»"


def _edge(db: Session) -> date:
    edge = report.data_edge(db)
    if edge is None:
        raise HTTPException(
            status_code=409,
            detail="Поверки ФГИС «Аршин» ещё не загружены — отчёт появится после первой загрузки",
        )
    return edge


def _period(db: Session, value: str | None) -> report.Period:
    try:
        return report.parse_period(value, _edge(db))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _filters(
    manufacturer_id: int | None,
    design: str | None,
    phase: str | None,
    interface: str | None,
    smart: str | None = None,
    group: str | None = None,
) -> report.Filters:
    # «unknown» («ПП 890 не определено») убран 09.11.2026: статусы — yes, no и nodata («Нет
    # данных», с причиной в детализации); фильтра «нет данных» на экране нет.
    if smart not in (None, "yes", "no", "nodata"):
        raise HTTPException(status_code=422, detail="Соответствие ПП 890 — «соответствует», «не соответствует» или «нет данных»")
    return report.Filters(
        manufacturer_id=manufacturer_id, design=design, phase=phase, interface=interface, smart=smart, group=group
    )


# ── Отчёт ──────────────────────────────────────────────────────────────────────────────────


@router.get("/status")
def get_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    result = report.status(db)
    result["can_edit"] = dictionary.can_edit(user)
    return result


@router.get("/overview")
def get_overview(
    period: str | None = None,
    manufacturer_id: int | None = None,
    design: str | None = None,
    phase: str | None = None,
    interface: str | None = None,
    smart: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict[str, Any]:
    return report.overview(db, _period(db, period), _filters(manufacturer_id, design, phase, interface, smart))


@router.get("/designs")
def get_designs(phase: str | None = None, db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict[str, Any]:
    return report.designs_by_year(db, _edge(db), phase)


@router.get("/groups")
def get_groups(db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict[str, Any]:
    return report.groups_by_year(db, _edge(db))


@router.get("/localization")
def get_localization(
    requirement: int | None = None, db: Session = Depends(get_db), _: User = Depends(get_current_user)
) -> dict[str, Any]:
    return report.localization(db, _edge(db), requirement)


@router.get("/drill")
def get_drill(
    period: str | None = None,
    manufacturer_id: int | None = None,
    type_id: int | None = None,
    modification_id: int | None = None,
    unmapped_type_id: int | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return report.drill(
            db,
            _period(db, period),
            manufacturer_id=manufacturer_id,
            type_id=type_id,
            modification_id=modification_id,
            unmapped_type_id=unmapped_type_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/variants/{variant_id}/samples")
def get_samples(
    variant_id: int, period: str | None = None, db: Session = Depends(get_db), _: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    return report.variant_samples(db, variant_id, _period(db, period))


@router.get("/modifications/{modification_id}/samples")
def get_modification_samples(
    modification_id: int, period: str | None = None, db: Session = Depends(get_db), _: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    return report.modification_samples(db, modification_id, _period(db, period))


def _explain(
    db: Session,
    kind: str,
    period: str | None,
    manufacturer_id: int | None,
    design: str | None,
    phase: str | None,
    interface: str | None,
    smart: str | None,
    group: str | None,
    score: float | None,
    quarter: str | None,
    requirement: int | None,
    title: str | None,
) -> dict[str, Any]:
    if kind == "localization":
        if quarter is not None and not re.fullmatch(r"\d{4}-[1-4]", quarter):
            raise HTTPException(status_code=422, detail="Квартал — в виде 2026-3")
        return explain.attach_decodings(db, explain.explain_localization(
            db, _edge(db), manufacturer_id=manufacturer_id, score=score, quarter=quarter, requirement=requirement,
            title=title or "",
        ))
    return explain.attach_decodings(db, explain.explain_overview(
        db, _period(db, period), _filters(manufacturer_id, design, phase, interface, smart, group), title or ""
    ))


@router.get("/explain")
def get_explain(
    kind: str = Query("overview", pattern="^(overview|localization)$"),
    period: str | None = None,
    manufacturer_id: int | None = None,
    design: str | None = None,
    phase: str | None = None,
    interface: str | None = None,
    smart: str | None = None,
    group: str | None = None,
    score: float | None = None,
    quarter: str | None = None,
    requirement: int | None = None,
    title: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Детализация итогового числа: учтённые и исключённые позиции с причинами (09.11.2026)."""

    return _explain(db, kind, period, manufacturer_id, design, phase, interface, smart, group, score, quarter,
                    requirement, title)


@router.get("/explain.xlsx")
def export_explain(
    kind: str = Query("overview", pattern="^(overview|localization)$"),
    period: str | None = None,
    manufacturer_id: int | None = None,
    design: str | None = None,
    phase: str | None = None,
    interface: str | None = None,
    smart: str | None = None,
    group: str | None = None,
    score: float | None = None,
    quarter: str | None = None,
    requirement: int | None = None,
    title: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Response:
    result = _explain(db, kind, period, manufacturer_id, design, phase, interface, smart, group, score, quarter,
                      requirement, title)
    subtitle = f"{SOURCE_NOTE}, данные на {report.status(db)['edge_label']}"
    return _xlsx_response(explain.file_name(result), explain.to_xlsx(result, subtitle))


def _xlsx_response(filename: str, content: bytes) -> Response:
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/export.xlsx")
def export_table(
    table: str = Query(pattern="^(manufacturers|designs|phases|interfaces|designs_by_year|groups|localization|powerbi)$"),
    period: str | None = None,
    manufacturer_id: int | None = None,
    design: str | None = None,
    phase: str | None = None,
    interface: str | None = None,
    smart: str | None = None,
    requirement: int | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Response:
    """Любая таблица экрана — в Excel (раздел 8 ТЗ) с теми же фильтрами, что на экране."""

    edge = _edge(db)
    subtitle = f"{SOURCE_NOTE}, данные на {report.status(db)['edge_label']}"
    if table == "powerbi":
        p = _period(db, period)
        content = report.to_xlsx(
            f"Поверки ПУ ЭЭ для Power BI, {p.label}", subtitle, report.POWERBI_HEADER, report.powerbi_rows(db, p)
        )
        return _xlsx_response(f"Рынок ПУ — для Power BI — {p.label}.xlsx", content)
    if table in ("manufacturers", "designs", "phases", "interfaces"):
        p = _period(db, period)
        data = report.overview(db, p, _filters(manufacturer_id, design, phase, interface, smart))
        titles = {
            "manufacturers": "Производитель",
            "designs": "Исполнение",
            "phases": "Тип ПУ",
            "interfaces": "Интерфейс",
        }
        rows = [[r.get("name", r["key"]), r["count"], r["share"]] for r in data[table]]
        rows.append(["Всего", sum(r[1] for r in rows), 100.0 if rows else 0.0])
        content = report.to_xlsx(f"Поверки ПУ ЭЭ, {p.label}", subtitle, [titles[table], "Количество", "Доля, %"], rows)
        return _xlsx_response(f"Рынок ПУ — {titles[table]} — {p.label}.xlsx", content)
    if table in ("designs_by_year", "groups"):
        data = report.designs_by_year(db, edge, phase) if table == "designs_by_year" else report.groups_by_year(db, edge)
        children = "designs" if table == "designs_by_year" else "companies"
        child_name = "design" if table == "designs_by_year" else "name"
        years = data["years"]
        rows = []
        for row in data["rows"]:
            rows.append([row["name"], "", *[row["years"][y] for y in years], row["total"]])
            for child in row[children]:
                rows.append(["", child[child_name], *[child["years"][y] for y in years], child["total"]])
        rows.append(["Всего", "", *[data["totals"][y] for y in years], data["total"]])
        first = "Производитель" if table == "designs_by_year" else "Группа"
        second = "Исполнение" if table == "designs_by_year" else "Компания"
        title = "Исполнения и типы ПУ ЭЭ" if table == "designs_by_year" else "Поверка ПУ ЭЭ по группам компаний"
        content = report.to_xlsx(f"{title}, {data['label']}", subtitle, [first, second, *map(str, years), "Всего"], rows)
        return _xlsx_response(f"{title}.xlsx", content)
    data = report.localization(db, edge, requirement)
    quarters = data["quarters"]
    rows = []
    for row in data["rows"]:
        rows.append([row["name"], "", *[row["quarters"][q] for q in quarters], row["total"]])
        for score in row["scores"]:
            rows.append(["", score["score"], *[score["quarters"][q] for q in quarters], score["total"]])
    rows.append(["Всего", "", *[data["totals"][q] for q in quarters], data["total"]])
    header = ["Производитель", "Баллы", *[f"{q.split('-')[1]} кв. {q.split('-')[0]}" for q in quarters], "Всего"]
    content = report.to_xlsx("Локализованные ПУ ЭЭ по поверкам", subtitle, header, rows)
    return _xlsx_response("Рынок ПУ — локализация.xlsx", content)


# ── Справочник ─────────────────────────────────────────────────────────────────────────────


@router.get("/unmapped")
def get_unmapped(
    type_id: int | None = None, db: Session = Depends(get_db), _: User = Depends(get_current_user)
) -> dict[str, Any]:
    return dictionary.unmapped_queue(db, type_id=type_id)


@router.post("/remap")
def post_remap(db: Session = Depends(get_db), user: User = Depends(require_analytics)) -> dict[str, Any]:
    """Пересвести неразмеченные написания по всем типам (20.11.2026): после выкладки новых правил
    разметки или правки справочника, без загрузки Excel. Ручная разметка не трогается."""

    # Предпросмотр (раздел 161): шаблоны работают в песочнице, привязки — предложениями.
    run = proposals.start_run(db, kind="remap", label="Пересчёт разметки по шаблонам и уборка полных обозначений", user_id=user.id)
    type_ids = list(db.execute(text("SELECT id FROM meter_market_types")).scalars())
    # Заодно уборка полных обозначений вместо модификаций (раздел 172): их написания — к записям аналитика.
    stats = proposals.preview(db, run.id, type_ids, lambda session: {
        "merged": naming.merge(session)["merge_variants"], "remapped": dictionary.remap_auto(session),
    })
    proposals.finish_run(db, run.id, stats=stats)
    log_action(
        db,
        component="meter_market",
        action="remap_variants",
        result="success",
        details=f"предложено {stats['proposals']}",
        user_id=user.id,
    )
    db.commit()
    return {"remapped": stats["remapped"], "run_id": run.id, "proposals": stats["proposals"]}


@router.put("/variants/{variant_id}")
def put_variant(
    variant_id: int,
    payload: VariantMapIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_analytics),
) -> dict[str, Any]:
    before = edits.snapshot_variant(db, variant_id)
    variant = dictionary.map_variant(db, variant_id, modification_id=payload.modification_id)
    same = dictionary.map_same_key(db, variant) if payload.apply_same_key else 0
    edits.record(db, user_id=user.id, action="variant_map", before=before, after=edits.snapshot_variant(db, variant_id),
                 reason=payload.reason, reason_kind=payload.reason_kind, what="привязку обозначения к модификации",
                 extra={"same_key_mapped": same})
    log_action(
        db,
        component="meter_market",
        action="map_variant",
        result="success",
        details=f"«{variant.raw}» → модификация {payload.modification_id}; тем же ключом — ещё {same}",
        user_id=user.id,
    )
    db.commit()
    return {"id": variant.id, "modification_id": variant.modification_id, "same_key_mapped": same}


@router.put("/variants/{variant_id}/smart")
def put_variant_smart(
    variant_id: int,
    payload: VariantSmartIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_analytics),
) -> dict[str, Any]:
    """Ручное решение ПП 890 по одному написанию (главнее правила по протоколу и модификации)."""

    twins = _following_twins(db, variant_id, "smart_890", payload.smart_890)
    before = edits.snapshot_variant(db, variant_id)
    variant = dictionary.set_variant_smart(db, variant_id, payload.smart_890)
    edits.record(db, user_id=user.id, action="variant_smart", before=before, after=edits.snapshot_variant(db, variant_id),
                 reason=payload.reason, reason_kind=payload.reason_kind, what="ПП 890 обозначения")
    spread = _spread_to_twins(db, user, variant_id, "smart_890", payload.smart_890, twins, payload)
    if payload.smart_890 is None:
        dictionary.reapply_after_reset(db, variant.type_id, "smart_890")
    db.refresh(variant)
    log_action(
        db,
        component="meter_market",
        action="variant_smart_890",
        result="success",
        details=f"«{variant.raw}»: {payload.smart_890}" + (f"; тем же обозначением — ещё {spread}" if spread else ""),
        user_id=user.id,
    )
    db.commit()
    return {"id": variant.id, "smart_890": variant.smart_890, "source": variant.smart_890_source, "twins_changed": spread}


def _following_twins(db: Session, variant_id: int, field: str, value: Any) -> list[dict[str, Any]]:
    """Написания того же обозначения, которым достанется решение (раздел 189); снять — только у тех, где оно стояло."""

    twins = [t for t in dictionary.variant_twins(db, variant_id, field) if t["follows"]]
    if value is None:
        twins = [t for t in twins if t["own_source"] == "manual"]
    return twins


def _spread_to_twins(
    db: Session, user: User, variant_id: int, field: str, value: Any, twins: list[dict[str, Any]], payload: Any
) -> int:
    """То же решение — написаниям того же обозначения, каждое в журнал правок с той же причиной."""

    changed = 0
    for twin in twins:
        before = edits.snapshot_variant(db, twin["id"])
        if field == "interface":
            dictionary.set_variant_interface(db, twin["id"], value)
            action, what = "variant_interface", "интерфейс обозначения"
        else:
            dictionary.set_variant_smart(db, twin["id"], value)
            action, what = "variant_smart", "ПП 890 обозначения"
        entry = edits.record(db, user_id=user.id, action=action, before=before, after=edits.snapshot_variant(db, twin["id"]),
                             reason=payload.reason, reason_kind=payload.reason_kind, what=what,
                             extra={"twin_of": variant_id})
        changed += entry is not None
    return changed


@router.put("/variants/{variant_id}/interface")
def put_variant_interface(
    variant_id: int,
    payload: VariantInterfaceIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_analytics),
) -> dict[str, Any]:
    """Согласование интерфейса написания: подтвердить/исправить (главнее таблицы кодов и модификации) или снять."""

    twins = _following_twins(db, variant_id, "interface", payload.interface)
    before = edits.snapshot_variant(db, variant_id)
    variant = dictionary.set_variant_interface(db, variant_id, payload.interface)
    # На согласовании: выбрать не то, что предлагал код, — тоже исправление системы, нужна причина (раздел 160).
    suggested = ((before or {}).get("meta", {}).get("interface") or {}).get("suggested")
    if suggested and variant.interface and variant.interface != suggested and len((payload.reason or "").strip()) < edits.REASON_MIN_CHARS:
        raise edits.ReasonRequired(f"интерфейс: по коду предлагалось «{suggested}»")
    edits.record(db, user_id=user.id, action="variant_interface", before=before, after=edits.snapshot_variant(db, variant_id),
                 reason=payload.reason, reason_kind=payload.reason_kind, what="интерфейс обозначения")
    spread = _spread_to_twins(db, user, variant_id, "interface", payload.interface, twins, payload)
    if payload.interface is None:
        dictionary.reapply_after_reset(db, variant.type_id, "interface")
    db.refresh(variant)  # после пересчёта правилами — значение строки свежее
    log_action(
        db,
        component="meter_market",
        action="variant_interface",
        result="success",
        details=f"«{variant.raw}»: {payload.interface}" + (f"; тем же обозначением — ещё {spread}" if spread else ""),
        user_id=user.id,
    )
    db.commit()
    return {
        "twins_changed": spread,
        "id": variant.id,
        "interface": variant.interface,
        "source": variant.interface_source,
        "review": variant.interface_review,
        "suggested": variant.interface_suggested,
    }


@router.get("/variants/{variant_id}/edit-scope")
def get_variant_edit_scope(
    variant_id: int, field: str = Query(...), db: Session = Depends(get_db), _: User = Depends(get_current_user)
) -> dict[str, Any]:
    """Кого изменит правка ПП 890 или интерфейса: только обозначение или вся модификация (окно правки, 07.12.2026)."""

    return dictionary.edit_scope(db, variant_id, field)


@router.get("/types/{type_id}/code-preview")
def get_code_preview(
    type_id: int, raw: str | None = None, db: Session = Depends(get_db), _: User = Depends(get_current_user)
) -> dict[str, Any]:
    """Как справочник расшифровки кодов читает обозначения типа и понят ли каждый код (07.12.2026)."""

    return dictionary.code_preview(db, type_id, raw)


@router.get("/interface-review")
def get_interface_review(
    type_id: int | None = None, db: Session = Depends(get_db), _: User = Depends(get_current_user)
) -> dict[str, Any]:
    return dictionary.interface_review_queue(db, type_id=type_id)


@router.get("/twins")
def get_twins(type_id: int | None = None, db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict[str, Any]:
    """Расхождения у одинаковых обозначений (раздел 166): одно обозначение — разные значения в отчёте."""

    return twins.queue(db, type_id=type_id)


@router.post("/twins/dismiss")
def post_twin_dismiss(payload: TwinDismissIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)) -> dict[str, Any]:
    twins.dismiss(db, type_id=payload.type_id, key=payload.key, reason=payload.reason, user_id=user.id)
    log_action(db, component="meter_market", action="twin_dismiss", result="success",
               details=f"тип {payload.type_id}, «{payload.key}»: {payload.reason[:200]}", user_id=user.id)
    db.commit()
    return {"ok": True}


@router.post("/twins/align")
def post_twin_align(payload: TwinAlignIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)) -> dict[str, Any]:
    """Значение большинства — остальным написаниям группы, как решение аналитика: каждое — в журнал правок с
    одной общей причиной (правка заполненного без причины → 422, фронт спросит и повторит)."""

    group = twins.find(db, payload.type_id, payload.key)
    value, targets = twins.targets(group, payload.field, payload.source_variant_id)
    for variant in targets:
        before = edits.snapshot_variant(db, variant["id"])
        if payload.field == "interface":
            dictionary.set_variant_interface(db, variant["id"], value or "н/д")
            what, action = "интерфейс обозначения", "variant_interface"
        elif payload.field == "smart_890":
            dictionary.set_variant_smart(db, variant["id"], value)
            what, action = "ПП 890 обозначения", "variant_smart"
        else:
            dictionary.map_variant(db, variant["id"], modification_id=value)
            what, action = "привязку обозначения к модификации", "variant_map"
        edits.record(db, user_id=user.id, action=action, before=before, after=edits.snapshot_variant(db, variant["id"]),
                     reason=payload.reason, reason_kind=payload.reason_kind, what=what,
                     extra={"twin_key": payload.key})
    log_action(db, component="meter_market", action="twin_align", result="success",
               details=f"тип {payload.type_id}, «{payload.key}»: {payload.field} → {value} ({len(targets)} написаний)",
               user_id=user.id)
    db.commit()
    label = twins.value_label(group, payload.field, value)
    return {"changed": len(targets), "value": label}


@router.get("/types/{type_id}/interface-codes/draft")
def get_interface_codes_draft(
    type_id: int, db: Session = Depends(get_db), _: User = Depends(require_analytics)
) -> dict[str, Any]:
    return {"draft": dictionary.interface_codes_draft(db, type_id)}


@router.get("/types")
def get_types(
    review_status: str | None = None,
    search: str | None = None,
    manufacturer_id: int | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    return dictionary.types(db, review_status=review_status, search=search, manufacturer_id=manufacturer_id)


@router.post("/types")
def post_type(
    payload: TypeCreateIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    meter_type = dictionary.create_type(db, payload.model_dump())
    log_action(
        db,
        component="meter_market",
        action=f"create_type:{meter_type.mit_number}",
        result="success",
        details=str(payload.model_dump(mode="json")),
        user_id=user.id,
    )
    db.commit()
    return {
        "id": meter_type.id,
        "mit_number": meter_type.mit_number,
        "manufacturer_id": meter_type.manufacturer_id,
        "notation": meter_type.notation,
        "title": meter_type.title,
        "review_status": meter_type.review_status,
        "in_report": meter_type.in_report,
        "code_entries": 0,
    }


@router.get("/types/{type_id}/code-entries")
def get_code_entries(
    type_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    return dictionary.code_entries(db, type_id)


@router.post("/types/{type_id}/code-entries")
def post_code_entry(
    type_id: int, payload: CodeEntryIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    before_state = dictionary.variant_state(db, type_id)
    entry = dictionary.save_code_entry(db, payload.model_dump(exclude=REASON_FIELDS), type_id=type_id, reapply=False)
    edits.record(db, user_id=user.id, action="code_entry_add", before=None, after=edits.snapshot_code_entry(db, entry.id),
                 reason=payload.reason, reason_kind=payload.reason_kind, what="расшифровку кода", require=False,
                 extra={"code": entry.code})
    dictionary.reapply_codebook(db, entry.type_id)  # после журнала: запись уже «своя» (раздел 190)
    effect = dictionary.code_effect(db, entry.type_id, entry.code, before_state)  # что сделала правка (раздел 191)
    log_action(
        db,
        component="meter_market",
        action=f"create_code_entry:{entry.type_id}",
        result="success",
        details=f"{entry.code} — {entry.meaning}",
        user_id=user.id,
    )
    db.commit()
    return {"id": entry.id, "type_id": entry.type_id, "code": entry.code, "meaning": entry.meaning, "effect": effect}


@router.put("/code-entries/{entry_id}")
def put_code_entry(
    entry_id: int, payload: CodeEntryIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    before = edits.snapshot_code_entry(db, entry_id)
    before_state = dictionary.variant_state(db, before["type_id"]) if before and before.get("type_id") else {}
    entry = dictionary.save_code_entry(db, payload.model_dump(exclude=REASON_FIELDS), entry_id=entry_id, reapply=False)
    edits.record(db, user_id=user.id, action="code_entry_edit", before=before, after=edits.snapshot_code_entry(db, entry.id),
                 reason=payload.reason, reason_kind=payload.reason_kind, what="расшифровку кода",
                 extra={"code": entry.code})  # чья запись — `ownership.own_code_entries` (раздел 190)
    dictionary.reapply_codebook(db, entry.type_id)
    effect = dictionary.code_effect(db, entry.type_id, entry.code, before_state)
    log_action(
        db,
        component="meter_market",
        action=f"update_code_entry:{entry.type_id}",
        result="success",
        details=f"{entry.code} — {entry.meaning}",
        user_id=user.id,
    )
    db.commit()
    return {"id": entry.id, "type_id": entry.type_id, "code": entry.code, "meaning": entry.meaning, "effect": effect}


@router.delete("/code-entries/{entry_id}")
def delete_code_entry(
    entry_id: int,
    reason: str | None = Query(default=None, max_length=2000),
    reason_kind: str | None = Query(default=None, max_length=20),
    db: Session = Depends(get_db),
    user: User = Depends(require_analytics),
) -> dict[str, Any]:
    before = edits.snapshot_code_entry(db, entry_id)
    before_state = dictionary.variant_state(db, before["type_id"]) if before and before.get("type_id") else {}
    entry = dictionary.delete_code_entry(db, entry_id)
    edits.record(db, user_id=user.id, action="code_entry_delete", before=before, after=None,
                 reason=reason, reason_kind=reason_kind, what="расшифровку кода (удаление)")
    log_action(
        db,
        component="meter_market",
        action=f"delete_code_entry:{entry.type_id}",
        result="success",
        details=f"{entry.code} — {entry.meaning}",
        user_id=user.id,
    )
    effect = dictionary.code_effect(db, entry.type_id, None, before_state)
    db.commit()
    return {"id": entry_id, "effect": effect}


@router.patch("/types/{type_id}")
def patch_type(
    type_id: int, payload: TypeIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    before = edits.snapshot_type(db, type_id)
    si_type = dictionary.update_type(db, type_id, payload.model_dump(exclude_unset=True, exclude=REASON_FIELDS))
    edits.record(db, user_id=user.id, action="type", before=before, after=edits.snapshot_type(db, type_id),
                 reason=payload.reason, reason_kind=payload.reason_kind, what="настройку типа СИ")
    log_action(
        db,
        component="meter_market",
        action=f"update_type:{si_type.mit_number}",
        result="success",
        details=str(payload.model_dump(exclude_unset=True, exclude=REASON_FIELDS, mode="json")),
        user_id=user.id,
    )
    db.commit()
    return {"id": si_type.id, "in_report": si_type.in_report, "review_status": si_type.review_status,
            "codes_confirmed": si_type.codes_confirmed}


@router.post("/types/{type_id}/confirm-codes")
def post_confirm_codes(
    type_id: int, payload: ConfirmCodesIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    """Отметить «Расшифровку кодов» проверенной, кроме выбранных обозначений (16.12.2026, раздел 201).

    Отметка — подтверждение, а не исправление системы: причина у неё по желанию (раньше без причины кнопка была
    неактивна, и «всё верно» нажать было нельзя). Обозначения, где код дал неверно, получают интерфейс модификации
    решением аналитика — здесь причина обязательна: «что не так» с расшифровкой увидит и ИИ-разметка."""

    keep = sorted(set(payload.keep_modification))
    if keep and len((payload.reason or "").strip()) < edits.REASON_MIN_CHARS:
        raise edits.ReasonRequired("интерфейс обозначений, где расшифровка неверна")
    befores = {vid: edits.snapshot_variant(db, vid) for vid in keep}
    kept = dictionary.keep_modification_interface(db, type_id, keep)
    for vid, _ in kept:
        edits.record(db, user_id=user.id, action="variant_interface", before=befores[vid],
                     after=edits.snapshot_variant(db, vid), reason=payload.reason, reason_kind=payload.reason_kind,
                     what="интерфейс обозначения", require=False)
    before = edits.snapshot_type(db, type_id)
    si_type = dictionary.update_type(db, type_id, {"codes_confirmed": True})
    edits.record(db, user_id=user.id, action="type", before=before, after=edits.snapshot_type(db, type_id),
                 reason=payload.reason, reason_kind=payload.reason_kind, what="настройку типа СИ", require=False)
    log_action(
        db,
        component="meter_market",
        action=f"confirm_codes:{si_type.mit_number}",
        result="success",
        details=f"расшифровка проверена; интерфейс модификации оставлен у {len(kept)} обозначений",
        user_id=user.id,
    )
    db.commit()
    return {"id": si_type.id, "codes_confirmed": si_type.codes_confirmed, "kept_modification": len(kept)}


@router.post("/types/{type_id}/smart")
def post_type_smart(
    type_id: int, payload: TypeSmartIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    """Отметить «соответствует ПП 890» сразу все модификации типа."""

    si_type = db.get(MeterMarketType, type_id)
    if si_type is None:
        raise HTTPException(status_code=404, detail="Тип не найден")
    decided = db.execute(text("SELECT count(*) FROM meter_market_modifications WHERE type_id = :t AND smart_890 IS NOT NULL"),
                         {"t": type_id}).scalar()
    changed = dictionary.set_type_smart(db, type_id, payload.smart_890)
    if changed:
        edits.record(db, user_id=user.id, action="type_smart",
                     before={"type_id": type_id, "values": {"smart_890_all": "по модификациям" if decided else None},
                             "context": edits.snapshot_type(db, type_id)["context"]},
                     after={"type_id": type_id, "values": {"smart_890_all": payload.smart_890}},
                     reason=payload.reason, reason_kind=payload.reason_kind, what="ПП 890 всех модификаций типа",
                     extra={"modifications_changed": changed})
    log_action(
        db,
        component="meter_market",
        action=f"type_smart_890:{si_type.mit_number}",
        result="success",
        details=f"{payload.smart_890}: модификаций {changed}",
        user_id=user.id,
    )
    db.commit()
    return {"changed": changed}


_markup_running: set[int] = set()
_catalog_jobs: dict[str, dict[str, Any]] = {}


def _job_start(key: str, label: str, *, total: int | None = None, run_id: int | None = None) -> None:
    """`run_id` — запуск предпросмотра (раздел 161) с первой секунды, а не только в итоге: карточка задачи
    показывает его предложения по мере готовности типов, как «Задачи → Предложения ИИ» (08.12.2026)."""

    _catalog_jobs[key] = {
        "key": key,
        "label": label,
        "run_id": run_id,
        "state": "running",
        "result": None,
        "error": None,
        "progress": {"current": 0, "total": total, "mit_number": None, "failed": 0},
        "started_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def _job_progress(
    key: str,
    *,
    current: int,
    total: int,
    mit_number: str | None,
    failed: int,
    notation: str | None = None,
    step: int | None = None,
    steps: int | None = None,
) -> None:
    """`step`/`steps` — пачки написаний текущего типа (08.12.2026): полоса движется внутри типа, а не стоит
    по десять минут на «1 из 4»; `notation` — чтобы вместо «65634-16» было видно «МИРТЕК-32-РУ»."""

    job = _catalog_jobs.get(key)
    if job is None:
        return
    job["progress"] = {
        "current": current, "total": total, "mit_number": mit_number, "notation": notation,
        "failed": failed, "step": step, "steps": steps,
    }
    job["updated_at"] = datetime.now(timezone.utc).isoformat()


def _job_finish(key: str, *, result: Any = None, error: str | None = None) -> None:
    if isinstance(result, dict) and isinstance(result.get("errors"), list):
        result = {**result, "errors_total": len(result["errors"]), "errors": result["errors"][:50]}
    previous = _catalog_jobs.get(key, {"key": key})
    if previous.get("cancel_requested"):
        error = "Остановлено пользователем"
    _catalog_jobs[key] = {
        **previous,
        "state": "error" if error else "done",
        "result": result,
        "error": error,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
    }


def _finishing_run(work: Any, run_id: int, key: str) -> Any:
    """Обёртка фоновой разметки: после неё запуск предпросмотра закрывается с итогом задания (раздел 161)."""

    def wrapped() -> None:
        try:
            work()
        finally:
            from app.db.session import SessionLocal

            job = _catalog_jobs.get(key) or {}
            try:
                with SessionLocal() as session:
                    proposals.finish_run(session, run_id, stats=job.get("result") or {}, failed=job.get("state") == "error")
                    session.commit()
            except Exception as exc:  # noqa: BLE001 - итог запуска не должен ронять поток
                logger.warning(f"Рынок ПУ: не удалось закрыть запуск предпросмотра {run_id}: {exc}")

    return wrapped


@router.get("/catalog-jobs")
def get_catalog_jobs(_: User = Depends(get_current_user)) -> list[dict[str, Any]]:
    return sorted(_catalog_jobs.values(), key=lambda item: item["key"])


@router.post("/catalog-jobs/{job_key}/cancel")
def cancel_catalog_job(job_key: str, db: Session = Depends(get_db), _: User = Depends(require_analytics)) -> dict[str, Any]:
    """Остановить пакетную задачу после текущего типа с сохранением частичного результата."""

    job = _catalog_jobs.get(job_key)
    if job is None:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    if job["state"] != "running":
        raise HTTPException(status_code=409, detail="Задача уже завершена")
    job["cancel_requested"] = True
    result = job.get("result") or {"types": 0, "script": 0, "mapped": 0, "created": 0, "corrected": 0, "without_description": 0, "failed": 0, "errors": []}
    _job_finish(job_key, result=result, error="Остановлено пользователем")
    return _catalog_jobs[job_key]


@router.post("/types/markup")
def post_types_markup(
    payload: TypesMarkupIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    """Полная или выборочная разметка таблицы приборов, последовательно в одном фоновом задании."""

    import threading

    from app.db.session import SessionLocal
    from app.services import meter_market_markup

    if payload.type_ids is None:
        manufacturer = db.get(MeterMarketManufacturer, payload.manufacturer_id) if payload.manufacturer_id is not None else None
        if payload.manufacturer_id is not None and manufacturer is None:
            raise HTTPException(status_code=404, detail="Производитель не найден")
        manufacturer_sql = "t.manufacturer_id = :manufacturer_id" if manufacturer is not None else "TRUE"
        missing_sql = (
            f"SELECT id FROM meter_market_types t WHERE {manufacturer_sql} AND ("
            + ("EXISTS (SELECT 1 FROM meter_market_variants v WHERE v.type_id = t.id AND v.modification_id IS NULL) "
               "OR EXISTS (SELECT 1 FROM meter_market_modifications m WHERE m.type_id = t.id AND "
               "(m.phase IS NULL OR m.design = 'nd' OR m.interface IS NULL OR m.interface = 'н/д')) "
               "OR EXISTS (SELECT 1 FROM meter_market_modifications m JOIN meter_market_modification_attribute_reviews r "
               "ON r.modification_id = m.id AND r.status = 'unresolved' WHERE m.type_id = t.id)) "
               "ORDER BY mit_number")
            if payload.only_missing
            else f"SELECT id FROM meter_market_types t WHERE {manufacturer_sql} ORDER BY mit_number"
        )
        type_ids = [row[0] for row in db.execute(text(missing_sql), {"manufacturer_id": payload.manufacturer_id}).all()]
        scope = "весь справочник с незаполненными характеристиками" if payload.only_missing else "весь справочник"
        if manufacturer is not None:
            scope = f"{manufacturer.name}: " + ("незаполненные характеристики" if payload.only_missing else "полный опрос")
    else:
        type_ids = [row[0] for row in db.execute(
            text("SELECT id FROM meter_market_types WHERE id = ANY(:ids) ORDER BY mit_number"), {"ids": payload.type_ids}
        ).all()]
        if len(type_ids) != len(set(payload.type_ids)):
            raise HTTPException(status_code=404, detail="Один или несколько выбранных типов не найдены")
        scope = f"выбрано типов: {len(type_ids)}"
    if not type_ids:
        raise HTTPException(status_code=422, detail="Нет типов для разметки")
    if any(key.startswith("batch-markup:") and job["state"] == "running" for key, job in _catalog_jobs.items()):
        raise HTTPException(status_code=409, detail="Пакетная разметка уже идёт — дождитесь её завершения")
    key = f"batch-markup:{uuid.uuid4().hex[:12]}"
    log_action(db, component="meter_market", action="types_markup", result="success", details=scope, user_id=user.id)
    run_id = proposals.start_run(db, kind="markup", label=f"ИИ-разметка: {scope}", user_id=user.id).id
    db.commit()

    def work() -> None:
        from app.services.ai_provider_service import AiNotConfiguredError, AiQuotaExceededError

        total: dict[str, Any] = {"types": 0, "script": 0, "mapped": 0, "created": 0, "corrected": 0, "without_description": 0,
                                 "failed": 0, "errors": [], "proposals": 0, "run_id": run_id}
        try:
            with SessionLocal() as session:
                for index, type_id in enumerate(type_ids, start=1):
                    if _catalog_jobs.get(key, {}).get("cancel_requested"):
                        _job_finish(key, result=total, error="Остановлено пользователем")
                        return
                    meter_type = session.get(MeterMarketType, type_id)
                    notation = meter_type.notation

                    def chunk_progress(step: int, steps: int, index: int = index, meter_type: MeterMarketType = meter_type,
                                       notation: str | None = notation) -> None:
                        _job_progress(key, current=index - 1, total=len(type_ids), mit_number=meter_type.mit_number,
                                      failed=total["failed"], notation=notation, step=step, steps=steps)

                    _job_progress(key, current=index - 1, total=len(type_ids), mit_number=meter_type.mit_number,
                                  failed=total["failed"], notation=notation)
                    try:
                        if not characteristics.description_text(session, meter_type):
                            characteristics.refresh_description(session, meter_type)
                            session.commit()
                        stats = proposals.preview(
                            session, run_id, [type_id],
                            lambda sandbox, tid=type_id, report=chunk_progress: meter_market_markup.markup_type(
                                sandbox, sandbox.get(MeterMarketType, tid), recheck=True, include_modifications=True,
                                cell_mode=payload.cell_mode, on_progress=report,
                                should_stop=lambda: bool(_catalog_jobs.get(key, {}).get("cancel_requested")),
                            ),
                        )
                        session.commit()
                        total["types"] += 1
                        total["proposals"] += stats.get("proposals", 0)
                        for field in ("script", "mapped", "created", "corrected", "failed"):
                            total[field] += stats.get(field, 0)
                        logger.info(f"Рынок ПУ, пакетная разметка {meter_type.mit_number}: {stats}")
                        if stats.get("failed") and not stats.get("stopped"):
                            total["errors"].append(
                                f"{notation or meter_type.mit_number} ({meter_type.mit_number}): не размечено пачек — {stats['failed']} "
                                f"(по {meter_market_markup.CHUNK} написаний; причина — в «Логирование → Ошибки ИИ»)"
                            )
                        _job_progress(key, current=index, total=len(type_ids), mit_number=meter_type.mit_number, failed=total["failed"])
                        if stats.get("stopped"):
                            total["errors"].append(f"{meter_type.mit_number}: ответ модели оборван по лимиту токенов")
                            _job_finish(key, result=total, error="ИИ обрывает ответ по лимиту токенов. Разметка остановлена, обработанные типы сохранены.")
                            return
                    except characteristics.DescriptionUnavailableError as exc:
                        session.rollback()
                        total["without_description"] += 1
                        logger.info(f"Рынок ПУ, описание {meter_type.mit_number} пропущено: {exc}")
                        _job_progress(key, current=index, total=len(type_ids), mit_number=meter_type.mit_number, failed=total["failed"])
                    except (AiNotConfiguredError, AiQuotaExceededError) as exc:
                        session.rollback()
                        _job_finish(key, result=total, error=str(exc))
                        return
                    except Exception as exc:  # noqa: BLE001 - остальные типы продолжают разметку
                        session.rollback()
                        total["failed"] += 1
                        total["errors"].append(f"{meter_type.mit_number}: {exc}")
                        _job_progress(key, current=index, total=len(type_ids), mit_number=meter_type.mit_number, failed=total["failed"])
            _job_finish(key, result=total)
        except Exception as exc:  # noqa: BLE001
            _job_finish(key, error=str(exc))

    _job_start(key, f"ИИ-разметка: {scope}", total=len(type_ids), run_id=run_id)
    threading.Thread(target=_finishing_run(work, run_id, key), name=key, daemon=True).start()
    return {"started": True, "job": key, "types": len(type_ids)}


@router.post("/types/{type_id}/markup")
def post_type_markup(
    type_id: int,
    refresh: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(require_analytics),
) -> dict[str, Any]:
    """Обновить описание при необходимости и расшифровать тип скриптом, затем ИИ."""

    import threading

    from loguru import logger

    from app.db.session import SessionLocal
    from app.services import meter_market_markup

    si_type = db.get(MeterMarketType, type_id)
    if si_type is None:
        raise HTTPException(status_code=404, detail="Тип не найден")
    if type_id in _markup_running:
        raise HTTPException(status_code=409, detail="Расшифровка этого типа уже идёт — дождитесь окончания")
    log_action(db, component="meter_market", action=f"type_markup:{si_type.mit_number}", result="success", user_id=user.id)
    run_id = proposals.start_run(
        db, kind="markup", label=f"Разбор {si_type.mit_number} {si_type.notation or ''}".strip(), user_id=user.id
    ).id
    db.commit()
    key = f"type-markup:{type_id}"

    def work() -> None:
        try:
            with SessionLocal() as session:
                meter_type = session.get(MeterMarketType, type_id)
                if refresh or not characteristics.description_text(session, meter_type):
                    characteristics.refresh_description(session, meter_type)
                    session.commit()
                stats = proposals.preview(
                    session, run_id, [type_id],
                    lambda sandbox: meter_market_markup.markup_type(
                        sandbox, sandbox.get(MeterMarketType, type_id), recheck=True, include_modifications=True,
                        cell_mode=True,
                    ),
                )
                session.commit()
                stats = {**stats, "run_id": run_id}
            logger.info(f"Рынок ПУ, расшифровка {si_type.mit_number}: {stats}")
            _job_finish(key, result=stats)
        except Exception as exc:  # noqa: BLE001 - фоновый поток: ошибка видна и в справочнике
            logger.warning(f"Рынок ПУ, расшифровка {si_type.mit_number} не выполнена: {exc}")
            _job_finish(key, error=str(exc))
        finally:
            _markup_running.discard(type_id)

    _markup_running.add(type_id)
    _job_start(key, f"Разбор {si_type.mit_number} {si_type.notation or ''}")
    threading.Thread(target=_finishing_run(work, run_id, key), name=f"meter-markup-{type_id}", daemon=True).start()
    return {"started": True, "job": key}


@router.post("/manufacturers/{manufacturer_id}/sync")
def post_manufacturer_sync(
    manufacturer_id: int, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    import threading

    from app.db.session import SessionLocal
    from app.services import meter_market_sync

    manufacturer = db.get(MeterMarketManufacturer, manufacturer_id)
    if manufacturer is None:
        raise HTTPException(status_code=404, detail="Производитель не найден")
    key = f"manufacturer-sync:{manufacturer_id}"
    if _catalog_jobs.get(key, {}).get("state") == "running":
        raise HTTPException(status_code=409, detail="Синхронизация этого производителя уже идёт")
    log_action(db, component="meter_market", action=f"manufacturer_sync:{manufacturer_id}", result="success", user_id=user.id)
    db.commit()

    def work() -> None:
        try:
            with SessionLocal() as session:
                stats = meter_market_sync.sync_manufacturer(session, session.get(MeterMarketManufacturer, manufacturer_id))
                session.commit()
            _job_finish(key, result=stats.__dict__)
        except Exception as exc:  # noqa: BLE001
            _job_finish(key, error=str(exc))

    _job_start(key, f"Синхронизация {manufacturer.name} с ФГИС")
    threading.Thread(target=work, name=f"meter-sync-{manufacturer_id}", daemon=True).start()
    return {"started": True, "job": key}


@router.post("/manufacturers/{manufacturer_id}/markup")
def post_manufacturer_markup(
    manufacturer_id: int, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    import threading

    from app.db.session import SessionLocal
    from app.services import meter_market_markup

    manufacturer = db.get(MeterMarketManufacturer, manufacturer_id)
    if manufacturer is None:
        raise HTTPException(status_code=404, detail="Производитель не найден")
    key = f"manufacturer-markup:{manufacturer_id}"
    if _catalog_jobs.get(key, {}).get("state") == "running":
        raise HTTPException(status_code=409, detail="Разбор этого производителя уже идёт")
    type_ids = [row[0] for row in db.execute(
        text("SELECT id FROM meter_market_types WHERE manufacturer_id = :m ORDER BY mit_number"),
        {"m": manufacturer_id},
    ).all()]
    log_action(db, component="meter_market", action=f"manufacturer_markup:{manufacturer_id}", result="success", user_id=user.id)
    run_id = proposals.start_run(db, kind="markup", label=f"Разбор приборов {manufacturer.name}", user_id=user.id).id
    db.commit()

    def work() -> None:
        total: dict[str, Any] = {"types": 0, "script": 0, "mapped": 0, "created": 0, "corrected": 0, "without_description": 0,
                                 "failed": 0, "errors": [], "proposals": 0, "run_id": run_id}
        try:
            with SessionLocal() as session:
                for type_id in type_ids:
                    meter_type = session.get(MeterMarketType, type_id)
                    try:
                        if not characteristics.description_text(session, meter_type):
                            characteristics.refresh_description(session, meter_type)
                            session.commit()
                        stats = proposals.preview(
                            session, run_id, [type_id],
                            lambda sandbox, tid=type_id: meter_market_markup.markup_type(
                                sandbox, sandbox.get(MeterMarketType, tid), recheck=True, include_modifications=True,
                                cell_mode=True,
                            ),
                        )
                        session.commit()
                        total["types"] += 1
                        total["proposals"] += stats.get("proposals", 0)
                        for field in ("script", "mapped", "created", "corrected", "failed"):
                            total[field] += stats.get(field, 0)
                    except characteristics.DescriptionUnavailableError as exc:
                        session.rollback()
                        total["without_description"] += 1
                        logger.info(f"Рынок ПУ, описание {meter_type.mit_number} пропущено: {exc}")
                    except Exception as exc:  # noqa: BLE001 - один тип не останавливает производителя
                        session.rollback()
                        total["failed"] += 1
                        total["errors"].append(f"{meter_type.mit_number}: {exc}")
            _job_finish(key, result=total)
        except Exception as exc:  # noqa: BLE001
            _job_finish(key, error=str(exc))

    _job_start(key, f"Разбор приборов {manufacturer.name}", run_id=run_id)
    threading.Thread(target=_finishing_run(work, run_id, key), name=f"meter-manufacturer-markup-{manufacturer_id}", daemon=True).start()
    return {"started": True, "job": key}


@router.get("/devices")
def get_devices(
    manufacturer_id: int | None = None,
    search: str | None = None,
    review: str | None = None,
    type_ids: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    hide_empty: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict[str, Any]:
    ids = [int(value) for value in type_ids.split(",") if value.strip()] if type_ids else None
    return dictionary.devices(
        db, manufacturer_id=manufacturer_id, search=search, review=review, type_ids=ids, limit=limit, offset=offset,
        hide_empty=hide_empty,
    )


@router.get("/types/{type_id}/modifications")
def get_modifications(
    type_id: int, related: bool = False, db: Session = Depends(get_db), _: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    # related=true — модификации других типов того же производителя (привязка «чужого» написания)
    return dictionary.related_modifications(db, type_id) if related else dictionary.modifications(db, type_id)


@router.post("/types/{type_id}/modifications")
def post_modification(
    type_id: int,
    payload: ModificationFromVariantIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_analytics),
) -> dict[str, Any]:
    """Новая модификация из неразмеченного написания: сразу с привязкой этого написания."""

    values = payload.model_dump(exclude_unset=True, exclude={"variant_id", *REASON_FIELDS})
    before = edits.snapshot_variant(db, payload.variant_id)
    modification = dictionary.create_modification(db, type_id, values)
    variant = dictionary.map_variant(db, payload.variant_id, modification_id=modification.id)
    same = dictionary.map_same_key(db, variant) + dictionary.remap_auto(db, type_id)
    edits.record(db, user_id=user.id, action="modification_create", before=before,
                 after=edits.snapshot_variant(db, payload.variant_id), reason=payload.reason,
                 reason_kind=payload.reason_kind, what="привязку обозначения к новой модификации",
                 extra={"new_modification": edits.snapshot_modification(db, modification.id)["values"]})
    log_action(
        db,
        component="meter_market",
        action="create_modification",
        result="success",
        details=f"«{modification.name}» из «{variant.raw}»; тем же ключом — ещё {same}",
        user_id=user.id,
    )
    db.commit()
    return {"id": modification.id, "name": modification.name}


@router.patch("/modifications/{modification_id}")
def patch_modification(
    modification_id: int,
    payload: ModificationIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_analytics),
) -> dict[str, Any]:
    modification = db.get(MeterMarketModification, modification_id)
    if modification is None:
        raise HTTPException(status_code=404, detail="Модификация не найдена")
    before = edits.snapshot_modification(db, modification_id)
    dictionary.update_modification(db, modification, payload.model_dump(exclude_unset=True, exclude=REASON_FIELDS))
    edits.record(db, user_id=user.id, action="modification", before=before,
                 after=edits.snapshot_modification(db, modification_id), reason=payload.reason,
                 reason_kind=payload.reason_kind, what="значение модификации")
    log_action(
        db,
        component="meter_market",
        action="update_modification",
        result="success",
        details=f"«{modification.name}»: {payload.model_dump(exclude_unset=True, exclude=REASON_FIELDS, mode='json')}",
        user_id=user.id,
    )
    db.commit()
    return {"id": modification.id}


def _attribute_action(
    modification_id: int,
    field_name: str,
    action: str,
    db: Session,
    user: User,
    reason: EditReason | None = None,
) -> dict[str, Any]:
    if field_name not in characteristics.TRACKED_FIELDS:
        raise HTTPException(status_code=422, detail="Неизвестная характеристика модификации")
    modification = db.get(MeterMarketModification, modification_id)
    if modification is None:
        raise HTTPException(status_code=404, detail="Модификация не найдена")
    before = edits.snapshot_modification(db, modification_id)
    changed = (
        characteristics.confirm_attribute(db, modification, field_name)
        if action == "confirm"
        else characteristics.reject_attribute(db, modification, field_name)
    )
    if not changed:
        raise HTTPException(status_code=409, detail="У этой характеристики нет предложения ИИ, ожидающего решения")
    # Подтверждение — пример верной разметки ИИ, отклонение — ошибки (причина обязательна).
    proposed = before["values"].get(field_name) if before else None
    edits.record(
        db, user_id=user.id, action=f"attribute_{action}",
        before={**(before or {}), "values": {f"{field_name}:{action}": None},
                "meta": {f"{field_name}:{action}": (before or {}).get("meta", {}).get(field_name, {})}},
        after={**(before or {}), "values": {f"{field_name}:{action}": proposed}},
        reason=reason.reason if reason else None, reason_kind=reason.reason_kind if reason else None,
        what="предложение ИИ", require=False, extra={"field": field_name},
    )
    if action == "reject" and not ((reason.reason if reason else "") or "").strip():
        raise edits.ReasonRequired("значение, предложенное ИИ (отклонение)")
    log_action(
        db,
        component="meter_market",
        action=f"attribute_{action}:{modification_id}:{field_name}",
        result="success",
        user_id=user.id,
    )
    db.commit()
    return {"id": modification_id, "field": field_name, "attributes": characteristics.attributes_for(db, [modification_id])[modification_id]}


@router.post("/modifications/{modification_id}/attributes/{field_name}/confirm")
def confirm_modification_attribute(
    modification_id: int, field_name: str, payload: EditReason | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_analytics),
) -> dict[str, Any]:
    return _attribute_action(modification_id, field_name, "confirm", db, user, payload)


@router.post("/modifications/{modification_id}/attributes/{field_name}/reject")
def reject_modification_attribute(
    modification_id: int, field_name: str, payload: EditReason | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_analytics),
) -> dict[str, Any]:
    return _attribute_action(modification_id, field_name, "reject", db, user, payload)


@router.get("/proposals/summary")
def get_proposals_summary(db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict[str, Any]:
    """Сколько предложений автозаполнения ждут решения и из каких запусков (раздел 161)."""

    return proposals.summary(db)


@router.get("/proposals")
def get_proposals(
    run_id: int | None = None,
    type_id: int | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict[str, Any]:
    """«Предпросмотр исправлений»: что было → что станет, по типам и модификациям."""

    return proposals.listing(db, run_id=run_id, type_id=type_id)


@router.post("/proposals/decide")
def post_proposals_decide(
    payload: ProposalDecisionIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    """Принять/отклонить предложения. Ручное значение аналитика главнее: совпало — «ИИ прав», иначе её значение
    остаётся, а предложение забывается."""

    result = proposals.decide(
        db, accept=payload.accept, reject=payload.reject, user_id=user.id, reason=payload.reason,
        reason_kind=payload.reason_kind,
        rejections=[(item.ids, item.reason, item.reason_kind) for item in payload.rejections],
        renames=payload.renames,
    )
    log_action(db, component="meter_market", action="proposals_decide", result="success",
               details=", ".join(f"{k} {v}" for k, v in result.items() if v), user_id=user.id)
    db.commit()
    return result


@router.get("/edit-reasons")
def get_edit_reasons(_: User = Depends(get_current_user)) -> list[dict[str, str]]:
    """Виды причин правки для окна правки (раздел 160)."""

    return [{"kind": k, "label": v} for k, v in edits.REASON_KINDS.items()]


@router.get("/edits")
def get_edits(
    type_id: int | None = None,
    manufacturer: str | None = None,
    kind: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    """Журнал правок аналитика с причинами — для разбора и обучения ИИ-разметки (только администратор)."""

    return edits.journal(db, type_id=type_id, manufacturer=manufacturer, kind=kind, limit=limit, offset=offset)


@router.get("/edits/export")
def export_edits(
    format: str = Query(default="xlsx", pattern="^(xlsx|jsonl)$"),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> Response:
    """Выгрузка журнала по строке на поле: Excel для чтения, JSONL — пары «вход → ответ» для дообучения."""

    import json

    rows = edits.export_rows(db)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if format == "jsonl":
        body = "\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows).encode("utf-8")
        name = f"Правки рынка ПУ {stamp}.jsonl"
        media = "application/x-ndjson"
    else:
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Правки"
        headers = [
            ("created_at", "Когда"), ("author", "Кто"), ("manufacturer", "Производитель"), ("mit_number", "Тип СИ"),
            ("raw", "Обозначение"), ("modification", "Модификация"), ("count", "Поверок"), ("field", "Поле"),
            ("before", "Было"), ("before_source", "Кто поставил"), ("before_note", "Объяснение системы"),
            ("after", "Стало"), ("reason_kind", "Вид ошибки"), ("reason", "Причина"), ("action", "Действие"),
        ]
        sheet.append([title for _, title in headers])
        for r in rows:
            r = {**r, "field": edits.FIELD_LABELS.get(r["field"], r["field"]),
                 "before_source": edits.SOURCE_LABELS.get(r["before_source"] or "", r["before_source"]),
                 "reason_kind": edits.REASON_KINDS.get(r["reason_kind"] or "", r["reason_kind"])}
            sheet.append([r.get(key) if not isinstance(r.get(key), (dict, list)) else str(r.get(key)) for key, _ in headers])
        buffer = io.BytesIO()
        workbook.save(buffer)
        body = buffer.getvalue()
        name = f"Правки рынка ПУ {stamp}.xlsx"
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(content=body, media_type=media,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/modifications/{modification_id}/variants")
def get_variants(modification_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> list[dict[str, Any]]:
    return dictionary.variants_of(db, modification_id)


@router.get("/manufacturers")
def get_manufacturers(db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> list[dict[str, Any]]:
    return dictionary.manufacturers(db)


@router.post("/manufacturers")
def post_manufacturer(
    payload: ManufacturerIn, db: Session = Depends(get_db), _: User = Depends(require_analytics)
) -> dict[str, Any]:
    manufacturer = dictionary.save_manufacturer(db, None, payload.name)
    db.commit()
    return {"id": manufacturer.id, "name": manufacturer.name}


@router.put("/manufacturers/{manufacturer_id}")
def put_manufacturer(
    manufacturer_id: int,
    payload: ManufacturerIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_analytics),
) -> dict[str, Any]:
    manufacturer = dictionary.save_manufacturer(db, manufacturer_id, payload.name)
    db.commit()
    return {"id": manufacturer.id, "name": manufacturer.name}


@router.get("/company-groups")
def get_company_groups(db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> list[dict[str, Any]]:
    return dictionary.groups(db)


@router.post("/company-groups")
def post_company_group(
    payload: GroupIn, db: Session = Depends(get_db), _: User = Depends(require_analytics)
) -> dict[str, Any]:
    group = dictionary.save_group(db, None, payload.name, [m.model_dump() for m in payload.members])
    db.commit()
    return {"id": group.id}


@router.put("/company-groups/{group_id}")
def put_company_group(
    group_id: int, payload: GroupIn, db: Session = Depends(get_db), _: User = Depends(require_analytics)
) -> dict[str, Any]:
    group = dictionary.save_group(db, group_id, payload.name, [m.model_dump() for m in payload.members])
    db.commit()
    return {"id": group.id}


@router.delete("/company-groups/{group_id}", status_code=204)
def remove_company_group(
    group_id: int, db: Session = Depends(get_db), _: User = Depends(require_analytics)
) -> Response:
    dictionary.delete_group(db, group_id)
    db.commit()
    return Response(status_code=204)


@router.put("/thresholds")
def put_thresholds(
    payload: ThresholdsIn, db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    dictionary.save_thresholds(db, [t.model_dump() for t in payload.thresholds])
    log_action(
        db,
        component="meter_market",
        action="update_thresholds",
        result="success",
        details=", ".join(f"{t.year}: от {t.min_score:g}" for t in payload.thresholds),
        user_id=user.id,
    )
    db.commit()
    return {"thresholds": report.thresholds(db)}


@router.post("/import")
async def post_import(
    file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(require_analytics)
) -> dict[str, Any]:
    """Импорт справочника аналитика из Excel (лист «Лист1», колонки файла «3 кв 2026.xlsx»)."""

    content = await file.read()
    try:
        stats = import_file(db, io.BytesIO(content))
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=f"Не удалось разобрать файл: {exc}") from exc
    changed = dictionary.remap_auto(db)
    log_action(
        db,
        component="meter_market",
        action="import_dictionary",
        result="success",
        details=(
            f"{file.filename}: строк {stats.rows}, новых типов {stats.types}, модификаций {stats.modifications}, "
            f"написаний {stats.variants}; пересведено {changed}"
        ),
        user_id=user.id,
    )
    db.commit()
    return {**stats.__dict__, "remapped": changed}
