"""Справочник рынка ПУ: разметка вариантов, типы, модификации, производители, группы, пороги
(раздел 79 ARCHITECTURE.md, разделы 6–7 ТЗ). Правят роли «Аналитик» и «Администратор».

Ручное решение человека автоматикой не пересматривается: привязка варианта получает
`mapped_by = manual`, локализация — `localization_source = manual`, и ни повторный импорт, ни
сопоставление с ГИСП их не затирают.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.meter_market import (
    DESIGN_LABELS,
    LocalizationSource,
    MappedBy,
    MeterMarketCodeEntry,
    MeterMarketGroup,
    MeterMarketGroupMember,
    MeterMarketManufacturer,
    MeterMarketModification,
    MeterMarketScoreThreshold,
    MeterMarketType,
    MeterMarketVariant,
    TypeReviewStatus,
)
from app.models.user import User, UserRole
from app.services import meter_market_characteristics as characteristics
from app.services import meter_market_interface as interface_rules
from app.services import meter_market_naming as naming
from app.services import meter_market_report as report
from app.services import meter_market_rules as rules
from app.services.meter_market_normalize import (
    ModificationMatcher,
    clean_text,
    manufacturer_key,
    modification_key,
    normalize_interface,
)

PHASES = ("1ф", "3ф")


def can_edit(user: User) -> bool:
    return user.role in (UserRole.ADMIN.value, UserRole.ANALYST.value)


def _get(db: Session, model: type, object_id: int, what: str) -> Any:
    found = db.get(model, object_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"{what} не найден(а)")
    return found


# ── Очередь «Разметить» ────────────────────────────────────────────────────────────────────


def unmapped_queue(db: Session, *, limit: int = 200, type_id: int | None = None) -> dict[str, Any]:
    """Неразмеченные написания типов «в отчёте»: сколько поверок, примеры поверителей и
    заводских номеров (раздел 6.3 ТЗ). Самые массовые — сверху: они сильнее всего искажают итог."""

    params: dict[str, Any] = {"l": limit}
    where = ""
    if type_id is not None:
        where, params["t"] = "AND v.type_id = :t", type_id
    rows = db.execute(
        text(
            "SELECT v.id, v.raw, v.type_id, t.mit_number, t.notation, mf.name AS manufacturer, "
            "coalesce(sum(mv.count), 0) AS count, max(mv.month) AS last_month "
            "FROM meter_market_variants v JOIN meter_market_types t ON t.id = v.type_id AND t.in_report "
            "LEFT JOIN meter_market_manufacturers mf ON mf.id = t.manufacturer_id "
            "LEFT JOIN meter_verification_monthly mv ON mv.variant_id = v.id "
            f"WHERE v.modification_id IS NULL {where} GROUP BY 1, 2, 3, 4, 5, 6 ORDER BY 7 DESC LIMIT :l"
        ),
        params,
    ).mappings().all()
    items = [dict(r) for r in rows]
    for item in items:
        samples = db.execute(
            text(
                "SELECT o.title, mv.mi_number FROM meter_verifications mv "
                "LEFT JOIN meter_market_orgs o ON o.id = mv.org_id WHERE mv.variant_id = :v "
                "ORDER BY mv.verification_date DESC LIMIT 5"
            ),
            {"v": item["id"]},
        ).all()
        item["orgs"] = sorted({s[0] for s in samples if s[0]})
        item["mi_numbers"] = [s[1] for s in samples if s[1]]
    total = db.execute(
        text(
            "SELECT count(*), coalesce(sum(c), 0) FROM (SELECT v.id, sum(mv.count) AS c FROM meter_market_variants v "
            "JOIN meter_market_types t ON t.id = v.type_id AND t.in_report "
            "LEFT JOIN meter_verification_monthly mv ON mv.variant_id = v.id "
            "WHERE v.modification_id IS NULL GROUP BY 1) x"
        )
    ).one()
    return {"items": items, "variants": total[0], "verifications": int(total[1])}


def map_variant(db: Session, variant_id: int, *, modification_id: int | None) -> MeterMarketVariant:
    """Привязать написание к модификации (`None` — снять привязку).

    Допустима модификация и другого описания типа (20.11.2026): поверитель вносит в ФГИС номер СИ
    соседнего типа (в поверке «МИРТЕК-12-РУ-…» стоит 67661-17 МИРТЕК-232-РУ, а модификация — из 61891-15).
    Написание остаётся у своего типа (загрузка ищет его по (тип, написание)), а отчёт берёт признаки
    из самой модификации, так что тип поверки на расчёт не влияет."""

    variant = _get(db, MeterMarketVariant, variant_id, "Вариант написания")
    if modification_id is not None:
        _get(db, MeterMarketModification, modification_id, "Модификация")
    variant.modification_id = modification_id
    variant.mapped_by = MappedBy.MANUAL.value if modification_id is not None else None
    db.flush()
    return variant


def map_same_key(db: Session, variant: MeterMarketVariant) -> int:
    """Остальные неразмеченные написания того же типа с тем же ключом — туда же: Ксения
    размечает одно написание, а не каждую опечатку поверителя по отдельности."""

    if variant.modification_id is None:
        return 0
    result = db.execute(
        text(
            "UPDATE meter_market_variants SET modification_id = :m, mapped_by = 'auto' "
            "WHERE type_id = :t AND norm_key = :k AND modification_id IS NULL AND id <> :v"
        ),
        {"m": variant.modification_id, "t": variant.type_id, "k": variant.norm_key, "v": variant.id},
    )
    return result.rowcount or 0


# ── Модификации ────────────────────────────────────────────────────────────────────────────

_MOD_FIELDS = ("name", "phase", "design", "interface", "mpi_years", "comment", "manufacturer_override_id")
_LOC_FIELDS = ("in_rpp", "score", "rpp_included_at", "rpp_record_number")


def _validate_mod(values: dict[str, Any]) -> dict[str, Any]:
    if "phase" in values and values["phase"] not in (None, *PHASES):
        raise HTTPException(status_code=422, detail="Тип ПУ — «1ф» или «3ф»")
    if "design" in values and values["design"] not in DESIGN_LABELS:
        raise HTTPException(status_code=422, detail="Исполнение — DIN-рейка, шкафное, сплит или н/д")
    if "interface" in values:
        values["interface"] = normalize_interface(values["interface"])
    if "name" in values:
        values["name"] = clean_text(values["name"])
        if not values["name"]:
            raise HTTPException(status_code=422, detail="Название модификации не может быть пустым")
    return values


def create_modification(db: Session, type_id: int, values: dict[str, Any]) -> MeterMarketModification:
    _get(db, MeterMarketType, type_id, "Описание типа")
    values = _validate_mod(dict(values))
    if db.scalar(
        select(MeterMarketModification).where(
            MeterMarketModification.type_id == type_id, MeterMarketModification.name == values.get("name")
        )
    ):
        raise HTTPException(status_code=409, detail="У этого типа уже есть модификация с таким названием")
    modification = MeterMarketModification(type_id=type_id, design=values.pop("design", None) or "nd")
    update_modification(db, modification, values, add=True)
    return modification


def update_modification(
    db: Session, modification: MeterMarketModification, values: dict[str, Any], *, add: bool = False
) -> MeterMarketModification:
    values = _validate_mod(dict(values))
    for key in _MOD_FIELDS:
        if key not in values:
            continue
        if key in characteristics.TRACKED_FIELDS:
            if getattr(modification, key) != values[key]:
                characteristics.apply_attribute(
                    db,
                    modification,
                    key,
                    values[key],
                    source=characteristics.AttributeSource.MANUAL.value,
                    status=characteristics.AttributeReviewStatus.CONFIRMED.value,
                    reason="Решение аналитика в справочнике приборов",
                    force=True,
                )
        else:
            setattr(modification, key, values[key])
    if any(key in values for key in _LOC_FIELDS):
        for key in _LOC_FIELDS:
            if key in values:
                setattr(modification, key, values[key])
        modification.localization_source = LocalizationSource.MANUAL.value
    if "smart_890" in values:
        # Решение аналитика: переопределяет ИИ и им не перезаписывается; None — вернуть решение ИИ.
        # Форма правки шлёт поле всегда: без решения аналитика None — «не трогать ИИ».
        if values["smart_890"] is not None:
            characteristics.apply_attribute(
                db,
                modification,
                "smart_890",
                values["smart_890"],
                source=characteristics.AttributeSource.MANUAL.value,
                status=characteristics.AttributeReviewStatus.CONFIRMED.value,
                reason="Решение аналитика в справочнике приборов",
                force=True,
            )
        elif modification.smart_890_source == "manual":
            modification.smart_890 = None
            modification.smart_890_source = None
            modification.smart_890_note = None
            modification.smart_890_at = None  # ИИ оценит заново при следующем запуске
            characteristics.reset_attribute(db, modification, "smart_890")
    if add:
        db.add(modification)
    db.flush()
    return modification


def set_variant_smart(db: Session, variant_id: int, value: bool | None) -> MeterMarketVariant:
    """Ручное решение «соответствует ПП 890» по написанию: главнее Pn МИРТЕК, SPDs/IEC Энергомеры
    и решения модификации. `None` — снять; правило по обозначению (если применимо) вернётся сразу."""

    from datetime import datetime, timezone

    variant = _get(db, MeterMarketVariant, variant_id, "Вариант написания")
    if value is None:
        variant.smart_890, variant.smart_890_source, variant.smart_890_note, variant.smart_890_at = None, None, None, None
        db.flush()
        rules.apply_mirtek_protocol(db.connection())
        rules.apply_energomera_smart(db.connection())
        rules.apply_incotex_smart(db.connection())
        db.refresh(variant)
    else:
        variant.smart_890, variant.smart_890_source = value, "manual"
        variant.smart_890_note = "решение аналитика по этому написанию"
        variant.smart_890_at = datetime.now(timezone.utc)
        db.flush()
    return variant


def set_variant_interface(db: Session, variant_id: int, value: str | None) -> MeterMarketVariant:
    """Решение аналитика по интерфейсу написания: главнее таблицы кодов, правил Энергомеры и
    модификации; `None` — снять, автоматическая расшифровка вернётся сразу."""

    from datetime import datetime, timezone

    variant = _get(db, MeterMarketVariant, variant_id, "Вариант написания")
    if value is None:
        variant.interface = variant.interface_source = variant.interface_note = None
        variant.interface_review = variant.interface_suggested = variant.interface_at = None
        db.flush()
        interface_rules.apply_interface_codes(db.connection(), [variant.type_id])
        interface_rules.apply_energomera_interfaces(db.connection(), [variant.type_id])
        db.refresh(variant)
        return variant
    label = interface_rules.join_label(interface_rules.split_label(value))  # пусто или «н/д» → «н/д»
    variant.interface, variant.interface_source = label[:255], "manual"
    variant.interface_note = "решение аналитика по этому написанию"
    variant.interface_review = None
    variant.interface_at = datetime.now(timezone.utc)
    db.flush()
    return variant


def interface_review_queue(db: Session, *, type_id: int | None = None, limit: int = 300) -> dict[str, Any]:
    """Написания с интерфейсом на согласовании (раздел 122): код не расшифрован, канал зависит от номера
    модуля, сочетание кодов под вопросом или расшифровка по описанию типа расходится с модификацией.
    Самые массовые — сверху."""

    params: dict[str, Any] = {"l": limit}
    where = ""
    if type_id is not None:
        where, params["t"] = "AND v.type_id = :t", type_id
    base = (
        "FROM meter_market_variants v JOIN meter_market_types t ON t.id = v.type_id "
        "LEFT JOIN meter_market_manufacturers mf ON mf.id = t.manufacturer_id "
        "LEFT JOIN meter_market_modifications m ON m.id = v.modification_id "
        f"WHERE v.interface_review IS NOT NULL AND v.excluded_reason IS NULL {where} "
    )
    rows = db.execute(
        text(
            "SELECT v.id, v.raw, v.type_id, t.mit_number, t.notation, mf.name AS manufacturer, t.in_report, "
            "m.id AS modification_id, m.name AS modification, m.interface AS modification_interface, "
            "v.interface_suggested AS suggested, v.interface_review AS review, v.interface_note AS note, "
            "(SELECT coalesce(sum(mv.count), 0) FROM meter_verification_monthly mv WHERE mv.variant_id = v.id) AS count "
            f"{base} ORDER BY count DESC, v.raw LIMIT :l"
        ),
        params,
    ).mappings().all()
    total = db.execute(text(f"SELECT count(*) {base}"), params).scalar()
    return {"items": [dict(r) for r in rows], "total": total}


def interface_codes_draft(db: Session, type_id: int) -> str:
    """Черновик таблицы кодов из «Описания типа» ГРСИ (блоки «Основной / Дополнительные интерфейсы»)."""

    si_type = _get(db, MeterMarketType, type_id, "Описание типа")
    description = characteristics.description_text(db, si_type)
    if not description:
        raise HTTPException(status_code=404, detail="Текста описания типа в каталоге нет — таблицу кодов заполните вручную")
    draft = interface_rules.codes_from_description(description)
    if not draft:
        raise HTTPException(
            status_code=422,
            detail="В описании типа не нашлось блоков «Основной / Дополнительные интерфейсы» с кодами — заполните вручную",
        )
    return draft


def set_type_smart(db: Session, type_id: int, value: bool | None) -> int:
    """Ручная отметка «соответствует ПП 890» всем модификациям типа сразу (06.11.2026): у крупных
    типов десятки модификаций, а решение по линейке одно. `None` — снять ручные отметки (ИИ
    оценит заново). Возвращает, сколько модификаций затронуто."""

    rows = db.execute(select(MeterMarketModification).where(MeterMarketModification.type_id == type_id)).scalars().all()
    if value is not None:
        # Чужая модель под этим ГРСИ («Меркурий 230» у 75755-19) — не модификация типа: решение аналитика о линейке
        # её не касается (17.12.2026, раздел 220). Снятие ручных решений («Снять ручные») — у всех, как раньше.
        notation = db.execute(select(MeterMarketType.notation).where(MeterMarketType.id == type_id)).scalar()
        rows = [mod for mod in rows if not rules.modification_outside_type(mod.name, notation)]
    for mod in rows:
        if value is None:
            if mod.smart_890_source == "manual":
                mod.smart_890, mod.smart_890_source, mod.smart_890_note, mod.smart_890_at = None, None, None, None
                characteristics.reset_attribute(db, mod, "smart_890")
        else:
            characteristics.apply_attribute(
                db,
                mod,
                "smart_890",
                value,
                source=characteristics.AttributeSource.MANUAL.value,
                status=characteristics.AttributeReviewStatus.CONFIRMED.value,
                reason="Решение аналитика для всех модификаций типа",
                force=True,
            )
    db.flush()
    return len(rows)


def related_modifications(db: Session, type_id: int) -> list[dict[str, Any]]:
    """Модификации других типов того же производителя — для привязки написания, записанного
    поверителем под чужим номером СИ (20.11.2026). В `type_notation` — описание типа-владельца."""

    rows = db.execute(
        text(
            "SELECT m.*, t.notation AS type_notation, t.mit_number AS type_mit_number "
            "FROM meter_market_modifications m JOIN meter_market_types t ON t.id = m.type_id "
            "WHERE m.type_id <> :t AND t.manufacturer_id IS NOT DISTINCT FROM "
            "(SELECT manufacturer_id FROM meter_market_types WHERE id = :t) "
            "ORDER BY t.notation, m.name"
        ),
        {"t": type_id},
    ).mappings()
    return [dict(r) for r in rows]


def modifications(db: Session, type_id: int) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT m.*, (SELECT count(*) FROM meter_market_variants v WHERE v.modification_id = m.id) AS variants, "
            "(SELECT coalesce(sum(mv.count), 0) FROM meter_market_variants v "
            " JOIN meter_verification_monthly mv ON mv.variant_id = v.id WHERE v.modification_id = m.id) AS count "
            "FROM meter_market_modifications m WHERE m.type_id = :t ORDER BY count DESC, m.name"
        ),
        {"t": type_id},
    ).mappings()
    items = [dict(r) for r in rows]
    metadata = characteristics.attributes_for(db, [item["id"] for item in items])
    for item in items:
        item["attributes"] = metadata.get(item["id"], {})
    return items


def devices(
    db: Session,
    *,
    manufacturer_id: int | None = None,
    search: str | None = None,
    review: str | None = None,
    type_ids: list[int] | None = None,
    limit: int | None = None,
    offset: int = 0,
    hide_empty: bool = False,
) -> dict[str, Any]:
    """Плоская таблица приборов: одна строка — одно обозначение, как в Аршине.

    Страницами (30.11.2026): во «Всех производителях» тысячи строк, и выдача целиком вешала
    вкладку. Отдаём страницу (`limit`/`offset`) и общее число строк; поверки и метаданные
    характеристик считаются только для строк страницы.

    03.12.2026, замечание аналитика: раньше строка была модификацией справочника, и в одну
    строку попадали разные приборы — с RS, с GSM, с RS+RF. Теперь строка — написание
    (`meter_market_variants.raw`) со своими поверками; исполнение, тип ПУ, интерфейс и ПП 890 —
    как в отчёте (`report.*_SQL`): у написания (по коду в обозначении или решение аналитика),
    иначе у модификации. Модификация остаётся группой: её имя, МПИ и РПП показаны в строке,
    «Изменить» правит её (и все её написания). Модификации без единого написания — отдельной
    строкой, чтобы их можно было найти и поправить; `hide_empty` их прячет (04.12.2026: аналитик спросила,
    что значит «в Аршине нет» и что с этим делать, — на отчёт такие записи не влияют).
    """

    where = ["true"]
    params: dict[str, Any] = {}
    if manufacturer_id is not None:
        where.append("t.manufacturer_id = :manufacturer_id")
        params["manufacturer_id"] = manufacturer_id
    if type_ids is not None:
        where.append("t.id = ANY(:type_ids)")
        params["type_ids"] = type_ids
    if search:
        where.append(
            "(r.raw ILIKE :q OR m.name ILIKE :q OR t.mit_number ILIKE :q OR t.notation ILIKE :q OR mf.name ILIKE :q)"
        )
        params["q"] = f"%{search}%"
    if hide_empty:
        where.append("r.variant_id IS NOT NULL")
    if review in ("pending", "unresolved"):
        where.append(
            "EXISTS (SELECT 1 FROM meter_market_modification_attribute_reviews ar "
            "WHERE ar.modification_id = m.id AND ar.status = :review)"
        )
        params["review"] = review
    # r — строки таблицы: все написания и модификации без написаний.
    base = (
        "FROM (SELECT v.id AS variant_id, v.type_id, v.modification_id, v.raw FROM meter_market_variants v "
        " UNION ALL SELECT NULL, mm.type_id, mm.id, NULL FROM meter_market_modifications mm "
        " WHERE NOT EXISTS (SELECT 1 FROM meter_market_variants vv WHERE vv.modification_id = mm.id)) r "
        "JOIN meter_market_types t ON t.id = r.type_id "
        "LEFT JOIN meter_market_modifications m ON m.id = r.modification_id "
        "LEFT JOIN meter_market_variants v ON v.id = r.variant_id "
        "LEFT JOIN meter_market_manufacturers mf ON mf.id = t.manufacturer_id "
        f"WHERE {' AND '.join(where)}"
    )
    total = db.execute(text(f"SELECT count(*) {base}"), params).scalar_one()
    page = ""
    if limit is not None:
        page = " LIMIT :limit OFFSET :offset"
        params["limit"] = limit
        params["offset"] = max(offset, 0)
    rows = db.execute(
        text(
            "SELECT r.variant_id, r.raw, v.excluded_reason, t.id AS type_id, t.mit_number, t.notation, "
            "t.title AS type_title, t.in_report, t.review_status, mf.name AS manufacturer, "
            "CASE WHEN m.id IS NULL THEN NULL ELSE to_jsonb(m) END AS modification, "
            f"{report.PHASE_SQL} AS phase, {report.DESIGN_SQL} AS design, {report.INTERFACE_SQL} AS interface, "
            f"{report.SMART_SQL} AS smart_890, "
            "(v.phase IS NOT NULL) AS phase_by_variant, v.phase_note, "
            "(v.design IS NOT NULL) AS design_by_variant, v.design_note, "
            "(v.interface IS NOT NULL) AS interface_by_variant, v.interface_source, v.interface_note, "
            "v.interface_suggested, v.interface_review, "
            f"({report.SMART_PICK_SQL} = 'v' AND v.id IS NOT NULL) AS smart_by_variant, "
            "v.smart_890_source AS variant_smart_source, v.smart_890_note AS variant_smart_note "
            f"{base} ORDER BY mf.name NULLS LAST, t.mit_number, r.raw NULLS LAST, m.name, r.variant_id{page}"
        ),
        params,
    ).mappings()
    items = [dict(r) for r in rows]
    variant_ids = [item["variant_id"] for item in items if item["variant_id"] is not None]
    counts = (
        dict(
            db.execute(
                text(
                    "SELECT variant_id, sum(count) FROM meter_verification_monthly "
                    "WHERE variant_id = ANY(:ids) GROUP BY variant_id"
                ),
                {"ids": variant_ids},
            ).all()
        )
        if variant_ids
        else {}
    )
    modification_ids = list({item["modification"]["id"] for item in items if item["modification"]})
    metadata = characteristics.attributes_for(db, modification_ids)
    for item in items:
        item["key"] = f"v{item['variant_id']}" if item["variant_id"] is not None else f"m{item['modification']['id']}"
        item["count"] = int(counts.get(item["variant_id"], 0))
        if item["modification"]:
            item["modification"]["attributes"] = metadata.get(item["modification"]["id"], {})
    return {"items": items, "total": total}


def variants_of(db: Session, modification_id: int) -> list[dict[str, Any]]:
    """Как записывали модификацию и сколько поверок у каждого написания (раздел 6.3 ТЗ)."""

    rows = db.execute(
        text(
            "SELECT v.id, v.raw, v.mapped_by, coalesce(sum(mv.count), 0) AS count FROM meter_market_variants v "
            "LEFT JOIN meter_verification_monthly mv ON mv.variant_id = v.id WHERE v.modification_id = :m "
            "GROUP BY 1, 2, 3 ORDER BY 4 DESC"
        ),
        {"m": modification_id},
    ).mappings()
    return [dict(r) for r in rows]


# ── Типы ───────────────────────────────────────────────────────────────────────────────────


def types(
    db: Session, *, review_status: str | None = None, search: str | None = None, manufacturer_id: int | None = None
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {}
    where = ["true"]
    if manufacturer_id is not None:
        where.append("t.manufacturer_id = :manufacturer_id")
        params["manufacturer_id"] = manufacturer_id
    if review_status:
        where.append("t.review_status = :s")
        params["s"] = review_status
    if search:
        where.append("(t.mit_number ILIKE :q OR t.notation ILIKE :q OR t.title ILIKE :q OR mf.name ILIKE :q)")
        params["q"] = f"%{search}%"
    rows = db.execute(
        text(
            "SELECT t.id, t.mit_number, t.title, t.notation, t.manufacturer_id, mf.name AS manufacturer, "
            "t.cert_valid_to, t.mpi_years, t.in_report, t.review_status, t.code_notes, t.interface_codes, t.codes_confirmed, t.created_at, "
            "(SELECT count(*) FROM meter_market_code_entries ce WHERE ce.type_id = t.id) AS code_entries, "
            "t.description_type_url, t.description_type_mirror_url, t.description_type_version, t.description_type_fetched_at, "
            "(t.description_type_text IS NOT NULL OR EXISTS (SELECT 1 FROM si_types s WHERE s.si_code = t.mit_number "
            " AND s.description_type_text IS NOT NULL)) AS has_description, "
            "(SELECT count(*) FROM meter_market_modifications m JOIN meter_market_modification_attribute_reviews r "
            " ON r.modification_id = m.id AND r.status = 'pending' WHERE m.type_id = t.id) AS attribute_review, "
            "(SELECT count(*) FROM meter_market_modifications m JOIN meter_market_modification_attribute_reviews r "
            " ON r.modification_id = m.id AND r.status = 'unresolved' WHERE m.type_id = t.id) AS attribute_unresolved, "
            "(SELECT count(*) FROM meter_market_variants v WHERE v.type_id = t.id AND v.interface_review IS NOT NULL) AS interface_review, "
            "(SELECT count(*) FROM meter_market_modifications m WHERE m.type_id = t.id) AS modifications, "
            "(SELECT count(*) FROM meter_market_variants v WHERE v.type_id = t.id AND v.modification_id IS NULL) AS unmapped, "
            "(SELECT coalesce(sum(mv.count), 0) FROM meter_market_variants v JOIN meter_verification_monthly mv "
            " ON mv.variant_id = v.id WHERE v.type_id = t.id) AS count "
            "FROM meter_market_types t LEFT JOIN meter_market_manufacturers mf ON mf.id = t.manufacturer_id "
            f"WHERE {' AND '.join(where)} ORDER BY count DESC"
        ),
        params,
    ).mappings()
    return [dict(r) for r in rows]


def update_type(db: Session, type_id: int, values: dict[str, Any]) -> MeterMarketType:
    si_type = _get(db, MeterMarketType, type_id, "Описание типа")
    if "review_status" in values:
        status = values["review_status"]
        if status not in {s.value for s in TypeReviewStatus}:
            raise HTTPException(status_code=422, detail="Неизвестное решение по типу")
        si_type.review_status = status
        # Решение «включить/исключить» и есть флаг отчёта — два поля разойтись не должны.
        si_type.in_report = status == TypeReviewStatus.INCLUDED.value
    for key in ("manufacturer_id", "cert_valid_to", "mpi_years", "notation"):
        if key in values:
            setattr(si_type, key, values[key])
    # Слова обозначения — названия модели, не коды (раздел 158); отметка проверки решает, главнее ли код
    # модификации. И то и другое меняет интерфейс обозначений — пересчёт сразу.
    reapply = "notation" in values
    if values.get("codes_confirmed") is not None and values["codes_confirmed"] != si_type.codes_confirmed:
        si_type.codes_confirmed = bool(values["codes_confirmed"])
        reapply = True
    if "code_notes" in values:
        si_type.code_notes = (values["code_notes"] or "").strip() or None
    if "interface_codes" in values:
        si_type.interface_codes = (values["interface_codes"] or "").strip() or None
        db.flush()
        interface_rules.apply_interface_codes(db.connection(), [si_type.id])
    if reapply:
        db.flush()
        reapply_codebook(db, si_type.id)
    db.flush()
    return si_type


def keep_modification_interface(db: Session, type_id: int, variant_ids: list[int]) -> list[tuple[int, str]]:
    """Обозначения, где код дал неверный интерфейс, при подтверждении справочника (16.12.2026, раздел 201): интерфейс
    модификации остаётся решением аналитика по написанию (`manual`), пересчёт его не трогает. Аналитик: «верны все,
    кроме одной позиции» — «МИР С-05…-PZ1F-KNQ-E-D» по коду «Ethernet», а по описанию типа PZ1F — PLC, ZigBee, RF, как у
    модификации. Возвращает (id, интерфейс) изменённых."""

    if not variant_ids:
        return []
    rows = db.execute(
        text("SELECT v.id, m.interface FROM meter_market_variants v "
             "LEFT JOIN meter_market_modifications m ON m.id = v.modification_id "
             "WHERE v.id = ANY(:ids) AND v.type_id = :t"),
        {"ids": sorted(set(variant_ids)), "t": type_id},
    ).all()
    if len(rows) != len(set(variant_ids)):
        raise HTTPException(status_code=422, detail="Часть обозначений не относится к этому типу — обновите окно и выберите снова")
    missing = [r.id for r in rows if not (r.interface or "").strip()]
    if missing:
        raise HTTPException(status_code=422, detail="У модификации обозначения нет интерфейса — оставить его нельзя, "
                                                    "исправьте интерфейс обозначения в «Приборах»")
    for r in rows:
        set_variant_interface(db, r.id, r.interface)
    return [(r.id, r.interface) for r in rows]


def create_type(db: Session, values: dict[str, Any]) -> MeterMarketType:
    """Новый код СИ для ручной расшифровки; в отчёт он попадает только после решения аналитика."""

    mit_number = (values["mit_number"] or "").strip()
    if not mit_number:
        raise HTTPException(status_code=422, detail="Номер ГРСИ не может быть пустым")
    manufacturer = _get(db, MeterMarketManufacturer, values["manufacturer_id"], "Производитель")
    clash = db.scalar(select(MeterMarketType).where(MeterMarketType.mit_number == mit_number))
    if clash is not None:
        raise HTTPException(status_code=409, detail=f"Код СИ {mit_number} уже есть в справочнике")
    meter_type = MeterMarketType(
        mit_number=mit_number,
        manufacturer_id=manufacturer.id,
        notation=(values.get("notation") or "").strip() or None,
        title=(values.get("title") or "").strip() or None,
        review_status=TypeReviewStatus.NEW.value,
        in_report=False,
    )
    db.add(meter_type)
    db.flush()
    return meter_type


def code_entries(db: Session, type_id: int) -> list[dict[str, Any]]:
    _get(db, MeterMarketType, type_id, "Тип СИ")
    rows = db.scalars(
        select(MeterMarketCodeEntry)
        .where(MeterMarketCodeEntry.type_id == type_id)
        .order_by(MeterMarketCodeEntry.code, MeterMarketCodeEntry.id)
    ).all()
    return [
        {
            "id": row.id,
            "type_id": row.type_id,
            "code": row.code,
            "meaning": row.meaning,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        for row in rows
    ]


def save_code_entry(
    db: Session, values: dict[str, Any], *, type_id: int | None = None, entry_id: int | None = None, reapply: bool = True
) -> MeterMarketCodeEntry:
    """Запись «Расшифровки кодов». `reapply=False` — пересчёт сделает вызывающий после записи в журнал правок:
    своя запись аналитика применяется без отметки «проверено» (`ownership.own_code_entries`, раздел 190)."""

    code = (values.get("code") or "").strip()
    meaning = (values.get("meaning") or "").strip()
    if not code or not meaning:
        raise HTTPException(status_code=422, detail="Код и его значение не могут быть пустыми")
    entry = _get(db, MeterMarketCodeEntry, entry_id, "Расшифровка") if entry_id is not None else None
    if entry is None:
        _get(db, MeterMarketType, type_id, "Тип СИ")
    else:
        type_id = entry.type_id
    clash = db.scalar(
        select(MeterMarketCodeEntry).where(
            MeterMarketCodeEntry.type_id == type_id,
            MeterMarketCodeEntry.code == code,
            MeterMarketCodeEntry.id != entry_id if entry_id is not None else True,
        )
    )
    if clash is not None:
        raise HTTPException(status_code=409, detail=f"Код «{code}» у этого типа СИ уже расшифрован")
    if entry is None:
        entry = MeterMarketCodeEntry(type_id=type_id, code=code, meaning=meaning)
        db.add(entry)
    else:
        entry.code = code
        entry.meaning = meaning
    db.flush()
    if reapply:
        reapply_codebook(db, entry.type_id)
    return entry


def delete_code_entry(db: Session, entry_id: int) -> MeterMarketCodeEntry:
    entry = _get(db, MeterMarketCodeEntry, entry_id, "Расшифровка")
    db.delete(entry)
    db.flush()
    reapply_codebook(db, entry.type_id)
    return entry


def reapply_codebook(db: Session, type_id: int) -> None:
    """Справочник расшифровки кодов — источник интерфейса написаний (раздел 144): правка сразу пересчитывает
    интерфейс написаний типа в отчёте и детализации, не дожидаясь ночной загрузки."""

    interface_rules.apply_interface_codes(db.connection(), [type_id])
    interface_rules.apply_energomera_interfaces(db.connection(), [type_id])


_STATE_FIELDS = ("interface", "interface_review", "design", "phase")


def variant_state(db: Session, type_id: int) -> dict[int, tuple]:
    """Слепок написаний типа (и связанных типов) до правки справочника — для `code_effect`."""

    from app.services import meter_market_code_decoder as code_decoder

    ids = code_decoder.with_related_types(db.connection(), [type_id]) or [type_id]
    rows = db.execute(
        text(f"SELECT id, {', '.join(_STATE_FIELDS)} FROM meter_market_variants "
             "WHERE type_id = ANY(:ids) AND excluded_reason IS NULL"),
        {"ids": list(ids)},
    ).all()
    return {r[0]: tuple(r[1:]) for r in rows}


def code_effect(db: Session, type_id: int, code: str | None, before: dict[int, tuple]) -> dict[str, Any]:
    """Что сделала правка «Расшифровки кодов» (14.12.2026, раздел 191) — ответ аналитику сразу после сохранения.

    Аналитик: «внесла GB04 в расшифровку — она почему-то не сработала». Правка справочника не должна пропадать
    молча ни у одного производителя: в ответе — в скольких обозначениях типа код найден, сколько написаний
    изменилось и почему остальные остались как были (ручное решение, принятое пользователем, на согласовании,
    код вне позиции интерфейса, справочник не может прочитать код)."""

    from app.services import meter_market_code_decoder as code_decoder
    from app.services import meter_market_ownership as ownership

    after = variant_state(db, type_id)
    changed = [vid for vid, state in after.items() if before.get(vid) != state]
    result: dict[str, Any] = {"code": code, "found": 0, "changed": len(changed), "kept": [], "warning": None}
    if not code:
        return result
    conn = db.connection()
    book = code_decoder.load_codebooks(conn, [type_id]).get(type_id)
    target = next((c for c in (book.codes if book else []) if c.code == code.strip()), None)
    if target is None:
        result["warning"] = (
            "Код записан так, что его нельзя найти в обозначении (русские слова, пусто, служебная строка) — "
            "интерфейс и исполнение по нему не определяются"
        )
        return result
    if not (target.interface or target.design or target.phase or target.absence or (target.verbatim and book.module_group)):
        # «BPL03 — замена брака» у типа без записи «последняя группа — модуль связи», «S — реле»: код найден, но его
        # значение ничего не задаёт — об этом сразу, а не «изменилось 0» (раздел 193)
        result["warning"] = (
            f"Значение «{target.meaning}» не называет ни канал связи, ни исполнение, ни тип ПУ — интерфейс по коду "
            "не определяется. Для интерфейса назовите канал: RS-485, GSM, NB-IoT, LoRaWAN, ZigBee, Bluetooth, PLC, RF, "
            "Wi-Fi, Ethernet или «mod (…)»"
        )
    rows = db.execute(
        text("SELECT v.id, v.raw, v.interface_source, v.interface_review FROM meter_market_variants v "
             "WHERE v.type_id = :t AND v.excluded_reason IS NULL"),
        {"t": type_id},
    ).all()
    marks = ownership.touched(conn, [type_id])
    kept: dict[str, list] = {}
    changed_ids = set(changed)
    for vid, raw, source, review in rows:
        if not any(target is c for g in code_decoder.groups(raw, book) for c in g.codes):
            continue
        result["found"] += 1
        if vid in changed_ids:
            continue
        hits = code_decoder.interface_hits(raw, book) if target.interface else []
        if source == "manual":
            reason = "ручное решение по обозначению"
        elif marks.variant(vid, "interface"):
            reason = "значение принято или подтверждено пользователем"
        elif review:
            reason = f"на согласовании: {review}"
        elif target.interface and not any(h.code is target and not h.stray for h in hits):
            reason = "код стоит вне позиции интерфейса или его перекрывает код модуля связи"
        else:
            reason = "итог по обозначению уже был таким"
        slot = kept.setdefault(reason.split(":")[0] if reason.startswith("на согласовании") else reason, [0, raw, reason])
        slot[0] += 1
    result["kept"] = [{"reason": reason, "count": count, "example": example}
                      for count, example, reason in sorted(kept.values(), key=lambda v: -v[0])]
    if result["found"] == 0 and not result["warning"]:
        result["warning"] = (
            f"Код «{code.strip()}» не встретился ни в одном обозначении типа — проверьте написание "
            "(кириллица/латиница, «G(4)» или «G/4», лишний пробел) в «Проверке: как читаются обозначения»"
        )
    return result


# ── Производители, группы, пороги ──────────────────────────────────────────────────────────


def manufacturers(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT mf.id, mf.name, mf.synonyms, (SELECT count(*) FROM meter_market_types t WHERE t.manufacturer_id = mf.id) "
            "AS types, (SELECT count(*) FROM meter_market_modifications m JOIN meter_market_types t ON t.id = m.type_id "
            " WHERE t.manufacturer_id = mf.id) AS modifications, "
            "(SELECT count(*) FROM meter_market_modifications m JOIN meter_market_types t ON t.id = m.type_id "
            " JOIN meter_market_modification_attribute_reviews r ON r.modification_id = m.id AND r.status = 'pending' "
            " WHERE t.manufacturer_id = mf.id) AS attribute_review, "
            "(SELECT count(*) FROM meter_market_modifications m JOIN meter_market_types t ON t.id = m.type_id "
            " JOIN meter_market_modification_attribute_reviews r ON r.modification_id = m.id AND r.status = 'unresolved' "
            " WHERE t.manufacturer_id = mf.id) AS attribute_unresolved "
            "FROM meter_market_manufacturers mf ORDER BY mf.name"
        )
    ).mappings()
    return [dict(r) for r in rows]


def save_manufacturer(db: Session, manufacturer_id: int | None, name: str) -> MeterMarketManufacturer:
    name = clean_text(name) or ""
    if not name:
        raise HTTPException(status_code=422, detail="Название производителя не может быть пустым")
    clash = db.scalar(select(MeterMarketManufacturer).where(MeterMarketManufacturer.name == name))
    if clash is not None and clash.id != manufacturer_id:
        raise HTTPException(status_code=409, detail="Производитель с таким названием уже есть")
    if manufacturer_id is None:
        manufacturer = MeterMarketManufacturer(name=name, synonyms=[manufacturer_key(name)])
        db.add(manufacturer)
    else:
        manufacturer = _get(db, MeterMarketManufacturer, manufacturer_id, "Производитель")
        manufacturer.name = name
        key = manufacturer_key(name)
        if key not in manufacturer.synonyms:
            manufacturer.synonyms = [*manufacturer.synonyms, key]
    db.flush()
    return manufacturer


def groups(db: Session) -> list[dict[str, Any]]:
    names = dict(db.execute(text("SELECT id, name FROM meter_market_manufacturers")).all())
    result = []
    for group in db.scalars(select(MeterMarketGroup).order_by(MeterMarketGroup.name)):
        members = db.scalars(select(MeterMarketGroupMember).where(MeterMarketGroupMember.group_id == group.id)).all()
        result.append(
            {
                "id": group.id,
                "name": group.name,
                "members": [
                    {
                        "manufacturer_id": m.manufacturer_id,
                        "name": names.get(m.manufacturer_id),
                        "year_from": m.year_from,
                        "year_to": m.year_to,
                    }
                    for m in members
                ],
            }
        )
    return result


def save_group(db: Session, group_id: int | None, name: str, members: list[dict[str, Any]]) -> MeterMarketGroup:
    name = clean_text(name) or ""
    if not name:
        raise HTTPException(status_code=422, detail="Название группы не может быть пустым")
    for member in members:
        if member.get("year_from") and member.get("year_to") and member["year_from"] > member["year_to"]:
            raise HTTPException(status_code=422, detail="Год начала участия позже года окончания")
    group = MeterMarketGroup(name=name) if group_id is None else _get(db, MeterMarketGroup, group_id, "Группа")
    group.name = name
    db.add(group)
    db.flush()
    db.execute(text("DELETE FROM meter_market_group_members WHERE group_id = :g"), {"g": group.id})
    for member in members:
        db.add(
            MeterMarketGroupMember(
                group_id=group.id,
                manufacturer_id=member["manufacturer_id"],
                year_from=member.get("year_from"),
                year_to=member.get("year_to"),
            )
        )
    db.flush()
    return group


def delete_group(db: Session, group_id: int) -> None:
    db.delete(_get(db, MeterMarketGroup, group_id, "Группа"))
    db.flush()


def save_thresholds(db: Session, values: list[dict[str, Any]]) -> None:
    """Пороги баллов целиком: год → минимум. Пустой список не принимается — без порогов
    экран локализации не смог бы сказать, каким требованиям соответствует исполнение."""

    if not values:
        raise HTTPException(status_code=422, detail="Нужен хотя бы один порог баллов")
    years = [int(v["year"]) for v in values]
    if len(set(years)) != len(years):
        raise HTTPException(status_code=422, detail="Год порога указан дважды")
    db.execute(text("DELETE FROM meter_market_score_thresholds"))
    for value in values:
        db.add(MeterMarketScoreThreshold(year=int(value["year"]), min_score=float(value["min_score"])))
    db.flush()


def remap_auto(db: Session, type_id: int | None = None, *, recheck: bool = False) -> int:
    """Пересвести неразмеченные написания: по ключам уже размеченных и по шаблонам названий
    модификаций (`ModificationMatcher`) — после импорта или новой модификации в справочнике.

    `recheck` — заодно перепроверить автоматические привязки (после правки правил шаблонов,
    12.11.2026: «НЕВА СТ221 … BCS-G3E» было у «B» из-за буквы в «BCS»). Меняется привязка, только
    если шаблон дал другое исполнение; ключ, который человек разметил вручную, не трогается."""

    rows = db.execute(
        text(
            "SELECT DISTINCT ON (type_id, norm_key) type_id, norm_key, modification_id, mapped_by FROM meter_market_variants "
            "WHERE modification_id IS NOT NULL ORDER BY type_id, norm_key, mapped_by = 'manual' DESC"
        )
    ).all()
    # Полные обозначения вместо модификаций (раздел 172) — не шаблон и не адрес для привязки.
    raw_ids = naming.junk_ids(db)
    known = {(t, k): m for t, k, m, _ in rows if m not in raw_ids}
    manual_keys = {(t, k) for t, k, _, by in rows if by == "manual"}
    modifications = [tuple(r) for r in db.execute(text("SELECT id, type_id, name FROM meter_market_modifications"))
                     if r[0] not in raw_ids]
    by_name: dict[tuple[int, str], int] = {}
    for mod_id, mod_type, name in modifications:
        by_name.setdefault((mod_type, modification_key(name)), mod_id)
        known.setdefault((mod_type, modification_key(name)), mod_id)
    matcher = ModificationMatcher(modifications, dict(db.execute(text("SELECT id, notation FROM meter_market_types")).all()))
    # Запасной путь (20.11.2026): поверитель указал номер СИ соседнего типа («МИРТЕК-12-РУ-D1-…» под
    # 67661-17 МИРТЕК-232-РУ). Если в своём типе совпадения нет — ищем модификацию с тем же названием
    # (точно, с точностью до регистра/пробелов) у других типов того же производителя; берём только
    # однозначное совпадение.
    type_mf = dict(db.execute(text("SELECT id, manufacturer_id FROM meter_market_types")).all())
    by_mf_name: dict[tuple[Any, str], set[int]] = {}
    for mod_id, mod_type, name in modifications:
        by_mf_name.setdefault((type_mf.get(mod_type), modification_key(name)), set()).add(mod_id)

    def sibling(variant_type: int, key: str) -> int | None:
        found = by_mf_name.get((type_mf.get(variant_type), key), set())
        return next(iter(found)) if len(found) == 1 and type_mf.get(variant_type) is not None else None

    params: dict[str, Any] = {}
    where = "(modification_id IS NULL OR mapped_by = 'auto')" if recheck else "modification_id IS NULL"
    if type_id is not None:
        where += " AND type_id = :t"
        params["t"] = type_id
    updates = []
    ruled_updates = []
    numbers = dict(db.execute(text("SELECT id, mit_number FROM meter_market_types")).all())
    for variant_id, variant_type, key, raw, current in db.execute(
        text(f"SELECT id, type_id, norm_key, raw, modification_id FROM meter_market_variants WHERE {where}"), params
    ).all():
        # Правила аналитика (i-prom, 19.11.2026) главнее шаблонов; привязка — как ручная.
        ruled = next(
            (by_name[(variant_type, modification_key(n))] for n in rules.rule_candidates(numbers.get(variant_type), raw)
             if (variant_type, modification_key(n)) in by_name),
            None,
        )
        if ruled is not None:
            if ruled != current:
                ruled_updates.append({"m": ruled, "v": variant_id})
            continue
        if current is None:
            mod_id = known.get((variant_type, key)) or matcher.match(variant_type, key, raw) or sibling(variant_type, key)
        elif (variant_type, key) in manual_keys:
            continue
        else:
            mod_id = by_name.get((variant_type, key)) or matcher.match(variant_type, key, raw) or sibling(variant_type, key)
            if mod_id == current:
                continue
        if mod_id is not None:
            updates.append({"m": mod_id, "v": variant_id})
    if updates:
        db.execute(
            text("UPDATE meter_market_variants SET modification_id = :m, mapped_by = 'auto' WHERE id = :v"), updates
        )
    if ruled_updates:
        db.execute(
            text("UPDATE meter_market_variants SET modification_id = :m, mapped_by = 'manual' WHERE id = :v"), ruled_updates
        )
    db.flush()
    return len(updates) + len(ruled_updates)


# ── Окно правки ПП 890 / интерфейса и проверка справочника кодов (07.12.2026) ────────────────
#
# Аналитик 07.12.2026: «пытаюсь исправить вручную — тянет „нет“ для всех W9», «в расшифровку кодов добавляла M,
# но +mod не выводится». Оба раза правка молча делала не то, что ожидалось: карандаш менял модификацию целиком,
# а добавленный код перекрывался другим. Окно правки до сохранения показывает, кого изменит правка и что
# победит; проверка справочника — как прочитано обозначение и понят ли каждый код.

EDIT_FIELDS = ("smart_890", "interface")


def _effective_sources(field: str) -> str:
    if field == "smart_890":
        return (
            f"{report.SMART_SQL} AS value, {report.SMART_PICK_SQL} AS pick, "
            "v.smart_890 AS own_value, v.smart_890_source AS own_source, v.smart_890_note AS own_note"
        )
    return (
        f"{report.INTERFACE_SQL} AS value, CASE WHEN v.interface IS NOT NULL THEN 'v' ELSE 'm' END AS pick, "
        "v.interface AS own_value, v.interface_source AS own_source, v.interface_note AS own_note, "
        "v.interface_review AS review, v.interface_suggested AS suggested"
    )


def reapply_after_reset(db: Session, type_id: int, field: str) -> None:
    """Пересчёт правилами после «снять решение» — уже после записи в журнал правок (14.12.2026, раздел 189).

    `set_variant_*(None)` пересчитывает сразу, но журнал на тот момент ещё помнит решение пользователя, и пересчёт
    строку пропускает (раздел 165): значение оставалось пустым до ночной загрузки. Эндпоинт зовёт это после
    `edits.record`, когда последняя правка поля — уже «пусто»."""

    if field == "interface":
        interface_rules.apply_interface_codes(db.connection(), [type_id])
        interface_rules.apply_energomera_interfaces(db.connection(), [type_id])
    else:
        rules.apply_mirtek_protocol(db.connection())
        rules.apply_energomera_smart(db.connection())
        rules.apply_incotex_smart(db.connection())


def variant_twins(db: Session, variant_id: int, field: str) -> list[dict[str, Any]]:
    """Другие написания того же обозначения у того же типа — для правки ПП 890 и интерфейса (14.12.2026, раздел 189).

    Аналитик исправила интерфейс у «НАРТИС-Р1-С-1010-230-100-ZB», а соседняя строка с тем же обозначением (в Аршине
    с пробелами в начале) осталась прежней: «исправила, но в остальные позиции изменения не подтягиваются». Такие
    написания — один прибор (`twins.twin_key`, раздел 166: регистр, пробелы, скобки, кириллица/латиница), и решение
    у одного должно доставаться всем. `follows` — получит ли написание решение этой строки: да, если у него нет
    своего ручного решения или оно совпадает с решением этой строки (принимали вместе). Своё другое ручное решение —
    отдельный выбор аналитика, его не трогаем; такая группа останется в очереди «Расхождения»."""

    from app.services.meter_market_twins import twin_key

    if field not in EDIT_FIELDS:
        raise HTTPException(status_code=422, detail="Править из окна можно ПП 890 или интерфейс")
    variant = _get(db, MeterMarketVariant, variant_id, "Обозначение")
    value_col, source_col = ("smart_890", "smart_890_source") if field == "smart_890" else ("interface", "interface_source")
    key = twin_key(variant.raw)
    ids = [
        row.id
        for row in db.execute(
            text("SELECT id, raw FROM meter_market_variants WHERE type_id = :t AND id <> :v AND excluded_reason IS NULL"),
            {"t": variant.type_id, "v": variant.id},
        )
        if twin_key(row.raw) == key
    ]
    if not ids:
        return []
    rows = db.execute(
        text(
            f"SELECT v.id, v.raw, v.{value_col} AS own_value, v.{source_col} AS own_source, "
            "(SELECT coalesce(sum(mv.count), 0) FROM meter_verification_monthly mv WHERE mv.variant_id = v.id) AS count "
            "FROM meter_market_variants v WHERE v.id = ANY(:ids) ORDER BY count DESC, v.raw"
        ),
        {"ids": ids},
    ).mappings().all()
    mine_value, mine_source = getattr(variant, value_col), getattr(variant, source_col)
    result = []
    for row in rows:
        item = dict(row)
        item["follows"] = row["own_source"] != "manual" or (mine_source == "manual" and row["own_value"] == mine_value)
        result.append(item)
    return result


def edit_scope(db: Session, variant_id: int, field: str) -> dict[str, Any]:
    """Что изменит правка ПП 890 или интерфейса из таблицы приборов: только обозначение или вся модификация.

    Порядок старшинства (раздел 120, 122, 155):
    - ПП 890: решение у обозначения → ручное решение модификации → правило по коду в обозначении → модификация (ИИ);
    - интерфейс: решение у обозначения → по коду в обозначении → модификация.
    Поэтому правка модификации у ПП 890 перекрывает правило у всех её обозначений (кроме ручных), а у интерфейса
    не меняет обозначения, где интерфейс задан кодом. `follows` у обозначения модификации — поменяется ли оно."""

    if field not in EDIT_FIELDS:
        raise HTTPException(status_code=422, detail="Править из окна можно ПП 890 или интерфейс")
    variant = _get(db, MeterMarketVariant, variant_id, "Обозначение")
    columns = _effective_sources(field)
    base = (
        f"SELECT v.id, v.raw, v.modification_id, {columns}, "
        "(SELECT coalesce(sum(mv.count), 0) FROM meter_verification_monthly mv WHERE mv.variant_id = v.id) AS count "
        "FROM meter_market_variants v LEFT JOIN meter_market_modifications m ON m.id = v.modification_id "
    )
    current = dict(db.execute(text(base + "WHERE v.id = :v"), {"v": variant_id}).mappings().one())
    result: dict[str, Any] = {
        "field": field, "variant": current, "modification": None, "siblings": [],
        "twins": variant_twins(db, variant_id, field),
    }
    if variant.modification_id is None:
        return result
    mod = db.get(MeterMarketModification, variant.modification_id)
    review = characteristics.attributes_for(db, [mod.id]).get(mod.id, {}).get(field)
    if field == "smart_890":
        mod_value, mod_source = mod.smart_890, mod.smart_890_source
    else:
        mod_value, mod_source = mod.interface, (review or {}).get("source")
    result["modification"] = {
        "id": mod.id,
        "name": mod.name,
        "value": mod_value,
        "source": mod_source,
        "note": mod.smart_890_note if field == "smart_890" else (review or {}).get("reason"),
        "manual": mod_source == "manual",
    }
    siblings = [
        dict(r)
        for r in db.execute(
            text(base + "WHERE v.modification_id = :m AND v.excluded_reason IS NULL ORDER BY count DESC, v.raw"),
            {"m": mod.id},
        ).mappings()
    ]
    for item in siblings:
        if field == "smart_890":
            # Ручное решение модификации перекрывает правило по коду — меняются все, кроме решений у обозначения.
            item["follows"] = item["own_source"] != "manual"
        else:
            item["follows"] = item["own_value"] is None
    result["siblings"] = siblings
    return result


def code_preview(db: Session, type_id: int, raw: str | None = None, *, limit: int = 15) -> dict[str, Any]:
    """Как справочник расшифровки кодов типа читает обозначения: каждый код (понят ли — канал, исполнение,
    тип ПУ) и разбор обозначений — введённого аналитиком или самых частых обозначений типа из поверок."""

    from app.services import meter_market_code_decoder as code_decoder

    si_type = _get(db, MeterMarketType, type_id, "Тип СИ")
    entries = db.execute(
        text("SELECT id, code, meaning FROM meter_market_code_entries WHERE type_id = :t ORDER BY code, id"), {"t": type_id}
    ).all()
    book = code_decoder.codebook([(e.code, e.meaning) for e in entries], si_type.notation)
    table = interface_rules.parse_table(si_type.interface_codes)
    parsed = {c.code: c for c in book.codes}
    understood = []
    for entry in entries:
        code = parsed.get(entry.code.strip())
        roles = []
        if code is not None:
            if code.channels:
                roles.append("интерфейс: " + interface_rules.join_label(list(code.channels)))
            elif code.verbatim and book.module_group:
                roles.append(f"интерфейс: «{code.verbatim}» — как записано (код модуля связи)")
            elif code.vague:
                roles.append(f"интерфейс: {code.vague} — внесите точные коды с каналом, иначе на согласование")
            elif code.ambiguous:
                roles.append("интерфейс 2400 МГц без названия канала — на согласование")
            if code.absence:
                roles.append("без этого кода: " + interface_rules.join_label(list(code.absence)))
            if code.design:
                roles.append("исполнение: " + code_decoder.DESIGN_TITLES.get(code.design, code.design))
            if code.phase:
                roles.append("тип ПУ: " + code.phase)
        ignored = code is None and not any(a.note.startswith(entry.code.strip()) for a in book.design_absence)
        understood.append({
            "id": entry.id,
            "code": entry.code,
            "roles": roles,
            "ignored": ignored and not entry.code.strip().lower().startswith("(все"),
        })

    def decode(value: str, count: int | None = None) -> dict[str, Any]:
        decision = interface_rules.decode_with_codebook(value, book, table) if book else None
        if decision is None and table:
            decision = interface_rules.decode(value, table)
        design, phase = code_decoder.attributes(value, book) if book else (None, None)
        return {
            "raw": value,
            "count": count,
            "groups": [
                {"text": g.text, "codes": [c.code for c in g.codes]} for g in code_decoder.groups(value, book)
            ] if book else [],
            "interface": decision.label if decision else None,
            "interface_review": decision.review if decision else None,
            "interface_suggested": decision.suggested if decision else None,
            "interface_note": decision.note if decision else None,
            "design": (code_decoder.DESIGN_TITLES.get(design.value, design.value) if design.value else "противоречие")
            if design else None,
            "design_note": design.note if design else None,
            "phase": (phase.value or "противоречие") if phase else None,
        }

    if raw and raw.strip():
        samples = [decode(raw.strip())]
    else:
        rows = db.execute(
            text(
                "SELECT v.raw, coalesce(sum(mv.count), 0) AS count FROM meter_market_variants v "
                "LEFT JOIN meter_verification_monthly mv ON mv.variant_id = v.id "
                "WHERE v.type_id = :t AND v.excluded_reason IS NULL GROUP BY v.raw ORDER BY 2 DESC, 1 LIMIT :n"
            ),
            {"t": type_id, "n": limit},
        ).all()
        samples = [decode(r.raw, int(r.count)) for r in rows]
    return {
        "type_id": type_id,
        "entries": understood,
        "samples": samples,
        "confirmed": bool(si_type.codes_confirmed or (si_type.interface_codes or "").strip()),
        "confirmed_by_table": bool((si_type.interface_codes or "").strip()),
        "conflicts": _code_conflicts(db, type_id, book, table),
    }


def _code_conflicts(db: Session, type_id: int, book: Any, table: Any, *, limit: int = 2000) -> dict[str, Any]:
    """Обозначения, где интерфейс по коду расходится с модификацией (раздел 158): что изменится в отчёте,
    если отметить справочник проверенным, — до отметки они «На согласовании», в отчёте модификация.

    С 16.12.2026 (раздел 201) — все обозначения с id, а не 12 самых частых: в окне подтверждения аналитик снимает
    отметку с тех, где код дал неверно («верны все, кроме одной позиции»)."""

    rows = db.execute(
        text(
            "SELECT v.id, v.raw, m.interface AS mod_interface, coalesce(sum(mv.count), 0) AS count FROM meter_market_variants v "
            "JOIN meter_market_modifications m ON m.id = v.modification_id "
            "LEFT JOIN meter_verification_monthly mv ON mv.variant_id = v.id "
            "WHERE v.type_id = :t AND v.excluded_reason IS NULL AND v.interface_source IS DISTINCT FROM 'manual' "
            "GROUP BY v.id, v.raw, m.interface ORDER BY count DESC, v.raw"
        ),
        {"t": type_id},
    ).all()
    found = []
    # Что подтверждается, если расхождений нет (17.12.2026, раздел 219): окно с одной фразой «ничего не изменится»
    # выглядело пустым. Совпало — код дал тот же интерфейс, что у модификации; не определяется — кода интерфейса
    # в обозначении нет (или канал зависит от номера), интерфейс и после отметки — из модификации.
    agreed = [0, 0]
    undecided = [0, 0]
    for r in rows:
        d = interface_rules.decode_with_codebook(r.raw, book, table) if book else None
        if d is None or d.label is None:
            undecided[0] += 1
            undecided[1] += int(r.count)
            continue
        _, review = interface_rules.guard_against_modification(d, r.mod_interface, confirmed=False)
        if review and not d.from_description:
            found.append({"id": r.id, "raw": r.raw, "count": int(r.count), "code": d.label, "modification": r.mod_interface})
        elif not review:
            agreed[0] += 1
            agreed[1] += int(r.count)
    return {
        "variants": len(found),
        "verifications": sum(f["count"] for f in found),
        "examples": found[:limit],
        "agreed": {"variants": agreed[0], "verifications": agreed[1]},
        "undecided": {"variants": undecided[0], "verifications": undecided[1]},
    }
