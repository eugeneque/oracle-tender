"""Обработчики фоновых задач: что именно выполняется для каждого вида задачи из
`app/core/jobs.py`. Вынесено из модуля очереди, чтобы очередь не зависела от прикладных
сервисов (иначе `jobs` → `tender_analysis` → `jobs` замкнулись бы в цикл импортов).

Импортируется один раз при старте приложения (`app/main.py`).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.jobs import (
    current_job_created_at,
    enqueue,
    raise_if_cancelled,
    register_handler,
    register_job_handler,
    report_progress,
)
from app.models.analysis import Requirement, RequirementKind, WinPercentage
from app.models.ai_profile import AiProfileScore
from app.models.job import BackgroundJob, JobKind, JobStatus
from app.models.manufacturer import Manufacturer
from app.models.tender import Tender
from app.models.user import User
from app.services import (
    ai_feedback_service,
    notification_service,
    tender_card_service,
    tender_insights,
    tender_positions,
    contract_conditions_service,
    delivery_terms_service,
    document_facts_service,
    price_vat_service,
    protocol_results_service,
    tender_twins,
)
from app.services.ai_profile_service import compute_profile_score
from app.services.ai_provider_service import PROVIDER_LABELS, get_active_provider
from app.services.compliance_service import evaluate_tender
from app.services.document_service import (
    refresh_tender_documents,
    sync_tender_documents_with_status,
    wait_for_downloads,
)
from app.services.similarity_service import refresh_similar
from app.services.tender_analysis import analyze_tender, kinds_summary
from app.services.tender_service import (
    POLL_EXCLUDED_SOURCE_TYPES,
    check_pending_ai_relevance,
    get_source_by_key,
    poll_source,
)


def _run_analysis(db: Session, tender: Tender, actor: User | None) -> str:
    # Документы должны быть скачаны и распознаны — иначе анализировать нечего, кроме
    # наименования (раздел 5.2 ТЗ). Раньше это делал HTTP-эндпоинт до вызова анализа.
    # `wait`: файлы, которые сейчас качает открытая карточка, дожидаемся (раздел 198).
    documents, documents_error = sync_tender_documents_with_status(db, tender, wait=True)
    # Комплект уже был — сверяем с площадкой (раздел 194): недокачанные в прошлый раз файлы и
    # новые документы заказчика должны попасть в этот разбор, а не в следующий.
    recheck_error = None
    if documents:
        try:
            recheck_error = refresh_tender_documents(db, tender)
        except Exception as exc:  # noqa: BLE001 - сверка не отменяет разбор сохранённого
            db.rollback()
            recheck_error = str(exc)
        # Новые файлы могла начать качать параллельная сверка (открытая карточка).
        wait_for_downloads(db, tender.id)
    outcome = analyze_tender(db, tender, actor=actor)

    parts = [f"требований сохранено: {outcome.requirements_saved}{kinds_summary(outcome)}"]
    # Несостоявшаяся загрузка документов называется первой и прямо: «требований сохранено: 0»
    # после сброшенного соединения с ЕИС — не итог анализа, а его отсутствие, и человек
    # должен понять, что нужно восстановить доступ к площадке и запустить анализ ещё раз, а
    # не искать в закупке ТЗ, которого система не видела.
    if documents_error:
        parts.append(
            f"документы с площадки не получены ({documents_error}) — анализ выполнен только "
            "по наименованию; восстановите доступ к площадке и запустите анализ ещё раз"
        )
    if recheck_error:
        parts.append(f"новые документы на площадке не проверены ({recheck_error}) — разбор по сохранённым")
    if outcome.duplicates_removed:
        parts.append(f"повторов убрано: {outcome.duplicates_removed}")
    if outcome.requirements_skipped:
        parts.append(f"пропущено: {outcome.requirements_skipped}")
    if outcome.chunks_failed:
        parts.append(f"неразобранных фрагментов: {outcome.chunks_failed}")
    if outcome.tender_type:
        parts.append(f"тип: {outcome.tender_type}")
    if outcome.okpd2_code:
        parts.append(f"ОКПД2: {outcome.okpd2_code}")
    parts.extend(outcome.messages)

    # НМЦК с НДС и без НДС — кодом по тексту документов, без модели (12.11.2026, раздел 106
    # ARCHITECTURE.md). Сбой не отменяет анализ: прежнее значение остаётся.
    try:
        vat = price_vat_service.refresh(db, tender)
        if vat:
            parts.append(price_vat_service.summary(vat))
    except Exception as exc:  # noqa: BLE001 - НДС не обязателен для анализа
        db.rollback()
        parts.append(f"НДС в цене не определён ({exc})")

    # Позиции, условия поставки и условия договора — одним запросом (12.11.2026, раздел 104
    # ARCHITECTURE.md, `document_facts_service`). Не подошёл (фрагменты не помещаются целиком,
    # ответ сорвался) — три отдельных запроса ниже, как раньше.
    combined = None
    try:
        report_progress("Позиции и условия поставки и договора…")
        combined = document_facts_service.extract_all(db, tender, actor=actor)
    except Exception as exc:  # noqa: BLE001 - не обязательны для анализа
        db.rollback()
        parts.append(f"позиции и условия не извлечены ({exc})")
        combined = {}
    if combined:
        parts.append(
            f"позиций закупки: {combined['positions']}; мест поставки: {combined['points']}, "
            f"этапов графика: {combined['stages']}; условий договора: {combined['conditions']}"
        )
    elif combined is None:
        _extract_separately(db, tender, actor, parts)

    # Итоги из протоколов (участники, цены, допуск, победитель, наш результат) — только если
    # протоколы уже есть (11.11.2026, раздел 96 ARCHITECTURE.md). Сбой не отменяет анализ.
    try:
        found = protocol_results_service.extract(db, tender, actor=actor)
        if found["protocols"]:
            parts.append(f"протоколов: {found['protocols']}, участников: {found['participants']}")
    except Exception as exc:  # noqa: BLE001 - итоги не обязательны для анализа
        db.rollback()
        parts.append(f"протоколы не разобраны ({exc})")

    # Вектор и список похожих обновляются здесь же: требования только что извлечены, а
    # именно они делают «похожесть» осмысленной (без них похожими оказываются все закупки
    # с похожими названиями). Сбой не отменяет анализ — вкладка «Похожие» просто останется
    # с прежним содержимым.
    similarity = refresh_similar(db, tender)
    if similarity.pairs_saved:
        parts.append(f"похожих тендеров: {similarity.pairs_saved}")
    parts.extend(similarity.messages)

    notification_service.notify_new_relevant_tender(db, tender)
    return "; ".join(parts)


def _extract_separately(db, tender, actor, parts: list[str]) -> None:
    """Прежние три запроса — когда общий не подошёл."""

    # Позиции закупки — отдельным запросом к модели по тем же документам (23.10.2026, раздел
    # 74 ARCHITECTURE.md). Сбой не отменяет анализ: требования уже сохранены, позиции
    # остаются прежними.
    try:
        report_progress("Позиции закупки: таблица спецификации…")
        parts.append(f"позиций закупки: {tender_positions.extract_positions(db, tender, actor=actor)}")
    except Exception as exc:  # noqa: BLE001 - позиции не обязательны для анализа
        db.rollback()
        parts.append(f"позиции закупки не извлечены ({exc})")

    # Условия поставки (модель поставки, места и грузополучатели, график, заявки) — ещё одним
    # запросом по тем же документам (05.11.2026, раздел 85 ARCHITECTURE.md). Сбой не отменяет
    # анализ: прежние условия остаются.
    try:
        report_progress("Условия поставки: места, график, заявки…")
        found = delivery_terms_service.extract(db, tender, actor=actor)
        parts.append(f"мест поставки: {found['points']}, этапов графика: {found['stages']}")
    except Exception as exc:  # noqa: BLE001 - условия поставки не обязательны для анализа
        db.rollback()
        parts.append(f"условия поставки не извлечены ({exc})")

    # Условия договора и обеспечения (оплата, аванс, санкции, гарантия, обеспечение, срок
    # подписания, комиссия) — ещё одним запросом (11.11.2026, раздел 95 ARCHITECTURE.md).
    # Сбой не отменяет анализ: прежние условия остаются.
    try:
        report_progress("Условия договора: оплата, санкции, обеспечение…")
        found = contract_conditions_service.extract(db, tender, actor=actor)
        parts.append(f"условий договора: {found['conditions']}")
    except Exception as exc:  # noqa: BLE001 - условия договора не обязательны для анализа
        db.rollback()
        parts.append(f"условия договора не извлечены ({exc})")



# «Достроить, а не пересчитать»: пропускаются производители, чей итог новее требований.
_GAP_ONLY = datetime.min.replace(tzinfo=timezone.utc)


def _run_evaluation(
    db: Session, tender: Tender, actor: User | None, *, since: datetime | None = None
) -> str:
    outcome = evaluate_tender(db, tender, actor=actor, skip_fresh_since=since)

    parts = [
        f"производителей обработано: {outcome.manufacturers_processed}",
        f"ячеек матрицы: {outcome.entries_saved}",
    ]
    # Неполная матрица — первым: итог разбора виден в карточке и центре уведомлений, и
    # «успешно» без этой оговорки скрывало бы, что процент посчитан не по всем требованиям.
    if outcome.unanswered_text():
        parts.insert(0, outcome.unanswered_text())
    if outcome.needs_review:
        parts.append(f"требуют проверки: {outcome.needs_review}")
    if outcome.manual_fallback_used:
        parts.append(f"через руководство пользователя: {outcome.manual_fallback_used}")
    if outcome.prejudged:
        parts.append(f"решено кодом без модели: {outcome.prejudged}")
    if outcome.from_memory:
        parts.append(f"ответы модели из памяти: {outcome.from_memory}")
    parts.extend(outcome.messages)

    return "; ".join(parts)



def matrix_gap(db: Session, tender: Tender) -> str | None:
    """Почему матрицу соответствия нужно (пере)строить — или `None`, если она актуальна.

    Бреши, которые закрывает (28.09.2026): матрицы нет вовсе, хотя требования к товару
    извлечены (полный разбор оборвался на втором шаге); в ней не все производители
    (справочник пополнился после расчёта); требования переизвлечены после расчёта — ячейки
    матрицы ссылаются на прежний список. Закупка без требований к товару матрицы не требует.
    """

    product = db.execute(
        select(func.count(), func.max(Requirement.created_at)).where(
            Requirement.tender_id == tender.id,
            Requirement.kind == RequirementKind.PRODUCT.value,
        )
    ).one()
    if not product[0]:
        return None
    wins = db.execute(
        select(func.count(), func.min(WinPercentage.calculated_at)).where(
            WinPercentage.tender_id == tender.id, WinPercentage.is_current.is_(True)
        )
    ).one()
    if not wins[0]:
        return "матрица соответствия не построена"
    manufacturers = db.scalar(select(func.count()).select_from(Manufacturer)) or 0
    if wins[0] < manufacturers:
        return f"в матрице {wins[0]} производителей из {manufacturers}"
    if product[1] is not None and wins[1] is not None and wins[1] < product[1]:
        return "требования обновлены после расчёта матрицы"
    return None


def prepare_tender(db: Session, tender: Tender, actor: User | None) -> list[str]:
    """Достраивает то, без чего заключение ИИ выходит с дырой: анализ документации (если
    требований нет ни одного) и матрицу соответствия (см. `matrix_gap`).

    Вызывается перед каждым пересчётом оценки — по кнопке, по замечанию специалиста и в
    полном разборе. Разбор от этого дольше, зато «Наши приборы» и «Кто проходит» не
    остаются «не проверен по ТЗ» только потому, что какой-то шаг когда-то не дошёл до
    конца. Сбой шага не отменяет оценку — он называется в итоге задачи."""

    messages: list[str] = []
    has_requirements = db.scalar(
        select(func.count()).select_from(Requirement).where(Requirement.tender_id == tender.id)
    )
    if not has_requirements:
        try:
            messages.append(f"анализ документов: {_run_analysis(db, tender, actor)}")
        except Exception as exc:  # noqa: BLE001 - оценка посчитается и без требований
            db.rollback()
            messages.append(f"анализ документов не выполнен ({exc})")

    reason = matrix_gap(db, tender)
    if reason:
        try:
            messages.append(
                f"матрица достроена ({reason}): "
                f"{_run_evaluation(db, tender, actor, since=_GAP_ONLY)}"
            )
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            messages.append(f"матрица не построена ({reason}): {exc}")
    return messages


def enqueue_gap_repairs(db: Session, *, limit: int = 30) -> int:
    """Ночной обход брешей: открытые закупки с заключением ИИ, у которых матрица не
    построена или устарела (`matrix_gap`), встают на пересчёт оценки — а он сначала
    достраивает матрицу (`prepare_tender`). Закупки, по которым идёт или стоит в очереди
    любая задача, не трогаются."""

    busy = select(BackgroundJob.tender_id).where(
        BackgroundJob.tender_id.is_not(None),
        BackgroundJob.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
    )
    tenders = db.scalars(
        select(Tender)
        .join(AiProfileScore, AiProfileScore.tender_id == Tender.id)
        .where(
            AiProfileScore.is_current.is_(True),
            (Tender.application_end.is_(None))
            | (Tender.application_end > datetime.now(timezone.utc)),
            Tender.id.not_in(busy),
        )
        .order_by(Tender.application_end.asc().nulls_last())
    )
    queued = 0
    for tender in tenders:
        if queued >= limit:
            break
        if matrix_gap(db, tender) is None:
            continue
        enqueue(db, kind=JobKind.AI_PROFILE_SCORE, tender=tender, actor=None)
        queued += 1
    return queued


def _run_analysis_job(db: Session, tender: Tender, actor: User | None) -> str:
    """Задача «Анализ документов»: после извлечения требований сразу строится матрица —
    иначе новые требования остаются непроверенными до отдельного расчёта."""

    message = _run_analysis(db, tender, actor)
    reason = matrix_gap(db, tender)
    if reason:
        try:
            message += f"; матрица: {_run_evaluation(db, tender, actor, since=_GAP_ONLY)}"
        except Exception as exc:  # noqa: BLE001 - требования уже сохранены
            db.rollback()
            message += f"; матрица не построена: {exc}"
    return message


def _run_profile_score(db: Session, tender: Tender, actor: User | None) -> str:
    """AI-оценка по профилю (раздел 5.5.1 ТЗ).

    Перед оценкой обновляются девять разделов «Дополнительно»: измерение Competencies
    считается именно по ним — обязательные допуски и требования к участнику в перечень
    технических требований почти никогда не попадают. Сбой разбора разделов не отменяет
    оценку: она посчитается по карточке и требованиям, просто менее точно.
    """

    # Имя модели — в сообщение задачи: провайдер переключается в настройках, и по журналу
    # задач иначе не понять, чьи это цифры, когда результаты до и после переключения различаются.
    messages: list[str] = [f"модель: {PROVIDER_LABELS[get_active_provider(db)]}"]
    messages.extend(prepare_tender(db, tender, actor))
    try:
        report_progress("Разделы «Дополнительно»: условия, сроки, требования к участнику…")
        card = tender_card_service.sync_card(db, tender, actor=actor)
        if not tender.customer_inn:
            # 44-ФЗ (в карточке ЕИС ИНН нет), площадки без карточки ЕИС и филиалы — ищем на
            # rusprofile, ИНН нужен выгрузке в Bitrix24 (разделы 143, 146). Сбой сайта разбор
            # не останавливает: функция его не пробрасывает.
            from app.services import customer_inn_lookup_service

            customer_inn_lookup_service.lookup_for_tender(db, tender)
            db.commit()
        sections = tender_insights.build_extra_sections(db, tender, card, actor=actor)
        if sections:
            tender_insights.store_extra_sections(db, tender, sections)
            messages.append(
                f"разделов «Дополнительно»: {sum(1 for value in sections.values() if value)}"
            )
    except Exception as exc:  # noqa: BLE001 - разделы не обязательны для самой оценки
        messages.append(f"разделы «Дополнительно» не обновлены ({exc})")

    outcome = compute_profile_score(db, tender, actor=actor)
    # Пересчёт учёл все замечания специалистов — висящие «на пересмотре» закрываются им же.
    ai_feedback_service.resolve_pending(db, tender)
    score = outcome.score
    if score is not None and score.overall_score is not None:
        messages.insert(0, f"итоговая оценка: {float(score.overall_score):.0f}%")
    else:
        messages.insert(0, "оценка не посчитана")
    messages.extend(outcome.messages)

    notification_service.notify_high_ai_score(db, tender)
    return "; ".join(messages)


def _run_feedback(db: Session, tender: Tender, actor: User | None) -> str:
    """Пересмотр заключения ИИ по замечаниям тендерного специалиста (28.09.2026).

    Разделы «Дополнительно» не перечитываются: специалист ждёт ответа на своё замечание, а
    документация с прошлого разбора не менялась."""

    prepared = prepare_tender(db, tender, actor)
    message = ai_feedback_service.process_pending(db, tender, actor)
    if prepared:
        message = "; ".join([message, *prepared])
    notification_service.notify_high_ai_score(db, tender)
    return message


def _progressed(job: BackgroundJob, results: dict[str, str]) -> dict:
    """`payload` после пройденного шага: итоги шагов, без счётчика перезапусков — задача
    продвинулась, значит, не она роняет сервер (см. `jobs.recover_interrupted_jobs`)."""

    payload = {**(job.payload or {}), **results}
    payload.pop("restarts", None)
    return payload


def _run_evaluation_job(db: Session, tender: Tender, actor: User | None) -> str:
    """Задача «Расчёт соответствия» — полный пересчёт. После перезапуска сервера
    производители, посчитанные этой же задачей до обрыва, не пересчитываются."""

    return _run_evaluation(db, tender, actor, since=current_job_created_at())


def _run_full_review(db: Session, job: BackgroundJob, actor: User | None) -> str:
    """Полный разбор закупки: анализ документов → матрица соответствия → AI-оценка.

    Обработчик уровня задачи, а не тендера: между шагами в `message` пишется, какой шаг
    идёт, — карточка показывает это вместо безымянного индикатора на минуту-две. Каждый шаг
    изолирован: без требований к товару матрица пропускается (закупка на услуги), сбой
    одного шага не отменяет остальных, и только когда не удались ни анализ, ни оценка,
    задача считается неудавшейся. Итог каждого шага — в `payload`: вкладка «Требования»
    объясняет пустоту итогом именно анализа, а не всей цепочки.
    """

    tender = db.get(Tender, job.tender_id) if job.tender_id else None
    if tender is None:
        raise RuntimeError("Тендер удалён")

    # Итоги шагов, пройденных до перезапуска сервера (см. `jobs.recover_interrupted_jobs`):
    # задача продолжает с оборванного шага, а не повторяет анализ документации заново.
    done = {
        key: value
        for key, value in (job.payload or {}).items()
        if key in {"analysis", "evaluation"} and isinstance(value, str)
    }
    results: dict[str, str] = dict(done)
    failures = 0

    def step(number: int, title: str) -> None:
        # Отменённый пользователем разбор следующий шаг не начинает.
        raise_if_cancelled()
        job.message = f"Шаг {number} из 3: {title}…"
        db.commit()

    if "analysis" not in done or done["analysis"].startswith("не выполнен"):
        step(1, "анализ документов")
        try:
            results["analysis"] = _run_analysis(db, tender, actor)
        except Exception as exc:  # noqa: BLE001 - шаг изолирован, цепочка идёт дальше
            db.rollback()
            logger.warning(f"Полный разбор {tender.external_id}: анализ не выполнен: {exc}")
            results["analysis"] = f"не выполнен: {exc}"
            failures += 1
        job.payload = _progressed(job, results)
        db.commit()

    # Матрица строится по `matrix_gap`, а не по «есть ли требования к товару»: после
    # перезапуска она могла успеть достроиться, а после переанализа — устареть.
    reason = matrix_gap(db, tender)
    if reason:
        step(2, "расчёт соответствия")
        # Две попытки: без матрицы заключение называет наши приборы «не проверен по ТЗ».
        for attempt in (1, 2):
            try:
                results["evaluation"] = _run_evaluation(db, tender, actor, since=_GAP_ONLY)
                break
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                logger.warning(
                    f"Полный разбор {tender.external_id}: матрица не построена "
                    f"(попытка {attempt}): {exc}"
                )
                results["evaluation"] = f"не выполнен: {exc}"
    elif "evaluation" not in results:
        product_requirements = db.scalar(
            select(func.count())
            .select_from(Requirement)
            .where(
                Requirement.tender_id == tender.id,
                Requirement.kind == RequirementKind.PRODUCT.value,
            )
        )
        results["evaluation"] = (
            "матрица актуальна"
            if product_requirements
            else "пропущен — требований к товару нет (закупка на услуги или работы)"
        )
    job.payload = _progressed(job, results)
    db.commit()

    step(3, "AI-оценка по профилю")
    try:
        results["score"] = _run_profile_score(db, tender, actor)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning(f"Полный разбор {tender.external_id}: оценка не посчитана: {exc}")
        results["score"] = f"не посчитана: {exc}"
        failures += 1
    job.payload = _progressed(job, results)
    db.commit()

    summary = (
        f"Анализ: {results['analysis']} | Матрица: {results['evaluation']} | "
        f"Оценка: {results['score']}"
    )
    if failures == 2:
        raise RuntimeError(summary)
    return summary


def _run_sources_poll(db: Session, job: BackgroundJob, actor: User | None) -> str:
    """Опрос площадок по кнопке «Синхронизировать» (баг 17.09.2026: «бесконечная
    синхронизация»). Площадки идут по очереди, и после каждой в `message` задачи пишется
    прогресс — интерфейс показывает его в оверлее, а не крутит безымянный индикатор двадцать
    минут. Итог по каждой площадке остаётся в `payload["results"]`."""

    keys: list[str] = list((job.payload or {}).get("source_keys") or [])
    sources = []
    for key in keys:
        source = get_source_by_key(db, key)
        if source is not None and source.type not in POLL_EXCLUDED_SOURCE_TYPES:
            sources.append(source)
    if not sources:
        return "Нет площадок для опроса"

    results: list[dict] = []
    for index, source in enumerate(sources, start=1):
        prefix = f"Опрос {index} из {len(sources)}: {source.name}"
        job.message = f"{prefix}…"
        db.commit()
        window_note = {"text": ""}

        # Ход в структурном виде (09.12.2026) — для виджета в центре уведомлений: площадка,
        # шаг истории и счётчики порций. Раньше были только строка `message` и доля «площадок
        # опрошено / всего», и при опросе одной площадки шкала полчаса стояла на нуле, а
        # сколько уже сохранено, было видно лишь в обрезанной строке.
        before = {
            "processed": sum(r["created"] + r["updated"] for r in results),
            "created": sum(r["created"] for r in results),
            "updated": sum(r["updated"] for r in results),
        }
        live = {
            "index": index,
            "total": len(sources),
            "source_name": source.name,
            "step": None,
            "processed": before["processed"],
            "created": before["created"],
            "updated": before["updated"],
        }
        job.payload = {**(job.payload or {}), "live": live}
        db.commit()

        def step(label: str, prefix: str = prefix, live: dict = live) -> None:
            # Первый опрос канала с историей идёт по ключам и наборам (раздел 171) — где он
            # сейчас, видно в полосе прогресса.
            window_note["text"] = f", история: {label}"
            job.message = f"{prefix}{window_note['text']}…"
            live["step"] = f"история: {label}"
            job.payload = {**(job.payload or {}), "live": dict(live)}
            db.commit()

        def report(
            processed: int, created: int, updated: int, prefix: str = prefix, live: dict = live, before: dict = before
        ) -> None:
            # После каждой порции: сколько уже сохранено — интерфейс показывает это в
            # центре уведомлений и тут же перечитывает список.
            job.message = (
                f"{prefix}{window_note['text']} — сохранено {processed} "
                f"(новых {created}, обновлено {updated})"
            )
            live.update(
                processed=before["processed"] + processed,
                created=before["created"] + created,
                updated=before["updated"] + updated,
            )
            job.payload = {**(job.payload or {}), "live": dict(live)}
            db.commit()

        result = poll_source(
            db,
            source,
            actor_id=actor.id if actor else None,
            on_progress=report,
            on_step=step,
        )
        results.append(
            {
                "source_key": result.source_key,
                "source_name": source.name,
                "found": result.found,
                "created": result.created,
                "updated": result.updated,
                "errors": result.errors,
                "first_error": result.first_error,
            }
        )
        # JSONB не замечает правку словаря на месте — присваивается новый объект.
        job.payload = {**(job.payload or {}), "results": results}
        db.commit()

    created = sum(r["created"] for r in results)
    updated = sum(r["updated"] for r in results)
    errors = sum(r["errors"] for r in results)
    if created:
        job.message = "ИИ-отбор новых закупок…"
        live = (job.payload or {}).get("live") or {}
        job.payload = {**(job.payload or {}), "live": {**live, "source_name": None, "step": "ИИ-отбор новых закупок…"}}
        db.commit()
        check_pending_ai_relevance(db)
    summary = (
        f"Опрошено площадок: {len(results)}; новых закупок {created}, обновлено {updated}"
    )
    if errors:
        summary += f", ошибок {errors}"
        first = next((r["first_error"] for r in results if r.get("first_error")), None)
        if first:
            summary += f": {first}"
    return summary


def _shared_with_twins(handler):
    """После разбора поля, заполненные им (тип конкурса, ОКПД2, регион…), переносятся на
    остальные записи той же закупки — иначе запись из Госплана выпадала бы из фильтров,
    хотя закупка разобрана (29.09.2026, см. `tender_twins`). Сбой переноса разбор не
    отменяет."""

    def run(db: Session, tender: Tender, actor: User | None) -> str:
        message = handler(db, tender, actor)
        try:
            tender_twins.share_fields(db, tender)
            db.commit()
        except Exception as exc:  # noqa: BLE001 - перенос полей вторичен
            db.rollback()
            logger.warning(f"Поля разбора {tender.external_id} не перенесены на двойников: {exc}")
        return message

    return run


def _full_review_shared(db: Session, job: BackgroundJob, actor: User | None) -> str:
    tender = db.get(Tender, job.tender_id) if job.tender_id else None
    message = _run_full_review(db, job, actor)
    if tender is not None:
        try:
            tender_twins.share_fields(db, tender)
            db.commit()
        except Exception as exc:  # noqa: BLE001 - перенос полей вторичен
            db.rollback()
            logger.warning(f"Поля разбора {tender.external_id} не перенесены на двойников: {exc}")
    # Разбор, поставленный наблюдением за закупкой (раздел 118): итог уходит в Bitrix24 полной выгрузкой.
    push_id = (job.payload or {}).get("push_bitrix_tender_id")
    if push_id:
        from app.services import tender_monitor_service

        try:
            note = tender_monitor_service.push_after_review(db, uuid.UUID(push_id))
            if note:
                message = f"{message}; {note}"
        except Exception as exc:  # noqa: BLE001 - разбор уже сохранён, выгрузку можно повторить вручную
            db.rollback()
            logger.warning(f"Выгрузка в Bitrix24 после разбора {push_id} не удалась: {exc}")
            message = f"{message}; выгрузка в Bitrix24 не удалась: {exc}"
    return message


register_handler(JobKind.TENDER_ANALYSIS, _shared_with_twins(_run_analysis_job))
register_job_handler(JobKind.SOURCES_POLL, _run_sources_poll)
register_handler(JobKind.AI_PROFILE_SCORE, _shared_with_twins(_run_profile_score))
register_handler(JobKind.AI_FEEDBACK, _shared_with_twins(_run_feedback))
register_handler(JobKind.TENDER_EVALUATION, _run_evaluation_job)
register_job_handler(JobKind.TENDER_FULL_REVIEW, _full_review_shared)
