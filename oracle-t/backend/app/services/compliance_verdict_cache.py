"""Память ответов модели матрицы соответствия (17.12.2026, раздел 225 ARCHITECTURE.md).

Зачем. Матрица — около половины расхода на ИИ. Закупку разбирают заново целиком: по кнопке,
после каждого разъяснения у отслеживаемой закупки (`tender_monitor_service._schedule_reanalysis`),
при пересчёте после правки каталога. На боевом 821/2026 (158 требований × 16 производителей)
прошла три полных разбора за сутки — по ~150 запросов к модели, и почти все они повторяли
вопросы прошлого прохода. Требования к тому же производителю повторяются и между закупками
(«Класс точности 1», «Интерфейс RS-485»): 17 % ячеек матрицы за всё время.

Почему это безопасно. Ответ запоминается по отпечатку всего, что видит модель о требовании:
системный промпт, провайдер и модель, полная карточка производителя (и выдержки руководства),
формулировка требования с подсказкой параметра, позиция спецификации и действующие
исправления специалистов (прецеденты). Каталог, описание типа, реестр, правило кода,
промпт или прецеденты изменились — отпечаток другой, и модель спрашивается заново. Выборка
карточки под пачку (`focus_context`) зависит от соседей по пачке и в отпечаток не входит:
нужные требованию строки попадают в выборку при любых соседях (отбор по кругу). Ответ на тот
же вход и без памяти почти не меняется: за всё время одно требование к одному производителю
получило разные статусы в 11 случаях из 4238.

Память живёт `TTL` — потом ответ спрашивается снова, а ночная уборка удаляет старые строки.
Пишется отдельной сессией: поток производителя в матрице (`_evaluate_in_parallel`) свою сессию
не фиксирует.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from loguru import logger
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.compliance_review import ComplianceVerdictReview, ReviewKind
from app.models.compliance_verdict_cache import ComplianceVerdictCache

if TYPE_CHECKING:
    from app.models.manufacturer import Manufacturer
    from app.services.compliance_service import RequirementVerdict

# Сколько живёт ответ. Месяц: каталог и прецеденты входят в отпечаток, так что срок —
# только страховка от тихих перемен (обновили модель под тем же именем у провайдера).
TTL = timedelta(days=30)
# Меняется при правке того, как вопрос задаётся модели, но не попадающей в промпт или
# формулировку (порядок частей запроса, формат строки требования).
VERSION = "1"


def _digest(*parts: str) -> str:
    hasher = hashlib.sha256()
    for part in parts:
        hasher.update(part.encode("utf-8"))
        hasher.update(b"\x00")
    return hasher.hexdigest()


def reviews_fingerprint(db: Session) -> str:
    """Отпечаток действующих исправлений специалистов: любое новое или снятое исправление
    может стать прецедентом для запроса и поменять ответ — тогда память не используется.
    Исправлений немного (единицы в месяц), поэтому отпечаток общий, а не по требованию."""

    count, newest = db.execute(
        select(func.count(ComplianceVerdictReview.id), func.max(ComplianceVerdictReview.created_at)).where(
            ComplianceVerdictReview.kind == ReviewKind.DISAGREE.value,
            ComplianceVerdictReview.is_current.is_(True),
        )
    ).one()
    return f"{count}:{newest.isoformat() if newest else '-'}"


def model_fingerprint(db: Session) -> str:
    """Какая модель ответит на запрос матрицы — так же, как выбирает `_ask_model`."""

    from app.services import matrix_model_service
    from app.services.ai_context import forced_provider
    from app.services.ai_provider_service import get_active_provider, model_identity

    provider = matrix_model_service.get(db) or forced_provider() or get_active_provider(db)
    return model_identity(db, provider)


def cache_key(
    *,
    system_prompt: str,
    model: str,
    reviews: str,
    manufacturer: Manufacturer,
    context: str,
    manual_context: str,
    position: str | None,
    requirement_line: str,
) -> str:
    return _digest(
        VERSION,
        _digest(system_prompt),
        model,
        reviews,
        str(manufacturer.id),
        _digest(context),
        _digest(manual_context),
        position or "",
        requirement_line,
    )


def _outside(db: Session) -> Session:
    """Отдельная сессия на ту же базу (как учёт расхода в `ai_usage_service`)."""

    return Session(bind=db.info.get("outside_bind") or db.get_bind(), join_transaction_mode="create_savepoint")


def lookup(db: Session, keys: list[str]) -> dict[str, dict]:
    """Запомненные ответы по ключам — только моложе `TTL`."""

    if not keys:
        return {}
    since = datetime.now(timezone.utc) - TTL
    rows = db.execute(
        select(ComplianceVerdictCache.key, ComplianceVerdictCache.verdict).where(
            ComplianceVerdictCache.key.in_(set(keys)), ComplianceVerdictCache.created_at >= since
        )
    ).all()
    found = {row.key: row.verdict for row in rows}
    if found:
        try:
            with _outside(db) as session:
                session.execute(
                    update(ComplianceVerdictCache)
                    .where(ComplianceVerdictCache.key.in_(list(found)))
                    .values(hits=ComplianceVerdictCache.hits + 1, used_at=func.now())
                )
                session.commit()
        except Exception as exc:  # noqa: BLE001 - счётчик вторичен
            logger.warning(f"Память матрицы: счётчик не обновлён — {exc}")
    return found


def store(db: Session, manufacturer_id: uuid.UUID, answers: dict[str, RequirementVerdict]) -> None:
    """Запоминает ответы модели. Сбой записи расчёт не останавливает."""

    if not answers:
        return
    rows = [
        {
            "key": key,
            "manufacturer_id": manufacturer_id,
            "verdict": verdict.model_dump(exclude={"number"}),
        }
        for key, verdict in answers.items()
    ]
    try:
        with _outside(db) as session:
            statement = insert(ComplianceVerdictCache).values(rows)
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=[ComplianceVerdictCache.key],
                    set_={"verdict": statement.excluded.verdict, "created_at": func.now(), "hits": 0},
                )
            )
            session.commit()
    except Exception as exc:  # noqa: BLE001 - память вторична, ответы уже получены
        logger.warning(f"Память матрицы: ответы не записаны — {exc}")


def purge(db: Session) -> int:
    """Ночная уборка: строки старше `TTL` больше не читаются."""

    cutoff = datetime.now(timezone.utc) - TTL
    return db.execute(delete(ComplianceVerdictCache).where(ComplianceVerdictCache.created_at < cutoff)).rowcount or 0
