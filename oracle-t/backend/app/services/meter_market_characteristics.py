"""Справочник приборов: источник характеристик, доказательства и разбор описания типа (27.11.2026).

Значение остаётся в обычных полях модификации, а здесь хранится его происхождение. Ручное
решение не перезаписывается; скрипт имеет приоритет над ещё не подтверждённым ответом ИИ.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.adapters.fgis import FgisAdapter
from app.models.meter_market import (
    AttributeReviewStatus,
    AttributeSource,
    MappedBy,
    MeterMarketAttributeReview,
    MeterMarketModification,
    MeterMarketType,
    MeterMarketVariant,
)
from app.services import meter_market_interface as interface_rules

TRACKED_FIELDS = ("phase", "design", "interface", "mpi_years", "smart_890")
UNKNOWN_VALUES = {None, "", "nd", "н/д", "нет данных"}


class DescriptionUnavailableError(ValueError):
    """Описание не получено: это пробел источника, а не неудачный запрос к модели."""


class DescriptionNotFoundError(DescriptionUnavailableError):
    """Даже после точного поиска по ГРСИ в карточке нет файла «Описание типа»."""


@dataclass(frozen=True)
class AttributeProposal:
    value: Any
    reason: str
    evidence: list[dict[str, Any]] = field(default_factory=list)
    confidence: str = "high"


def _known(value: Any) -> bool:
    return value not in UNKNOWN_VALUES


def _review(db: Session, modification_id: int, field_name: str) -> MeterMarketAttributeReview | None:
    return db.scalar(
        select(MeterMarketAttributeReview).where(
            MeterMarketAttributeReview.modification_id == modification_id,
            MeterMarketAttributeReview.field_name == field_name,
        )
    )


def apply_attribute(
    db: Session,
    modification: MeterMarketModification,
    field_name: str,
    value: Any,
    *,
    source: str,
    status: str,
    reason: str = "",
    evidence: list[dict[str, Any]] | None = None,
    confidence: str | None = None,
    only_if_unknown: bool = False,
    force: bool = False,
) -> bool:
    """Записать значение и его происхождение. Возвращает, изменилось ли значение/метаданные."""

    if field_name not in TRACKED_FIELDS:
        raise ValueError(f"Неизвестная характеристика: {field_name}")
    if modification.id is None:
        db.add(modification)
        db.flush()
    review = _review(db, modification.id, field_name)
    if not force and review is not None and review.source == AttributeSource.MANUAL.value:
        return False
    current = getattr(modification, field_name)
    pending_ai = (
        review is not None
        and review.source == AttributeSource.AI.value
        and review.status == AttributeReviewStatus.PENDING.value
    )
    if only_if_unknown and _known(current) and not pending_ai:
        return False
    changed = current != value
    if changed:
        setattr(modification, field_name, value)
    # Источник пишется и при том же значении (замечание аналитика 04.12.2026 «пыталась внести изменения
    # вручную, но они не сохраняются»): «нет» вручную поверх «нет» от ИИ оставляло источник `ai`, и правило по
    # обозначению у написания продолжало перекрывать модификацию — ручное решение молча терялось.
    if field_name == "smart_890" and (changed or modification.smart_890_source != source):
        modification.smart_890_source = source
        modification.smart_890_note = reason[:500] or None
        modification.smart_890_at = datetime.now(timezone.utc)
        changed = True
    if review is None:
        review = MeterMarketAttributeReview(modification_id=modification.id, field_name=field_name)
        db.add(review)
    metadata = (source, status, confidence or None, reason or None, evidence or [])
    old_metadata = (review.source, review.status, review.confidence, review.reason, review.evidence)
    review.source = source
    review.status = status
    review.confidence = confidence or None
    review.reason = reason or None
    review.evidence = evidence or []
    review.updated_at = datetime.now(timezone.utc)
    db.flush()
    return changed or metadata != old_metadata


def mark_unresolved(
    db: Session,
    modification: MeterMarketModification,
    field_name: str,
    *,
    source: str,
    reason: str,
    confidence: str | None = None,
) -> bool:
    current = getattr(modification, field_name)
    review = _review(db, modification.id, field_name)
    if review is not None and review.source == AttributeSource.MANUAL.value:
        return False
    if _known(current) and (review is None or review.status != AttributeReviewStatus.PENDING.value):
        return False
    unknown = "nd" if field_name == "design" else None
    return apply_attribute(
        db,
        modification,
        field_name,
        unknown,
        source=source,
        status=AttributeReviewStatus.UNRESOLVED.value,
        reason=reason,
        confidence=confidence,
        force=True,
    )


def attributes_for(db: Session, modification_ids: list[int]) -> dict[int, dict[str, dict[str, Any]]]:
    if not modification_ids:
        return {}
    rows = db.scalars(
        select(MeterMarketAttributeReview).where(MeterMarketAttributeReview.modification_id.in_(modification_ids))
    ).all()
    result: dict[int, dict[str, dict[str, Any]]] = {}
    for row in rows:
        result.setdefault(row.modification_id, {})[row.field_name] = {
            "source": row.source,
            "status": row.status,
            "confidence": row.confidence,
            "reason": row.reason,
            "evidence": row.evidence or [],
            "updated_at": row.updated_at,
        }
    return result


def reset_attribute(db: Session, modification: MeterMarketModification, field_name: str) -> bool:
    """Снять ручное решение, чтобы следующий разбор снова мог заполнить поле."""

    review = _review(db, modification.id, field_name)
    if review is None or review.source != AttributeSource.MANUAL.value:
        return False
    db.delete(review)
    db.flush()
    return True


def confirm_attribute(db: Session, modification: MeterMarketModification, field_name: str) -> bool:
    review = _review(db, modification.id, field_name)
    if review is None or review.status != AttributeReviewStatus.PENDING.value:
        return False
    review.source = AttributeSource.MANUAL.value
    review.status = AttributeReviewStatus.CONFIRMED.value
    review.updated_at = datetime.now(timezone.utc)
    if field_name == "smart_890":
        modification.smart_890_source = AttributeSource.MANUAL.value
    db.flush()
    return True


def reject_attribute(db: Session, modification: MeterMarketModification, field_name: str) -> bool:
    review = _review(db, modification.id, field_name)
    if review is None or review.status != AttributeReviewStatus.PENDING.value:
        return False
    unknown = "nd" if field_name == "design" else None
    reason = f"Предложение ИИ отклонено аналитиком. {review.reason or ''}".strip()
    apply_attribute(
        db,
        modification,
        field_name,
        unknown,
        source=AttributeSource.MANUAL.value,
        status=AttributeReviewStatus.UNRESOLVED.value,
        reason=reason,
        force=True,
    )
    if field_name == "smart_890":
        modification.smart_890_source = AttributeSource.MANUAL.value
        modification.smart_890_note = reason
    db.flush()
    return True


# ── Описание типа и его релевантные разделы ────────────────────────────────────────────────


def description_text(db: Session, meter_type: MeterMarketType) -> str | None:
    if meter_type.description_type_text:
        return meter_type.description_type_text
    return db.execute(
        text(
            "SELECT description_type_text FROM si_types WHERE si_code = :c AND description_type_text IS NOT NULL "
            "ORDER BY length(description_type_text) DESC LIMIT 1"
        ),
        {"c": meter_type.mit_number},
    ).scalar()


def refresh_description(db: Session, meter_type: MeterMarketType, *, adapter: FgisAdapter | None = None) -> str:
    row = db.execute(
        text(
            "SELECT description_type_url, description_type_mirror_url, description_type_version FROM si_types "
            "WHERE si_code = :c ORDER BY length(description_type_text) DESC NULLS LAST LIMIT 1"
        ),
        {"c": meter_type.mit_number},
    ).first()
    url = meter_type.description_type_url or (row[0] if row else None) or ""
    mirror = meter_type.description_type_mirror_url or (row[1] if row else None)
    adapter = adapter or FgisAdapter()
    if not url and not mirror:
        found = adapter.find_by_code(meter_type.mit_number)
        if found is not None:
            url = found.description_type_url or ""
            mirror = found.description_type_mirror_url
            meter_type.description_type_version = found.description_type_version or meter_type.description_type_version
            meter_type.title = found.type_name or meter_type.title
            meter_type.notation = found.notation or meter_type.notation
    if not url and not mirror:
        raise DescriptionNotFoundError(f"У типа {meter_type.mit_number} нет «Описания типа» в карточке ФГИС")
    extracted = adapter.fetch_description_type_text(url, mirror_url=mirror)
    if not extracted:
        raise DescriptionUnavailableError(f"«Описание типа» {meter_type.mit_number} не загрузилось ни из ФГИС, ни из зеркала")
    meter_type.description_type_url = url or None
    meter_type.description_type_mirror_url = mirror
    meter_type.description_type_version = meter_type.description_type_version or (row[2] if row else None)
    meter_type.description_type_text = extracted
    meter_type.description_type_fetched_at = datetime.now(timezone.utc)
    db.flush()
    return extracted


_STRUCTURE = re.compile(r"структур\w*\s+(?:условного\s+)?обозначени|условн\w*\s+обозначени\w*\s+счетчик", re.I)
_RELEVANT = re.compile(
    r"основной\s+интерфейс|дополнительные\s+интерфейсы|наличие\s+(?:дополнительных\s+)?интерфейсов(?:\s+связи)?|"
    r"технические\s+характеристики|тип\s+корпуса",
    re.I,
)
_DESCRIPTION_HEAD = re.compile(r"описание\s+средства\s+измерени", re.I)


def relevant_description(description: str, *, max_chars: int = 30_000) -> str:
    """Все разнесённые по документу блоки, нужные для расшифровки обозначения.

    У ФОБОС структура корпуса и таблица интерфейсов находятся на пяти листах друг от друга;
    одно окно после слова «структура» поэтому теряло G(n).
    """

    head = _DESCRIPTION_HEAD.search(description)
    start = head.start() if head else 0
    windows = [(start, min(len(description), start + 2500))]
    for match in list(_STRUCTURE.finditer(description)) + list(_RELEVANT.finditer(description)):
        begin = max(start, match.start() - 500)
        windows.append((begin, min(len(description), match.start() + 7000)))
    merged: list[list[int]] = []
    for begin, end in sorted(windows):
        if merged and begin <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([begin, end])
    result = "\n…\n".join(description[begin:end] for begin, end in merged)
    return result[:max_chars]


def _page_at(description: str, position: int) -> str | None:
    pages = list(re.finditer(r"Лист\s+№\s*(\d+)", description[:position], re.I))
    return pages[-1].group(1) if pages else None


def _evidence(description: str, *, code: str, quote: str, anchor: str | None = None) -> list[dict[str, Any]]:
    position = description.find(anchor or quote)
    if position < 0:
        position = description.find(quote[:80])
    return [{
        "code": code,
        "page": _page_at(description, max(position, 0)),
        "quote": quote.strip()[:1200],
    }]


# ── Детерминированная расшифровка ──────────────────────────────────────────────────────────


def _mir_family(raw: str, description: str) -> str | None:
    if "МИР С-04" not in description or "МИР С-05" not in description or "МИР С-07" not in description:
        return None
    match = re.search(r"МИР\s+С-0([457])(?:\.|\s)", raw, re.I)
    return match.group(1) if match else None


def _mir_design(raw: str, description: str) -> AttributeProposal | None:
    parts = raw.upper().translate(interface_rules._CYR_TO_LAT).split("-")
    if len(parts) < 4 or parts[-1] not in ("D", "M"):
        return None
    # Дополнительные функции — группа из одних букв E, S, Z, G, F (наружная установка, DIN-рейка, разъёмы антенн) после
    # группы функций. До 16.12.2026 бралась просто группа перед протоколом, и у «…-RR-S2T2HQ-D» S функций (слаботочное
    # реле, «S2» — два реле) читалась как DIN-рейка; аналитик: «первое встречающееся S — реле, вторая S — DIN-рейка»,
    # такие счётчики — шкафные (раздел 201).
    current = next((index for index, part in enumerate(parts) if re.match(r"\s*\d\(", part)), None)
    groups = [g.strip() for g in parts[current + 1:-1]] if current is not None else parts[-3:-1]
    candidates = groups[1:] if len(groups) > 1 else groups
    functions = next((g for g in reversed(candidates) if re.fullmatch(r"[ESZGF]+", g)), "")
    if "E" in functions:
        kind, code, quote = "split", "E", "E – счетчик наружной установки"
        reason = "E в дополнительных функциях — наружная установка"
    elif "S" in functions:
        kind, code, quote = "din", "S", "S – счетчик внутренней установки на DIN-рейку"
        reason = "S в дополнительных функциях — внутренняя установка на DIN-рейку"
    else:
        kind, code, quote = "cabinet", "нет S/E", "S – счетчик внутренней установки на DIN-рейку"
        reason = "В дополнительных функциях нет S (DIN) и E (наружная установка) — исполнение на щит"
    return AttributeProposal(kind, reason, _evidence(description, code=code, quote=quote))


def _mir_interface(raw: str, description: str) -> AttributeProposal | None:
    parts = raw.upper().translate(interface_rules._CYR_TO_LAT).split("-")
    if len(parts) < 4 or parts[-1] not in ("D", "M"):
        return None
    current = next((index for index, part in enumerate(parts) if part.startswith("5(")), None)
    if current is None or current + 1 >= len(parts):
        return None
    codes = parts[current + 1]
    labels: list[str] = []
    explanations: list[str] = []
    evidence: list[dict[str, Any]] = []
    rules = (
        ("G", "GSM", "Gn – интерфейс GSM"),
        ("R", "RS", "Rn – интерфейс RS-485"),
        ("P", "PLC", "Pn – интерфейс PLC"),
        ("E", "Ethernet", "En – интерфейс Ethernet"),
        ("Z", "ZigBee", "Zn – интерфейс ZigBee"),
        ("B", "Bluetooth", "Bn – интерфейс Bluetooth"),
        ("F", "RF", "Fn – радиоинтерфейс"),
    )
    for letter, label, quote in rules:
        if letter not in codes:
            continue
        actual = "NB-IoT" if letter == "G" and codes.startswith("G5") else label
        if actual not in labels:
            labels.append(actual)
            explanations.append(f"{'G5' if actual == 'NB-IoT' else letter} — {actual}")
            evidence.extend(_evidence(description, code=letter, quote=quote))
    if not labels:
        return None
    return AttributeProposal(interface_rules.join_label(labels), "; ".join(explanations), evidence)


def _mir_attributes(raw: str, description: str, family: str) -> dict[str, AttributeProposal]:
    phase = "1ф" if family == "5" else "3ф"
    phase_quote = next(
        (line.strip() for line in description.splitlines() if f"Счетчики МИР С-0{family} предназначены" in line),
        f"Счетчики МИР С-0{family}",
    )
    result = {"phase": AttributeProposal(phase, f"Фазность по семейству МИР С-0{family}", _evidence(description, code=phase, quote=phase_quote))}
    if design := _mir_design(raw, description):
        result["design"] = design
    if interface := _mir_interface(raw, description):
        result["interface"] = interface
    if family == "5":
        result["smart_890"] = AttributeProposal(
            True,
            "Все МИР С-05 соответствуют ПП 890 по уточнению аналитика от 27.11.2026",
            confidence="high",
        )
    return result


def _fobos_base_design(raw: str, description: str) -> AttributeProposal | None:
    normalized = raw.upper().translate(interface_rules._CYR_TO_LAT)
    if "IQO" not in normalized or re.search(r"SМ?\(\d+\)", normalized):
        return None
    quote = "S(n) - счетчик исполнения «Сплит»"
    return AttributeProposal(
        "cabinet",
        "В обозначении нет S(n)/SM(n) — шкафное исполнение; отсутствие M(n) означает только отсутствие сменного модуля",
        _evidence(description, code="нет S(n)", quote=quote),
    )


def _phase(description: str) -> AttributeProposal | None:
    head = description[:4000]
    value = "1ф" if re.search(r"однофазн", head, re.I) else "3ф" if re.search(r"тр[её]хфазн", head, re.I) else None
    if value is None:
        return None
    line = next((line.strip() for line in head.splitlines() if "счетчик" in line.lower() and "фазн" in line.lower()), value)
    return AttributeProposal(value, f"Фазность указана в наименовании типа: {line}", _evidence(description, code=value, quote=line))


_DESIGN_LINE = re.compile(
    r"^\s*(?:[–—-]\s*)?([SС][MМ]?\(n\)|[SС][MМ]?\(\d+\)|[MМ]\(n\)|[MМ]\(\d+\)|W\d+[A-Z]?|D\d+[A-Z]?|SP\d+)\s+"
    r"[–—-]\s+(.+)$",
    re.I | re.M,
)


def _design_kind(text: str) -> str | None:
    if re.search(r"DIN|рейк", text, re.I):
        return "din"
    if re.search(r"сплит", text, re.I):
        return "split"
    if re.search(r"шкаф|щиток|винт", text, re.I):
        return "cabinet"
    return None


def _design(raw: str, description: str) -> AttributeProposal | None:
    normalized = raw.upper().translate(interface_rules._CYR_TO_LAT)
    for match in _DESIGN_LINE.finditer(description):
        documented, explanation = match.groups()
        kind = _design_kind(explanation)
        if kind is None:
            continue
        code = documented.upper().translate(interface_rules._CYR_TO_LAT)
        if "(N)" in code:
            pattern = re.escape(code).replace(r"\(N\)", r"\(\d+\)")
        else:
            pattern = re.escape(code)
        left_boundary = "" if "(" in code else r"(?<![A-Z0-9])"
        found = re.search(left_boundary + pattern + r"(?![A-Z0-9])", normalized)
        if found:
            quote = match.group(0).strip()
            return AttributeProposal(
                kind,
                f"{found.group(0)} — {explanation.strip()}",
                _evidence(description, code=found.group(0), quote=quote),
            )
    return None


def script_attributes(raw: str, description: str) -> dict[str, AttributeProposal]:
    if family := _mir_family(raw, description):
        return _mir_attributes(raw, description, family)
    result: dict[str, AttributeProposal] = {}
    if phase := _phase(description):
        result["phase"] = phase
    if design := _design(raw, description):
        result["design"] = design
    elif "ФОБОС" in raw.upper() and "ФОБОС" in description.upper():
        if base_design := _fobos_base_design(raw, description):
            result["design"] = base_design
        elif "IQO" not in raw.upper().translate(interface_rules._CYR_TO_LAT):
            result["design"] = AttributeProposal(
                "nd",
                "В обозначении нет структуры исполнения — н/д; корпус другой модификации не подставляется",
            )
    table = interface_rules.parse_table(interface_rules.codes_from_description(description))
    if table:
        decision = interface_rules.decode(raw, table)
        if decision.review is None and decision.label and decision.label != interface_rules.NO_INTERFACE:
            label = decision.label
            reason = decision.note
            evidence: list[dict[str, Any]] = []
            for code in decision.codes:
                if "(" in code:
                    letter = code.split("(", 1)[0]
                    line = next((line.strip() for line in description.splitlines() if re.search(re.escape(letter) + r"\((?:1|n)\)", line, re.I)), "")
                else:
                    line = next((line.strip() for line in description.splitlines() if code in line and "интерфейс" in line.lower()), "")
                if line:
                    evidence.extend(_evidence(description, code=code, quote=line))
            if (
                re.search(r"нет\s+символа\s+W\s*[-–—]\s*счетчик\s+c\s+радиомодемом", description, re.I)
                and re.search(r"NB[- ]?Fi", description, re.I)
                and not re.search(r"(?<![A-Z0-9])W(?![A-Z0-9])", raw.upper())
            ):
                label = interface_rules.join_label(interface_rules.split_label(label) + ["NB-Fi"])
                reason += "; нет символа W — встроенный радиомодем NB-Fi"
                line = next(line.strip() for line in description.splitlines() if re.search(r"нет\s+символа\s+W", line, re.I))
                evidence.extend(_evidence(description, code="нет W", quote=line))
            if not evidence:
                evidence = _evidence(description, code=", ".join(decision.codes), quote=reason, anchor="интерфейс")
            result["interface"] = AttributeProposal(label, reason, evidence)
    if "ФОБОС" in raw.upper() and "ФОБОС" in description.upper():
        if _fobos_module_slot(raw):
            # M(n)/SM(n) — «с возможностью установки сменного модуля связи»: «+ mod» (аналитик 07.12.2026)
            current = result.get("interface")
            channels = interface_rules.split_label(current.value) if current else []
            reason = (current.reason + "; " if current else "") + "M(n)/SM(n) — место под сменный модуль связи: mod"
            result["interface"] = AttributeProposal(
                interface_rules.join_label(channels + ["mod"]), reason, current.evidence if current else []
            )
        elif "interface" not in result:
            result["interface"] = AttributeProposal(
                interface_rules.NO_INTERFACE,
                "В обозначении нет кода интерфейса — н/д; интерфейс другой модификации не подставляется",
            )
    return result


def _fobos_module_slot(raw: str) -> bool:
    """Есть ли в группе опций ФОБОС код M(n) или SM(n): буквы опций склеены («IQOG(4)LM(1)»), и буква M
    встречается только в этих кодах. Группы с цифрами в начале («5(80)А», «230В») и само «ФОБОС» не опции."""

    normalized = raw.upper().translate(interface_rules._CYR_TO_LAT)
    for token in re.split(r"[-\s]+", normalized):
        letters = re.sub(r"\(\d+\)", "", token)
        if re.fullmatch(r"[A-Z]+", letters) and "M" in letters:
            return True
    return False


def _code_interface(db: Session, meter_type: MeterMarketType) -> Any:
    """Интерфейс по коду — так же, как в отчёте: «Расшифровка кодов» типа и его таблица кодов, затем
    `guard_against_modification` (разделы 144, 158–159). None — у типа нет ни того, ни другого.

    08.12.2026: полный опрос брал интерфейс по таблице, собранной из описания типа, где «MOD/n» не канал. У
    МИРТЕК-12-РУ «…-RS485-MOD-P2-B-D» выходило «RS» вместо «RS, mod» модификации D17-2 — скрипт «расщеплял» её:
    заводил модификацию с именем всего написания, переводил на неё 66 865 поверок и переписывал интерфейс
    написания «RS, mod → RS». Расшифровка по описанию не должна расходиться с модификацией (раздел 158), а
    проверенный справочник аналитика главнее описания — его и спрашиваем."""

    book = interface_rules.codes.load_codebooks(db.connection(), [meter_type.id]).get(meter_type.id)
    table = interface_rules.parse_table(meter_type.interface_codes)
    if not book and not table:
        return None
    confirmed = bool(meter_type.codes_confirmed) or bool((meter_type.interface_codes or "").strip())
    own = interface_rules.ownership.own_code_entries(db.connection(), [meter_type.id]).get(meter_type.id, frozenset())

    def decide(raw: str, mod_interface: str | None) -> AttributeProposal | None:
        # тем же правилом, что отчёт (`interface_rules.decide`, раздел 190); Энергомера — без её запасного правила:
        # оно о написании, а не о модификации
        verdict = interface_rules.decide(raw, book, table, mod_interface, confirmed=confirmed, own_codes=own)
        if verdict is None:
            return None
        label, review = verdict.label, verdict.review
        if review or not label or label == interface_rules.NO_INTERFACE:
            return None  # не решено (или «нет кода») — модификацию не расщепляем и не переписываем
        return AttributeProposal(label, verdict.decision.note)

    return decide


_SIBLING_LABELS = {"din": "DIN-рейка", "cabinet": "шкафное", "split": "сплит"}


def _design_label(design: str) -> str:
    return _SIBLING_LABELS.get(design, design)


def design_sibling(
    db: Session, parent: MeterMarketModification, design: str, *, reason: str, by: str = "script"
) -> MeterMarketModification:
    """Запись «<модификация> (<исполнение>)» для написаний с другим исполнением по коду (08.12.2026, раздел 172).

    Раньше полный опрос при любом расхождении копировал модификацию и называл копию полным написанием
    поверителя («НАРТИС-И100-W113-2-A1R1-230-5-100A-…»). Теперь — короткое имя от записи аналитика, все прочие
    поля — её же (РПП, баллы, МПИ), а исполнение — по коду. Заводится в песочнице: в «Предпросмотре» это новая
    модификация, имя можно поправить до принятия; ночью сама не заводится."""

    from app.services.meter_market_naming import remember_why
    from app.services.meter_market_normalize import modification_key

    name = f"{parent.name} ({_design_label(design)})"[:500]
    key = modification_key(name)
    existing = next(
        (mod for mod in db.scalars(select(MeterMarketModification).where(MeterMarketModification.type_id == parent.type_id))
         if modification_key(mod.name) == key),
        None,
    )
    if existing is not None:
        return existing
    target = MeterMarketModification(type_id=parent.type_id, name=name)
    for column in parent.__table__.columns:
        if column.name not in {"id", "name", "created_at", "updated_at", "comment", "design"}:
            setattr(target, column.name, getattr(parent, column.name))
    now = datetime.now(timezone.utc)
    target.design = "nd"
    origin = "уборкой справочника" if by == "cleanup" else "скриптом по описанию типа"
    target.comment = f"Заведено {origin} ({now:%d.%m.%Y}): {reason}"[:1000]
    db.add(target)
    db.flush()
    apply_attribute(
        db, target, "design", design, source=AttributeSource.SCRIPT.value,
        status=AttributeReviewStatus.CONFIRMED.value, reason=reason, force=True,
    )
    db.info.setdefault("mod_parent", {})[(parent.type_id, key)] = parent.id
    remember_why(db, "mod", parent.type_id, key, reason, "high", by=by)
    return target


def apply_script_to_type(
    db: Session, meter_type: MeterMarketType, description: str | None = None, *, recheck: bool = False
) -> int:
    """Заполнить модификации типа доказанными скриптом значениями, не трогая ручные решения.

    Полный опрос (`recheck`) может исправить старое значение скрипта/ИИ; опрос пустых — нет.
    """

    description = description or description_text(db, meter_type)
    if not description:
        return 0
    changed = 0
    modifications = db.scalars(
        select(MeterMarketModification).where(MeterMarketModification.type_id == meter_type.id)
    ).all()
    by_code = _code_interface(db, meter_type)

    def attributes_of(raw: str, mod_interface: str | None) -> dict[str, AttributeProposal]:
        result = script_attributes(raw, description)
        if by_code is not None:
            result.pop("interface", None)
            if proposal := by_code(raw, mod_interface):
                result["interface"] = proposal
        return result

    for modification in modifications:
        for field_name, proposal in attributes_of(modification.name, modification.interface).items():
            changed += apply_attribute(
                db,
                modification,
                field_name,
                proposal.value,
                source=AttributeSource.SCRIPT.value,
                status=AttributeReviewStatus.CONFIRMED.value,
                reason=proposal.reason,
                evidence=proposal.evidence,
                confidence=proposal.confidence,
                only_if_unknown=not recheck,
            )
    if recheck:
        # 08.12.2026 (раздел 172): написание не раскалывает модификацию. Интерфейс и ПП 890 по коду — свойства
        # написания (`variants.interface`/`smart_890`, отчёт берёт их раньше модификации, раздел 122), с
        # «Расшифровкой кодов» у типа или без неё. Другое исполнение по коду — запись «<модификация> (шкаф)»
        # (`design_sibling`), а не копия с именем всего написания. На другую существующую запись скрипт не
        # переводит: подобрать модификацию по совпавшим атрибутам — не значит узнать её («SP1-2» с ZigBee —
        # не «W112-2» с ZigBee). Фаза — по описанию типа, у всех написаний одна: расхождение правит модификацию.
        from app.services import meter_market_code_decoder as code_decoder
        from app.services.meter_market_naming import junk_ids, remember_why

        has_codebook = bool(code_decoder.load_codebooks(db.connection(), [meter_type.id]).get(meter_type.id))
        raw_ids = junk_ids(db, [meter_type.id])
        variants = db.scalars(
            select(MeterMarketVariant).where(MeterMarketVariant.type_id == meter_type.id)
        ).all()
        current_mods = {mod.id: mod for mod in modifications}
        for variant in variants:
            if variant.mapped_by == MappedBy.MANUAL.value or variant.modification_id not in current_mods:
                continue
            current = current_mods[variant.modification_id]
            attributes = attributes_of(variant.raw, current.interface)
            design = attributes.get("design")
            # С «Расшифровкой кодов» исполнение написания пишет `code_decoder.apply_attributes` (раздел 145);
            # полное обозначение вместо модификации разбирает уборка (`naming.merge`).
            if (design is not None and not has_codebook and current.id not in raw_ids
                    and _known(design.value) and _known(current.design) and design.value != current.design):
                target = design_sibling(db, current, design.value, reason=(
                    f"{design.reason}; у «{current.name}» — {_design_label(current.design)}"
                ))
                if target.id not in current_mods:
                    modifications.append(target)
                    current_mods[target.id] = target
                if target.id != current.id:
                    remember_why(db, "variant", meter_type.id, variant.norm_key, design.reason, "high", by="script")
                    variant.modification_id = target.id
                    variant.mapped_by = MappedBy.AUTO.value
                    changed += 1
            if (proposal := attributes.get("interface")) and variant.interface_source not in ("manual", "import"):
                variant.interface = proposal.value
                variant.interface_source = "rule"
                variant.interface_note = (proposal.reason if by_code is not None
                                          else f"По описанию типа: {proposal.reason}")[:1000]
                variant.interface_review = None
                variant.interface_suggested = None
            if (proposal := attributes.get("smart_890")) and variant.smart_890_source != "manual":
                variant.smart_890 = proposal.value
                variant.smart_890_source = "rule"
                variant.smart_890_note = proposal.reason[:1000]
                variant.smart_890_at = datetime.now(timezone.utc)
    db.flush()
    return changed
