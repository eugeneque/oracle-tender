"""Чтение результатов анализа: требования, матрица соответствия, проценты победителя
(разделы 5.5, 5.6 ТЗ — Этапы 5-6).

Отдельно от `tender_analysis` и `compliance_service`: те считают и пишут, этот — читает и
собирает в форму, удобную интерфейсу. Разделение нужно, чтобы карточка тендера открывалась
без побочных эффектов: просмотр не должен запускать обращения к модели.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.ai_profile import AiProfileScore
from app.models.analysis import (
    ComplianceMatrixEntry,
    Criticality,
    Requirement,
    RequirementKind,
    WinPercentage,
)
from app.models.manufacturer import Manufacturer
from app.models.tender import Tender
from app.models.user import User
from app.schemas.tender import (
    ComplianceEntryOut,
    ComplianceGroupOut,
    ComplianceGroupResultOut,
    ComplianceMatrixOut,
    RequirementOut,
    RequirementTriageOut,
    WinPercentageOut,
)
from app.services import compliance_review_service


def list_requirements(db: Session, tender_id: uuid.UUID) -> list[Requirement]:
    return list(
        db.scalars(
            select(Requirement)
            .where(Requirement.tender_id == tender_id)
            # Критичные — первыми: в карточке тендера важен не хронологический порядок
            # извлечения, а то, что решает исход заявки.
            .order_by(_criticality_rank(), Requirement.created_at)
        )
    )


def _criticality_rank():
    """Порядок сортировки по критичности: critical → important → minor.

    Хранится строкой (значения enum), поэтому по алфавиту порядок был бы неверным
    (critical, important, minor — случайно совпадает, но minor < important в алфавите нет),
    и сортировка задаётся явным CASE."""

    return case(
        {
            Criticality.CRITICAL.value: 0,
            Criticality.IMPORTANT.value: 1,
            Criticality.MINOR.value: 2,
        },
        value=Requirement.criticality,
        else_=3,
    )


def get_compliance_matrix(db: Session, tender: Tender) -> ComplianceMatrixOut:
    """Матрица в том виде, в каком её рисует карточка тендера (раздел 5.6 ТЗ)."""

    # В матрице — только требования к товару: только по ним есть ячейки (см.
    # `compliance_service.evaluate_tender`). Полный список — на вкладке «Требования».
    requirements = [
        item
        for item in list_requirements(db, tender.id)
        if item.kind == RequirementKind.PRODUCT.value
    ]

    manufacturer_names = {
        manufacturer.id: manufacturer.brand_name or manufacturer.legal_name
        for manufacturer in db.scalars(select(Manufacturer))
    }
    mirtek_ids = {
        manufacturer.id
        for manufacturer in db.scalars(select(Manufacturer).where(Manufacturer.is_mirtek.is_(True)))
    }

    reviews = compliance_review_service.current_for_tender(db, tender.id)
    entries = [
        ComplianceEntryOut(
            id=entry.id,
            requirement_id=entry.requirement_id,
            manufacturer_id=entry.manufacturer_id,
            manufacturer_name=manufacturer_names.get(entry.manufacturer_id, "—"),
            status=entry.status,
            explanation=entry.explanation,
            source=entry.source,
            confidence=entry.confidence,
            needs_human_review=entry.needs_human_review,
            reviews=reviews.get((entry.requirement_id, entry.manufacturer_id), []),
        )
        for entry in db.scalars(
            select(ComplianceMatrixEntry).where(ComplianceMatrixEntry.tender_id == tender.id)
        )
    ]

    percentages = [
        WinPercentageOut(
            manufacturer_id=record.manufacturer_id,
            manufacturer_name=manufacturer_names.get(record.manufacturer_id, "—"),
            is_mirtek=record.manufacturer_id in mirtek_ids,
            percentage=record.percentage,
            reason_summary=record.reason_summary,
            requirements_total=record.requirements_total,
            requirements_scored=record.requirements_scored,
            verdict=record.verdict,
            tz_reference=record.tz_reference,
            calculated_at=record.calculated_at,
        )
        for record in db.scalars(
            select(WinPercentage).where(
                WinPercentage.tender_id == tender.id, WinPercentage.is_current.is_(True)
            )
        )
    ]
    # МИРТЕК первым, дальше конкуренты по убыванию процента — так таблицу и читают.
    percentages.sort(key=lambda item: (not item.is_mirtek, -float(item.percentage)))

    return ComplianceMatrixOut(
        requirements=[RequirementOut.model_validate(requirement) for requirement in requirements],
        entries=entries,
        win_percentages=percentages,
        groups=_position_groups(db, tender, requirements, entries),
        triage=_triage(db, tender),
    )


def _triage(db: Session, tender: Tender) -> list[RequirementTriageOut]:
    """Решения специалистов по требованиям этой закупки (раздел 228) — с именем автора."""

    from app.models.user import User
    from app.services import requirement_triage_service

    decisions = requirement_triage_service.current_for_tender(db, tender.id)
    users = {
        user.id: user.full_name or user.username
        for user in db.scalars(select(User).where(User.id.in_({d.user_id for d in decisions.values() if d.user_id})))
    } if decisions else {}
    return [
        RequirementTriageOut.model_validate(item).model_copy(update={"user_name": users.get(item.user_id)})
        for item in decisions.values()
    ]


def _position_groups(
    db: Session,
    tender: Tender,
    requirements: list[Requirement],
    entries: list[ComplianceEntryOut],
) -> list[ComplianceGroupOut]:
    """Матрица по позициям закупки (17.11.2026).

    Требование относится к строке спецификации по подписи `Requirement.position`
    (`tender_positions.match_position`); не сведённая подпись — своя группа по ключу
    `position_key`; без подписи — «Общие требования». Итог производителя по группе — той же
    формулой, что и по всему лоту (`calculate_percentage`, `decide_verdict`), но только по
    требованиям группы: «проходит позицию 3» и «не проходит позицию 5» — разные ответы.
    Групп меньше двух — разбивать нечего, возвращаем пусто."""

    from app.services.compliance_service import (
        RequirementVerdict,
        calculate_percentage,
        decide_verdict,
    )
    from app.services.lot_position import position_key
    from app.services.tender_positions import list_positions, match_position

    positions = list_positions(db, tender)
    buckets: dict[str, list[Requirement]] = {}
    labels: dict[str, tuple[str, str | None, str | None, str | None]] = {}
    order: list[str] = []
    for requirement in requirements:
        matched = match_position(requirement.position, positions) if positions else None
        if matched is not None:
            key = f"pos:{matched.id}"
            labels.setdefault(key, (matched.name, matched.position_no, matched.quantity_text or (
                f"{matched.quantity:f}".rstrip("0").rstrip(".") if matched.quantity is not None else None
            ), matched.unit))
        elif position_key(requirement.position):
            key = f"label:{position_key(requirement.position)}"
            labels.setdefault(key, (" ".join((requirement.position or "").split()), None, None, None))
        else:
            key = "general"
        buckets.setdefault(key, []).append(requirement)
    specific = [key for key in buckets if key != "general"]
    if len(specific) < 2:
        return []

    spec_order = {f"pos:{item.id}": index for index, item in enumerate(positions)}
    specific.sort(key=lambda key: (spec_order.get(key, len(spec_order)), key))
    order = (["general"] if "general" in buckets else []) + specific

    by_cell = {(entry.requirement_id, entry.manufacturer_id): entry for entry in entries}
    manufacturer_ids = sorted({entry.manufacturer_id for entry in entries}, key=str)

    groups: list[ComplianceGroupOut] = []
    for key in order:
        items = buckets[key]
        results: list[ComplianceGroupResultOut] = []
        for manufacturer_id in manufacturer_ids:
            verdicts = {}
            for index, requirement in enumerate(items, start=1):
                entry = by_cell.get((requirement.id, manufacturer_id))
                if entry is None:
                    continue
                verdicts[index] = RequirementVerdict(
                    number=index,
                    status=entry.status,
                    source=entry.source or "",
                    explanation="",
                    confidence=float(entry.confidence or 0),
                )
            percentage, scored = calculate_percentage(items, verdicts)
            verdict, _reason = decide_verdict(items, verdicts)
            results.append(
                ComplianceGroupResultOut(
                    manufacturer_id=manufacturer_id,
                    percentage=percentage,
                    verdict=verdict,
                    requirements_total=len(items),
                    requirements_scored=scored,
                )
            )
        label, number, quantity, unit = labels.get(key, ("Общие требования ко всем позициям", None, None, None))
        groups.append(
            ComplianceGroupOut(
                key=key,
                label=label,
                position_no=number,
                quantity_text=quantity,
                unit=unit,
                requirement_ids=[item.id for item in items],
                results=results,
            )
        )
    return groups


def attach_analysis_fields(
    db: Session, tenders: list[Tender], *, user_id: uuid.UUID | None = None
) -> list[dict]:
    """Дополняет тендеры полями, которых нет в самой таблице: AI-оценка по профилю, процент
    победителя МИРТЕК, число извлечённых требований и имя ответственного. По одному запросу
    на каждое поле для всей выдачи, а не по тендеру.

    AI-оценка (раздел 5.5.1 ТЗ) добавлена сюда, а не считается на лету в списке: с
    03.09.2026 её показывает каждая карточка списка цветным бейджем, и отдельный запрос на
    тендер дал бы N+1 на каждой странице."""

    if not tenders:
        return []

    ids = [tender.id for tender in tenders]

    # Аватары участников в строке списка (раздел 197): кто работал с закупкой.
    from app.services.tender_info_service import participants_for_list

    participants = participants_for_list(db, tenders)

    # Избранное — личное, поэтому нужен пользователь; без него поле честно `False`.
    bookmarked: set[uuid.UUID] = set()
    if user_id is not None:
        from app.models.tender_bookmark import TenderBookmark

        bookmarked = set(
            db.scalars(
                select(TenderBookmark.tender_id).where(
                    TenderBookmark.user_id == user_id, TenderBookmark.tender_id.in_(ids)
                )
            )
        )

    # Теги — общие, поэтому пользователь не нужен; по одному запросу на всю выдачу.
    from app.models.tender_tag import TenderTag, TenderTagLink

    tags_by_tender: dict[uuid.UUID, list[TenderTag]] = defaultdict(list)
    for tender_id, tag in db.execute(
        select(TenderTagLink.tender_id, TenderTag)
        .join(TenderTag, TenderTag.id == TenderTagLink.tag_id)
        .where(TenderTagLink.tender_id.in_(ids))
        .order_by(func.lower(TenderTag.name))
    ).all():
        tags_by_tender[tender_id].append(tag)

    # Разбор закупки — один на все её записи (ЕИС, площадка, Госплан; 29.09.2026): оценка,
    # процент и число требований берутся у записи, где он хранится.
    from app.services.tender_twins import subject_ids

    subject_of = subject_ids(db, ids)
    ids = list({*ids, *subject_of.values()})

    percentages: dict[uuid.UUID, Decimal] = dict(
        db.execute(
            select(WinPercentage.tender_id, WinPercentage.percentage)
            .join(Manufacturer, Manufacturer.id == WinPercentage.manufacturer_id)
            .where(
                WinPercentage.tender_id.in_(ids),
                Manufacturer.is_mirtek.is_(True),
                WinPercentage.is_current.is_(True),
            )
        ).all()
    )
    counts: dict[uuid.UUID, int] = dict(
        db.execute(
            select(Requirement.tender_id, func.count(Requirement.id))
            .where(Requirement.tender_id.in_(ids))
            .group_by(Requirement.tender_id)
        ).all()
    )
    scores: dict[uuid.UUID, tuple[Decimal | None, str | None, bool | None]] = {
        tender_id: (overall, verdict, decision)
        for tender_id, overall, verdict, decision in db.execute(
            select(
                AiProfileScore.tender_id,
                AiProfileScore.overall_score,
                AiProfileScore.verdict,
                AiProfileScore.decision,
            ).where(
                AiProfileScore.tender_id.in_(ids), AiProfileScore.is_current.is_(True)
            )
        ).all()
    }
    assignee_ids = [tender.assignee_id for tender in tenders if tender.assignee_id] + [
        tender.relevance_marked_by_id for tender in tenders if tender.relevance_marked_by_id
    ]
    assignees: dict[uuid.UUID, str] = (
        dict(
            db.execute(
                select(User.id, User.full_name).where(User.id.in_(assignee_ids))
            ).all()
        )
        if assignee_ids
        else {}
    )

    # Победитель завершённой закупки (раздел 148) — у основной записи группы, как и разбор.
    from app.services.tender_winner_service import winners_by_subject

    winners = winners_by_subject(db, ids)

    enriched = []
    for tender in tenders:
        data = {
            column.name: getattr(tender, column.name) for column in tender.__table__.columns
        }
        data["source"] = tender.source
        # Алиас поверх `stage`: колонки в БД нет, а внешний контракт поле по-прежнему
        # отдаёт (раздел 7 ТЗ), и `__table__.columns` его уже не даст.
        data["relevance_status"] = tender.relevance_status
        # Статус на сегодня (раздел 223) — его читает `TenderOut.status`.
        data["shown_status"] = tender.shown_status
        analysed_id = subject_of.get(tender.id, tender.id)
        data["win_percentage"] = percentages.get(analysed_id)
        overall, verdict, decision = scores.get(analysed_id, (None, None, None))
        data["ai_score"] = overall
        data["ai_verdict"] = verdict
        data["ai_decision"] = decision
        data["requirements_count"] = counts.get(analysed_id, 0)
        data["assignee_name"] = assignees.get(tender.assignee_id) if tender.assignee_id else None
        data["relevance_marked_by_name"] = (
            assignees.get(tender.relevance_marked_by_id) if tender.relevance_marked_by_id else None
        )
        data["is_bookmarked"] = tender.id in bookmarked
        data["tags"] = tags_by_tender.get(tender.id, [])
        data["winner"] = winners.get(analysed_id)
        data.update(participants.get(tender.id, {}))
        enriched.append(data)
    return enriched
