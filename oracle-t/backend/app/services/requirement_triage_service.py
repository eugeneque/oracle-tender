"""Очередь нераспознанных требований и решения по ним (17.12.2026, раздел 228).

Что такое «нераспознанное» — решает карточка по матрице: требование к товару, у которого все
производители «нет данных» (не определено), или которое ни к одному параметру «Параметров для
ПУ» не отнесено (не распознано). Здесь — что делает решение специалиста и как оно доходит до
похожих требований других закупок.

* Отнести к параметру — `Requirement.parameter_no`: запрос к модели получает подсказку
  параметра и его поля карточки (`compliance_service._requirement_line`), правила кода по
  параметру (реле, ПП 719, Astra) начинают работать. Ответ модели меняется при пересчёте матрицы;
  память ответов (раздел 225) спросит заново только это требование — у него другой вход.
* «Соответствуют все» — исправление каждой ячейки на «соответствует» с причиной «неверно понято
  требование» (`compliance_review_service.create`): сразу меняет процент, переживает пересчёт и
  уходит прецедентом всем производителям в похожих закупках.
* «Не о приборе» — вид требования (работы, участник, поставка): из матрицы уходит, проценты
  производителей пересчитываются без него.

Требование с решением помечается `verified_by_user` — повторный анализ той же закупки его не
пересоздаёт. В других закупках решения «параметр» и «не о приборе» применяются при извлечении к
почти той же формулировке (`Learned`, сходство основ слов ≥ 0,8): прецедент в запросе здесь не
нужен — это решение кодом, а не подсказка модели.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.analysis import ComplianceMatrixEntry, ComplianceStatus, Requirement, RequirementKind
from app.models.compliance_review import ReviewKind, ReviewReason
from app.models.log import LogLevel
from app.models.manufacturer import Manufacturer
from app.models.requirement_triage import RequirementTriage, TriageDecision
from app.models.tender import Tender
from app.models.user import User
from app.seed.meter_parameters import PARAMETERS_BY_NO
from app.services import compliance_review_service, compliance_service
from app.services.audit import log_action

MIN_COMMENT_LENGTH = compliance_review_service.MIN_COMMENT_LENGTH
NOT_PRODUCT_KINDS = {
    RequirementKind.SERVICE.value: "работы и услуги",
    RequirementKind.PARTICIPANT.value: "к участнику",
    RequirementKind.SUPPLY.value: "к поставке",
}
# Решение кодом без модели — только для почти той же формулировки: 0,8 по основам слов
# отличает «Наличие оптического порта» от «Наличие оптического порта и RS-485».
LEARNED_MIN_SIMILARITY = 0.8
LEARNED_MIN_STEMS = 2
LEARNED_POOL = 2000


class TriageError(ValueError):
    """Решение не принято — текст показывается пользователю как есть."""


def decide(
    db: Session,
    tender: Tender,
    requirement_id: uuid.UUID,
    *,
    decision: str,
    parameter_no: int | None,
    kind: str | None,
    comment: str | None,
    actor: User,
) -> RequirementTriage:
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.tender_id != tender.id:
        raise TriageError("Требование не найдено в этой закупке — обновите карточку")
    if requirement.kind != RequirementKind.PRODUCT.value:
        raise TriageError("Требование уже не к прибору — его нет в матрице")
    cleaned = (comment or "").strip()
    if len(cleaned) > compliance_review_service.MAX_COMMENT_LENGTH:
        raise TriageError("Комментарий слишком длинный — сократите его")

    if decision == TriageDecision.PARAMETER.value:
        if parameter_no not in PARAMETERS_BY_NO:
            raise TriageError("Выберите параметр из «Параметров для ПУ»")
        requirement.parameter_no = parameter_no
        kind = None
        summary = f"параметр {parameter_no} «{PARAMETERS_BY_NO[parameter_no].name}»"
    elif decision == TriageDecision.MEETS_ALL.value:
        if len(cleaned) < MIN_COMMENT_LENGTH:
            raise TriageError("Напишите, почему отвечает любой прибор, — этот текст увидит модель в похожих закупках")
        parameter_no = kind = None
        summary = "соответствуют все"
    elif decision == TriageDecision.NOT_PRODUCT.value:
        if kind not in NOT_PRODUCT_KINDS:
            raise TriageError("Выберите, к чему требование: работы, участник или поставка")
        parameter_no = None
        summary = f"не о приборе — {NOT_PRODUCT_KINDS[kind]}"
    else:
        raise TriageError("Неизвестное решение")

    for previous in db.scalars(
        select(RequirementTriage).where(
            RequirementTriage.requirement_id == requirement.id, RequirementTriage.is_current.is_(True)
        )
    ):
        previous.is_current = False
    triage = RequirementTriage(
        tender_id=tender.id,
        requirement_id=requirement.id,
        user_id=actor.id,
        decision=decision,
        parameter_no=parameter_no,
        kind=kind,
        comment=cleaned or None,
        requirement_text=requirement.text or "",
        requirement_key=compliance_review_service.requirement_key(requirement),
        is_current=True,
    )
    db.add(triage)
    requirement.verified_by_user = True
    db.flush()

    entries = list(
        db.scalars(select(ComplianceMatrixEntry).where(ComplianceMatrixEntry.requirement_id == requirement.id))
    )
    if decision == TriageDecision.NOT_PRODUCT.value:
        requirement.kind = kind
        requirement.parameter_no = None
        requirement.category = None
        db.flush()
        reference = compliance_service.tender_reference(db, tender) if entries else None
        for manufacturer_id in {entry.manufacturer_id for entry in entries}:
            manufacturer = db.get(Manufacturer, manufacturer_id)
            if manufacturer is not None:
                compliance_service.recalculate_manufacturer(db, tender, manufacturer, reference=reference)

    log_action(
        db,
        component="requirement_triage",
        action=f"{decision}:{tender.external_id}",
        result="success",
        level=LogLevel.INFO,
        details=f"«{(requirement.text or '')[:200]}» — {summary}" + (f": {cleaned[:300]}" if cleaned else ""),
        user_id=actor.id,
    )
    db.commit()

    if decision == TriageDecision.MEETS_ALL.value:
        # Исправления ячеек пакетом: каждое — своя запись и прецедент, а процент каждого
        # производителя пересчитывается один раз с общим эталоном ТЗ (по одному на ячейку —
        # 16 производителей × поиск эталона ≈ 20 с). Ячейки «соответствует» не трогаются.
        changed: list[uuid.UUID] = []
        for entry in entries:
            if entry.status == ComplianceStatus.MEETS.value:
                continue
            compliance_review_service.create(
                db,
                tender,
                requirement_id=requirement.id,
                manufacturer_id=entry.manufacturer_id,
                kind=ReviewKind.DISAGREE.value,
                corrected_status=ComplianceStatus.MEETS.value,
                reason=ReviewReason.REQUIREMENT.value,
                comment=cleaned,
                actor=actor,
                recalculate=False,
            )
            changed.append(entry.manufacturer_id)
        if changed:
            reference = compliance_service.tender_reference(db, tender)
            for manufacturer_id in changed:
                manufacturer = db.get(Manufacturer, manufacturer_id)
                if manufacturer is not None:
                    compliance_service.recalculate_manufacturer(db, tender, manufacturer, reference=reference)
        db.commit()
    db.refresh(triage)
    return triage


def unresolved_count(db: Session, tender_id: uuid.UUID) -> int:
    """Сколько требований в очереди вкладки «Требования» — то же правило, что у карточки
    (`unresolved.ts`): к прибору, без решения, и либо у всех производителей «нет данных», либо
    параметр не определён и «нет данных» у большинства. Без параметра, но с ответами — не в
    очереди: на копии боевой базы таких половина требований, модель с ними справилась. Один
    запрос — для счётчика на вкладке без загрузки матрицы."""

    from sqlalchemy import and_, exists, func, or_

    decided = exists().where(
        RequirementTriage.requirement_id == Requirement.id, RequirementTriage.is_current.is_(True)
    )
    cells = (
        select(func.count())
        .where(ComplianceMatrixEntry.requirement_id == Requirement.id)
        .correlate(Requirement)
        .scalar_subquery()
    )
    no_data = (
        select(func.count())
        .where(
            ComplianceMatrixEntry.requirement_id == Requirement.id,
            ComplianceMatrixEntry.status == ComplianceStatus.NO_DATA.value,
        )
        .correlate(Requirement)
        .scalar_subquery()
    )
    return db.scalar(
        select(func.count())
        .select_from(Requirement)
        .where(
            Requirement.tender_id == tender_id,
            Requirement.kind == RequirementKind.PRODUCT.value,
            ~decided,
            cells > 0,
            or_(no_data == cells, and_(Requirement.parameter_no.is_(None), no_data * 2 > cells)),
        )
    ) or 0


def current_for_tender(db: Session, tender_id: uuid.UUID) -> dict[uuid.UUID, RequirementTriage]:
    return {
        item.requirement_id: item
        for item in db.scalars(
            select(RequirementTriage)
            .where(RequirementTriage.tender_id == tender_id, RequirementTriage.is_current.is_(True))
            .order_by(RequirementTriage.created_at)
        )
        if item.requirement_id is not None
    }


def _similarity(first: frozenset[str], second: frozenset[str]) -> float:
    if not first or not second:
        return 0.0
    return len(first & second) / math.sqrt(len(first) * len(second))


@dataclass
class LearnedDecision:
    decision: str
    parameter_no: int | None
    kind: str | None
    similarity: float


class Learned:
    """Решения специалистов для извлечения требований: грузятся один раз на разбор закупки."""

    def __init__(self, db: Session):
        self._pool: list[tuple[frozenset[str], RequirementTriage]] = []
        for item in db.scalars(
            select(RequirementTriage)
            .where(
                RequirementTriage.is_current.is_(True),
                RequirementTriage.decision.in_(
                    [TriageDecision.PARAMETER.value, TriageDecision.NOT_PRODUCT.value]
                ),
            )
            .order_by(RequirementTriage.created_at.desc())
            .limit(LEARNED_POOL)
        ):
            stems = compliance_service._stems(item.requirement_text)
            if len(stems) >= LEARNED_MIN_STEMS:
                self._pool.append((stems, item))

    def match(self, text: str) -> LearnedDecision | None:
        if not self._pool:
            return None
        stems = compliance_service._stems(text or "")
        if len(stems) < LEARNED_MIN_STEMS:
            return None
        best: tuple[float, RequirementTriage] | None = None
        for pool_stems, item in self._pool:
            score = _similarity(stems, pool_stems)
            # Пул — от новых к старым: при равном сходстве остаётся более новое решение.
            if score >= LEARNED_MIN_SIMILARITY and (best is None or score > best[0]):
                best = (score, item)
        if best is None:
            return None
        return LearnedDecision(best[1].decision, best[1].parameter_no, best[1].kind, best[0])
