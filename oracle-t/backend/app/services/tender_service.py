"""Опрос источников тендеров: вызов адаптера, дедупликация и сохранение, журналирование
(раздел 5.1, 5.9 ТЗ).

Дедупликация двухступенчатая, и обе ступени нужны:

1. **Внутри источника** — по паре (source_id, external_id). Повторный опрос той же площадки
   обновляет запись, а не плодит копии.
2. **Между источниками** — по реестровому номеру закупки (`registry_number`). Одна и та же
   закупка публикуется и в ЕИС, и на ЭТП, а идентификаторы у них разные: без второй ступени
   тендерный отдел видел бы её дважды и дважды же считал по ней AI-оценку.

Победителем при межисточниковом совпадении остаётся запись, которая появилась раньше: у неё
уже есть история, комментарии и, возможно, посчитанная оценка, а перенос всего этого на
новую строку ради «более правильного» источника — риск потерять работу человека. Поля,
которых у неё не было, из второго источника при этом дозаполняются.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Callable
from zoneinfo import ZoneInfo

from loguru import logger
from sqlalchemy import Date, String, and_, case, cast, func, or_, select, true, union_all
from sqlalchemy.orm import Session, aliased

from app.adapters.base import PollError, TenderSummary
from app.adapters.registry import get_adapter
from app.models.log import LogLevel
from app.models.source import (
    FEED_ALL,
    FEED_STANDARD,
    POLL_EXCLUDED_SOURCE_TYPES,
    SEPARATE_FEED_SOURCE_TYPES,
    Source,
    SourceStatus,
    SourceType,
)
from app.models.tender import RelevanceStatus, Tender, TenderStatus
from app.services import notification_service
from app.services import ai_relevance_service, eis_card_dates, relevance_service
from app.services.audit import log_action

# Сутки фильтров по датам — московские: так их видит пользователь в карточке.
_MSK = ZoneInfo("Europe/Moscow")

_UPDATABLE_FIELDS = (
    "title",
    "customer_name",
    "customer_inn",
    "organizer_name",
    "procurement_method",
    "status",
    "price",
    "currency",
    "application_start",
    "application_end",
    "publish_date",
    "source_url",
)


@dataclass
class SourcePollResult:
    source_key: str
    found: int
    created: int
    updated: int
    errors: int
    # Текст первой ошибки — в итог задачи (08.12.2026): «ошибок 1» без причины ничего не говорит.
    first_error: str | None = None


def get_source_by_key(db: Session, key: str) -> Source | None:
    return db.scalar(select(Source).where(Source.key == key))


def list_sources(db: Session) -> list[Source]:
    return list(db.scalars(select(Source).order_by(Source.name)))


# Реестровый номер закупки в ЕИС: 19 цифр по 44-ФЗ, 11 цифр с тройкой впереди по 223-ФЗ.
# Часть площадок публикует закупку под этим же номером, не выделяя его отдельным полем:
# тогда номер выводится из `external_id`, а не требуется от каждого адаптера отдельно.
# До 28.09.2026 узнавался только 19-значный — и закупки 223-ФЗ с Росэлторга, ГПБ, ТЭК-Торга
# ложились в список второй строкой рядом с той же закупкой из ЕИС (72 номера с дублями).
_REGISTRY_NUMBER_RE = re.compile(r"^(\d{19}|3\d{10})$")


def _registry_number(summary: TenderSummary) -> str | None:
    if summary.registry_number:
        return summary.registry_number.strip() or None
    external_id = (summary.external_id or "").strip()
    return external_id if _REGISTRY_NUMBER_RE.match(external_id) else None


def _fill_missing(existing: Tender, summary: TenderSummary) -> bool:
    """Дозаполняет пустые поля записи данными другого источника.

    Именно пустые: перезаписывать заполненное значением с другой площадки нельзя — площадки
    расходятся в формулировках статуса и наименования, и «обновление» превратилось бы в
    перетягивание карточки туда-сюда при каждом опросе.
    """

    changed = False
    for field_name in _UPDATABLE_FIELDS:
        new_value = getattr(summary, field_name)
        if new_value is not None and getattr(existing, field_name) is None:
            setattr(existing, field_name, new_value)
            changed = True
    return changed


# Общая витрина Росэлторга и его корпоративные секции (источники `roseltorg_*`, 20.10.2026)
# видят одни и те же процедуры под одним номером площадки. Номера вида `ROSSETI…`/`RH…`/`RT…`
# — не реестровые номера ЕИС, и обычная дедупликация по `registry_number` их не склеивает.
ROSELTORG_KEY = "roseltorg"


def _is_roseltorg_family(source_key: str | None) -> bool:
    return source_key == ROSELTORG_KEY or (source_key or "").startswith(f"{ROSELTORG_KEY}_")


def _roseltorg_twin(db: Session, source: Source, external_id: str) -> Tender | None:
    """Та же процедура, собранная другим источником семейства Росэлторга."""

    if not _is_roseltorg_family(source.key):
        return None
    return db.scalar(
        select(Tender)
        .join(Source, Source.id == Tender.source_id)
        .where(
            Tender.external_id == external_id,
            Tender.source_id != source.id,
            or_(Source.key == ROSELTORG_KEY, Source.key.like(f"{ROSELTORG_KEY}\\_%")),
        )
    )


def _same_feed_condition(source: Source):
    if source.type in SEPARATE_FEED_SOURCE_TYPES:
        return Source.type == source.type
    return Source.type.notin_(SEPARATE_FEED_SOURCE_TYPES)


def _apply_structured_fields(db: Session, tender: Tender, summary: TenderSummary) -> None:
    """ОКПД2 и регион, если источник отдал их готовыми (API Госплана). HTML-площадки их не
    знают — там эти поля заполняют разбор карточки и ИИ-анализ."""

    if summary.okpd2_code:
        tender.okpd2_code = summary.okpd2_code[:20]
    if summary.region_code:
        from app.models.region import Region

        region = db.get(Region, summary.region_code)
        if region is not None:
            tender.region_organizer_code = region.code
            tender.federal_district_code = region.federal_district_code


def _renumber_lots(db: Session, source_id, registry_number: str) -> None:
    """Номера лотов у записей одной площадки с общим номером процедуры (10.12.2026).

    Тендерплан отдаёт лоты процедуры не из ЕИС отдельными закупками (свой `_id`, общий
    `number`), номера лота в API нет. Порядок — по `external_id`: у Тендерплана это ObjectId,
    он растёт в порядке появления лотов, то есть совпадает с порядком публикации. Нумеруем
    заново при каждом новом лоте: история приходит от новых к старым, и лот, найденный
    позже, может стоять раньше уже пронумерованных. Одна запись — номера нет."""

    lots = db.scalars(
        select(Tender)
        .where(Tender.source_id == source_id, Tender.registry_number == registry_number)
        .order_by(Tender.external_id, Tender.id)
    ).all()
    for index, lot in enumerate(lots, start=1):
        number = index if len(lots) > 1 else None
        if lot.lot_no != number:
            lot.lot_no = number
            db.add(lot)


def _save_error_text(summary: TenderSummary, exc: Exception) -> str:
    """Короткая причина, почему закупка не сохранилась (09.12.2026): раньше в баннер опроса
    уходил `str(exc)` SQLAlchemy — весь INSERT с параметрами на пол-экрана. Для человека —
    номер закупки и первая строка ошибки базы; полный текст остаётся в журнале сервера."""

    from sqlalchemy.exc import DBAPIError

    logger.warning(f"Закупка {summary.external_id} не сохранена: {exc}")
    reason = exc.orig if isinstance(exc, DBAPIError) and exc.orig is not None else exc
    first_line = (str(reason).strip().splitlines() or [type(reason).__name__])[0]
    return f"закупка {summary.external_id} не сохранена: {first_line[:200]}"


# Учебные процедуры площадок (17.12.2026, раздел 226): Сбербанк-АСТ публикует в общей выдаче
# «!!!-- Тест. Заявки не подавать --!!!» с датой размещения в 2030 году. На боевом их 13, и
# «Аналитика» строила график за 12 месяцев до сентября 2030. Не закупки — не сохраняются.
_PLATFORM_TEST_RE = re.compile(
    r"\bтест\w*\b.*\b(?:заявки\s+не\s+подавать|не\s+подавать\s+заявки)\b", re.IGNORECASE
)


def is_platform_test(title: str | None) -> bool:
    return bool(title and _PLATFORM_TEST_RE.search(title.replace("ё", "е")))


def _upsert_tender(
    db: Session,
    source: Source,
    summary: TenderSummary,
    *,
    groups: list | None = None,
) -> bool:
    """Возвращает True, если создана новая запись, False — если запись уже была.

    «Уже была» покрывает два случая: повторная выдача той же площадки (обновляем поля) и
    та же закупка, пришедшая с другой площадки под своим идентификатором (дубль не
    создаётся, у существующей записи дозаполняются пустые поля).

    Сессия работает с `autoflush=False` (см. app/db/session.py), поэтому запись, добавленная
    чуть раньше в этом же вызове `poll_source`, ещё не видна обычному SELECT, пока её явно не
    сбросить (`flush`) — без этого дубль external_id в одной пачке (например, из-за пересечения
    страниц поиска источника) не был бы найден и привёл бы к падению на уникальном ограничении
    `uq_tenders_source_external_id` при коммите."""

    existing = db.scalar(
        select(Tender).where(
            Tender.source_id == source.id, Tender.external_id == summary.external_id
        )
    )
    registry_number = _registry_number(summary)

    if existing is None:
        # Секция Росэлторга точнее общей витрины: закупку, которую раньше принёс общий
        # «Росэлторг», секция забирает себе — иначе она не нашлась бы фильтром по площадке
        # «Росэлторг — Россети». Обратное (витрина нашла закупку секции) — просто не дубль.
        family_twin = _roseltorg_twin(db, source, summary.external_id)
        if family_twin is not None:
            if source.key != ROSELTORG_KEY and family_twin.source.key == ROSELTORG_KEY:
                family_twin.source_id = source.id
                db.add(family_twin)
            elif _fill_missing(family_twin, summary):
                db.add(family_twin)
            return False

        # Вторая ступень дедупликации: та же закупка могла прийти с другой площадки под
        # своим идентификатором. Пустой `registry_number` под условие не подставляем — иначе
        # все записи без номера схлопнулись бы в одну.
        #
        # Дубли ищутся только внутри своего канала: Госплан — отдельный канал сбора
        # (переключатель «Стандартные ресурсы | Госплан»), и закупка, которую ЕИС уже
        # принесла, в канале Госплана обязана появиться своей строкой — иначе он был бы
        # пуст ровно на тех закупках, по которым каналы и сравнивают.
        if registry_number is None:
            registry_number = eis_number_for_platform_record(db, source, summary)
        if registry_number is not None:
            twin = db.scalar(
                select(Tender)
                .join(Source, Source.id == Tender.source_id)
                .where(
                    Tender.registry_number == registry_number,
                    Tender.source_id != source.id,
                    _same_feed_condition(source),
                )
            )
            if twin is not None:
                if _fill_missing(twin, summary):
                    db.add(twin)
                logger.info(
                    f"Закупка {registry_number} уже есть из источника {twin.source_id} — "
                    f"дубль от {source.key} не создаётся"
                )
                return False

        tender = Tender(
            source_id=source.id,
            external_id=summary.external_id,
            registry_number=registry_number,
            **{field: getattr(summary, field) for field in _UPDATABLE_FIELDS},
        )
        _apply_structured_fields(db, tender, summary)
        db.add(tender)
        # Тип конкурса по наименованию — чтобы фильтр по типу работал с момента сбора;
        # ИИ-анализ, когда его запустят, поставит свой вердикт по ТЗ.
        from app.services.tender_gaps_service import fill_type_from_title

        fill_type_from_title(tender)
        # Тип прибора (11 видов файла «Параметры для ПУ») — тоже с момента сбора, по
        # наименованию; после разбора документации уточняется по требованиям.
        from app.services.meter_kind import tender_kinds

        tender.meter_kinds = tender_kinds(tender.title)
        # Профиль релевантности применяется сразу при сборе — до скачивания документации и
        # до вызова модели (раздел 5.1.1 ТЗ). Не прошедший тендер не удаляется: он помечен
        # и виден в списке при снятии фильтра, потому что профиль настраивают люди и он
        # вполне может оказаться слишком узким.
        relevance_service.apply_to_tender(db, tender, groups)
        db.flush()
        if registry_number is not None:
            _renumber_lots(db, source.id, registry_number)
        if registry_number is not None:
            # Та же закупка из другого канала (Госплан) — своей строкой, но с общим разбором:
            # если закупку уже разобрали, новая запись сразу показывает этот разбор.
            from app.services import tender_twins

            primary = tender_twins.link(db, tender)
            if primary.id != tender.id:
                tender_twins.share_fields(db, primary)
            adopt_platform_twins(db, source, tender)
        return True

    changed = False
    if registry_number is not None and existing.registry_number != registry_number:
        existing.registry_number = registry_number
        changed = True
    for field_name in _UPDATABLE_FIELDS:
        new_value = getattr(summary, field_name)
        # ИНН мог быть исправлен вручную: повторный опрос не заменяет его значением площадки.
        if field_name == "customer_inn" and existing.customer_inn:
            continue
        if new_value is not None and getattr(existing, field_name) != new_value:
            # Точный срок из карточки ЕИС не затирается грубым значением площадки за тот же
            # день (дата без времени, местное время без пояса); перенос на другой день — да.
            if eis_card_dates.keep_card_deadline(db, existing, field_name, new_value):
                continue
            setattr(existing, field_name, new_value)
            changed = True
    if changed:
        db.add(existing)
    return False


# Сколько новых закупок проверяем моделью прямо в момент сбора. Остальное — кнопкой
# «Проверить моделью» в настройках: опрос источника не должен превращаться в получасовую
# операцию из-за одной площадки, вывалившей сотню записей.
AI_CHECK_ON_POLL_LIMIT = 25
# Сколько накопившихся непроверенных закупок модель разбирает после опроса всех площадок.
# Поштучный лимит выше защищает от лавины с одной площадки; этот — добирает хвост, чтобы
# «не смотрели» не копилось неделями: пока модель не ответила, тендер висит в списке.
AI_CHECK_AFTER_POLL_LIMIT = 200


def check_pending_ai_relevance(db: Session, *, limit: int = AI_CHECK_AFTER_POLL_LIMIT) -> None:
    """Добирает ИИ-отбором хвост прошедших профиль, но ещё не проверенных закупок."""

    try:
        result = ai_relevance_service.check_batch(db, limit=limit)
    except Exception as exc:  # noqa: BLE001 - сбой модели не отменяет успешный сбор
        logger.warning(f"ИИ-отбор после опроса не выполнен: {exc}")
        return
    if result.checked or result.failed:
        logger.info(
            f"ИИ-отбор после опроса: проверено {result.checked}, подобрано {result.relevant}, "
            f"отклонено {result.rejected}, сбоев {result.failed}"
        )


def history_target(today: date | None = None) -> date:
    """С какой даты размещения сбор должен покрывать закупки каналов с историей.

    09.12.2026 (раздел 176): данные — за два прошлых года и текущий: в 2026 году — с 1 января
    2024-го, в 2027-м — с 1 января 2025-го (требование пользователя). Было — с 1 января
    прошлого года (08.12.2026). Собранное не удаляется, поэтому граница сдвигается только
    вперёд по сбору: с новым годом опрос ничего не дочитывает — нужный период уже в базе."""

    today = today or date.today()
    return date(today.year - 2, 1, 1)


def poll_source(
    db: Session,
    source: Source,
    *,
    actor_id: uuid.UUID | None = None,
    on_progress: Callable[[int, int, int], None] | None = None,
    on_step: Callable[[str], None] | None = None,
) -> SourcePollResult:
    """Опрашивает один источник. Ошибка этого источника не должна прерывать опрос
    остальных (раздел 5.1, 5.9 ТЗ) — вызывающий код (планировщик/CLI) может смело звать
    эту функцию в цикле по всем источникам без try/except снаружи.

    Выдача сохраняется порциями по `POLL_BATCH_SIZE` записей по мере того, как адаптер их
    вычитывает (правка 17.09.2026): каждая порция коммитится сразу, и новые закупки видны в
    списке ещё до конца опроса, а не после всех 11 000 строк ЭТП ГПБ. `on_progress`
    получает (обработано, создано, обновлено) после каждой порции — для строки прогресса.

    История (08.12.2026, раздел 171): у адаптеров с `list_history` (Тендерплан) опрос сам
    проходит выдачу с `history_target()`, пока период не покрыт (`source.history_from`), —
    иначе закупки, размещённые до подключения канала, в базу не попадали, и фильтр по дате их
    не находил. Без ручных кнопок: покрытие — забота сбора, а не пользователя. `on_step`
    получает подпись шага истории («ключ, архив») — для хода задачи.
    """

    # Ключевые слова берутся из профиля релевантности (раздел 5.1.1 ТЗ), а не из констант
    # адаптера: охват — настройка компании, а не свойство кода площадки. Профиль заводится
    # здесь же, если его ещё нет (первый опрос из CLI на свежей базе): без него адаптер ушёл
    # бы на площадку с двумя фразами из констант, а собранное осталось бы без отметок.
    relevance_service.get_or_create_profile(db)
    adapter = get_adapter(
        source.adapter_key, search_keywords=relevance_service.search_queries(db)
    )
    # Ключ платного тарифа и прочие учётки площадки — только тем адаптерам, что их просят.
    use_credentials = getattr(adapter, "use_credentials", None)
    if use_credentials is not None:
        from app.services.credentials_service import get_credentials_for_source

        use_credentials(get_credentials_for_source(db, source.key))

    if adapter is None:
        log_action(
            db,
            component="scheduler",
            action=f"poll_source:{source.key}",
            result="skipped",
            level=LogLevel.WARNING,
            details="Адаптер для источника не реализован",
            user_id=actor_id,
        )
        db.commit()
        return SourcePollResult(source.key, 0, 0, 0, 0)

    created = 0
    updated = 0
    processed = 0
    # Группы читаются один раз на весь опрос, а не на каждый тендер: их девять, а записей в
    # выдаче — сотни.
    groups = relevance_service.active_groups(db)
    errors: list[PollError] = []
    # Что уже сохранено из порций: адаптер после возврата отдаёт полную выдачу, и её
    # остаток (меньше порции) и обновлённые по ходу записи досохраняются без повтора.
    saved: dict[str, TenderSummary] = {}

    def save_batch(summaries: list[TenderSummary]) -> None:
        nonlocal created, updated, processed
        for summary in summaries:
            if is_platform_test(summary.title):
                processed += 1
                continue
            try:
                # Точка сохранения на каждую запись: ошибка базы на одной строке откатывает
                # только её, а не всю порцию, и не оставляет сессию в сломанном состоянии.
                with db.begin_nested():
                    is_new = _upsert_tender(db, source, summary, groups=groups)
                if is_new:
                    created += 1
                else:
                    updated += 1
            except Exception as exc:  # noqa: BLE001 - ошибка одной записи не должна прервать остальные
                errors.append(PollError(summary.external_id, _save_error_text(summary, exc)))
            saved[summary.external_id] = summary
            processed += 1
        db.commit()
        if on_progress is not None:
            on_progress(processed, created, updated)

    list_history = getattr(adapter, "list_history", None)
    target = history_target()
    history_from = (
        target
        if list_history is not None and (source.history_from is None or source.history_from > target)
        else None
    )
    action = f"poll_source:{source.key}" if history_from is None else f"history_source:{source.key}"
    adapter.on_batch = save_batch
    try:
        if history_from is None:
            outcome = adapter.list_new_tenders(since=source.last_polled_at)
        else:
            outcome = list_history(history_from, since=source.last_polled_at, on_step=on_step)
    except Exception as exc:  # noqa: BLE001 - изоляция сбоя одного источника (раздел 5.1, 5.9 ТЗ)
        logger.exception(f"Опрос источника {source.key} завершился ошибкой")
        log_action(
            db,
            component="scheduler",
            action=action,
            result="error",
            level=LogLevel.ERROR,
            details=str(exc),
            user_id=actor_id,
        )
        db.commit()
        # Полностью сорвавшийся опрос площадки — событие для администратора (раздел 5.9 ТЗ).
        # Отдельные ошибки внутри выдачи (одна битая строка) сюда не попадают: они и так
        # изолированы и лежат в журнале.
        notification_service.notify_critical_error(
            db,
            subject=f"Опрос источника «{source.name}» завершился ошибкой",
            details=str(exc),
        )
        return SourcePollResult(
            source.key, processed, created, updated, len(errors) + 1, first_error=str(exc)
        )
    finally:
        adapter.on_batch = None

    errors.extend(outcome.errors)
    # Остаток выдачи: последняя неполная порция и записи, которые адаптер обновил уже после
    # того, как отдал их (та же закупка встретилась по другому слову с новыми полями).
    save_batch(
        [
            summary
            for summary in outcome.tenders
            if saved.get(summary.external_id) is not summary
        ]
    )

    source.last_polled_at = datetime.now(timezone.utc)
    # Период покрыт, только если история прошла без ошибок: без токена или при сбое выдачи
    # следующий опрос попробует снова, а не решит, что всё уже собрано.
    if history_from is not None and not errors:
        source.history_from = history_from
    db.add(source)
    db.flush()

    # ИИ-отбор новых закупок сразу после сбора (раздел 5.4 ТЗ): человек должен открыть список
    # и увидеть помеченное «Подобрано ИИ», а не запускать проверку руками. Ограничение по
    # числу — защита от лавины: если источник вывалил сотни новых записей, разбираем первую
    # партию сейчас, остальное дочистит кнопка в настройках.
    #
    # Отдельные каналы (Госплан, Тендерплан) модель на сборе не проверяет: они почти
    # целиком повторяют ЕИС, и проверка умножила бы расход на ИИ ради сравнения каналов. Непроверенное доступно
    # кнопке «Проверить моделью» в настройках.
    if created and source.type not in SEPARATE_FEED_SOURCE_TYPES:
        try:
            ai_relevance_service.check_batch(db, limit=min(created, AI_CHECK_ON_POLL_LIMIT))
        except Exception as exc:  # noqa: BLE001 - сбой модели не отменяет успешный сбор
            logger.warning(f"ИИ-отбор после опроса {source.key} не выполнен: {exc}")

    details = "" if history_from is None else f"История с {history_from:%d.%m.%Y}: "
    details += f"Найдено {processed}, создано {created}, обновлено {updated}, ошибок {len(errors)}"
    if errors:
        details += "; " + "; ".join(f"{e.external_id or '?'}: {e.message}" for e in errors[:10])

    log_action(
        db,
        component="scheduler",
        action=action,
        result="success" if not errors else "partial_error",
        level=LogLevel.INFO if not errors else LogLevel.WARNING,
        details=details,
        user_id=actor_id,
    )
    db.commit()
    return SourcePollResult(
        source.key, processed, created, updated, len(errors),
        first_error=errors[0].message if errors else None,
    )


def list_pollable_sources(db: Session) -> list[Source]:
    """Площадки, которые обходит плановый опрос. Отдельно — чтобы планировщик мог записать
    в журнал «запущен: площадок N» до начала долгого обхода (14.10.2026)."""

    return list(db.scalars(
        select(Source).where(
            Source.status == SourceStatus.ACTIVE.value,
            Source.adapter_key.is_not(None),
            # Источники справочника продукции (ФГИС, сайт производителя) живут в той же
            # таблице ради общего управления, но тендеров не отдают — у них своё расписание
            # и свой сервис синхронизации (`app/services/catalog_sync_service.py`). Ручные
            # заявки — тоже не площадка: их заводит человек, опрашивать там нечего.
            Source.type.notin_(POLL_EXCLUDED_SOURCE_TYPES),
        )
    ))


def poll_all_active_sources(
    db: Session, *, actor_id: uuid.UUID | None = None
) -> list[SourcePollResult]:
    from app.core import activity

    sources = list_pollable_sources(db)
    results: list[SourcePollResult] = []
    for index, source in enumerate(sources):
        # Ход планового опроса — в центр уведомлений шапки (14.10.2026); вне задания
        # планировщика вызов ничего не делает. С 09.12.2026 — и счётчики порций, и шаг
        # истории: опрос одной площадки с историей идёт десятки минут.
        before = {
            "processed": sum(r.created + r.updated for r in results),
            "created": sum(r.created for r in results),
            "updated": sum(r.updated for r in results),
        }
        activity.progress(
            "poll_sources",
            done=index,
            total=len(sources),
            message=f"Опрос: {source.name}",
            counters=dict(before),
            detail=source.name,
        )

        def report(processed: int, created: int, updated: int, before: dict = before) -> None:
            activity.progress(
                "poll_sources",
                counters={
                    "processed": before["processed"] + processed,
                    "created": before["created"] + created,
                    "updated": before["updated"] + updated,
                },
            )

        def step(label: str, name: str = source.name) -> None:
            activity.progress("poll_sources", detail=f"{name} · история: {label}")

        results.append(
            poll_source(db, source, actor_id=actor_id, on_progress=report, on_step=step)
        )
    activity.progress(
        "poll_sources", done=len(sources), message="ИИ-отбор новых закупок…", detail="ИИ-отбор новых закупок…"
    )
    return results


def poll_sources(
    db: Session, source_keys: list[str], *, actor_id: uuid.UUID | None = None
) -> list[SourcePollResult]:
    """Опрашивает конкретный набор источников по их `key` — используется кнопкой
    «Синхронизировать» / модалкой «Ресурсы» на странице тендеров, в отличие от
    `poll_all_active_sources` (плановый прогон по расписанию, все активные источники сразу).
    Неизвестный ключ молча пропускается — вызывающая сторона (эндпоинт) сама решает, считать
    ли это ошибкой."""

    results = []
    for key in source_keys:
        source = get_source_by_key(db, key)
        if source is not None and source.type not in POLL_EXCLUDED_SOURCE_TYPES:
            results.append(poll_source(db, source, actor_id=actor_id))
    return results


def get_tender_by_id(db: Session, tender_id: uuid.UUID) -> Tender | None:
    return db.get(Tender, tender_id)


@dataclass
class TenderFilters:
    """Фильтры списка тендеров (раздел 5.6 ТЗ): дата, регион, тип конкурса, сумма, статус,
    ОКПД2, процент победителя МИРТЕК. Даты — только `date` (без времени): выбор границы
    день-в-день интуитивнее для пользователя, чем точное время; преобразование в границы
    суток — в `list_tenders`."""

    search: str | None = None
    # Заказчик (17.11.2026): все закупки одной организации. Отдельно от `search`, который
    # ищет и по наименованию, и по номеру — «Больница» в общем поиске приносит и закупки
    # на поставку для больниц от других заказчиков.
    customer: str | None = None
    source_keys: list[str] = field(default_factory=list)
    publish_date_from: date | None = None
    publish_date_to: date | None = None
    deadline_from: date | None = None
    deadline_to: date | None = None
    price_min: Decimal | None = None
    price_max: Decimal | None = None
    hide_expired: bool = False
    # Профиль релевантности (раздел 5.1.1 ТЗ). `True` — показывать только прошедшие;
    # не прошедшие при этом не удалены и видны при снятии галочки, потому что профиль
    # настраивают люди и он вполне может оказаться слишком узким.
    #
    # Имя с `profile_` не случайно: рядом живёт `relevance_statuses` — решение ЧЕЛОВЕКА
    # («подтвердил» / «отметил неактуальным»), и в выгрузке Bitrix есть свой `only_relevant`
    # ровно про него. Два разных смысла под одним именем однажды сложатся в неверный отбор.
    only_profile_relevant: bool = False
    # Только то, что модель признала нашим (раздел 5.4 ТЗ). Отдельно от
    # `only_profile_relevant`: профиль ключевых слов — грубое сито, модель — точное.
    only_ai_selected: bool = False
    # «Тендеры-минутки» (04.10.2026): срок подачи заявок истекает в день размещения. Даты
    # сравниваются по Москве — `application_end` хранится в UTC, и закупка, закрывающаяся
    # в 01:00 по Москве, в UTC попала бы на предыдущий день.
    same_day_deadline: bool = False
    # Раздел «Релевантные» / «Неактуальные» (06.10.2026): закупки, которые специалист уже
    # отметил. `relevant` — «Релевантна» и дальше по пайплайну, `rejected` — «Неактуально».
    # `finished` — «Завершённые» (01.12.2026): закупка закончилась, победитель — в `winner`.
    marked: str | None = None
    # Только разобранные закупки (14.10.2026): у которых ИИ-разбор документации уже извлёк
    # требования. Разобранных единицы на тысячи собранных, и без отдельного раздела их
    # приходилось выискивать по счётчику требований в карточках.
    analyzed: bool = False
    # Поля, которые заполняет ИИ-анализ (Этапы 5-6). Пока анализ не выполнен, они пустые —
    # тендер просто не попадёт в выдачу с таким фильтром, и это верно: пользователь ищет
    # разобранные закупки.
    region_codes: list[str] = field(default_factory=list)
    federal_district_codes: list[int] = field(default_factory=list)
    tender_types: list[str] = field(default_factory=list)
    # Типы приборов учёта (11 видов файла «Параметры для ПУ»): закупка проходит, если
    # среди её типов есть хотя бы один выбранный.
    meter_kinds: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)
    relevance_statuses: list[str] = field(default_factory=list)
    # Этап внутреннего пайплайна (раздел 5.6 ТЗ). Отдельно от `statuses`: состояние закупки
    # на площадке и стадия нашей работы с ней — разные вопросы, и фильтруют по ним порознь.
    stages: list[str] = field(default_factory=list)
    assignee_ids: list[uuid.UUID] = field(default_factory=list)
    # Префиксы кодов ОКПД2: закупка проходит, если её код начинается с любого из них
    # («26.51» включает всё вложенное). Список, а не строка — в фильтре можно отметить
    # несколько веток классификатора.
    okpd2_prefixes: list[str] = field(default_factory=list)
    # Пользовательский профиль релевантности (`relevance_profile_service`): только закупки из
    # его совпадений. Совпадения к этому моменту уже досчитаны эндпоинтом.
    relevance_profiles: list["ProfileScope"] = field(default_factory=list)
    # Как сочетаются несколько профилей на одной площадке: `any` — подошёл любой, `all` — все.
    relevance_profiles_mode: str = "any"
    # Профили выбраны человеком явно (а не «общие по умолчанию»): закупки площадок, где не
    # действует ни один выбранный профиль, скрываются, а не проходят без отбора (29.10.2026).
    relevance_profiles_strict: bool = False
    # Скрыть то, что модель явно признала чужим (`ai_relevant = FALSE`). Отдельно от профилей
    # (05.10.2026): раньше это условие пряталось за галочкой «Только прошедшие профиль», и
    # пользователь не видел, что закупки скрывает не профиль, а модель.
    hide_ai_rejected: bool = False
    win_percentage_min: Decimal | None = None
    win_percentage_max: Decimal | None = None
    # Диапазон итоговой AI-оценки по профилю (раздел 5.5.1 ТЗ) — главный фильтр списка
    # с 03.09.2026.
    ai_score_min: Decimal | None = None
    ai_score_max: Decimal | None = None
    # Только избранное этого пользователя (замечание тестировщика 16.09.2026). Идентификатор
    # подставляет эндпоинт из текущего пользователя, а не query-параметр: чужое избранное
    # через API читать нельзя.
    bookmarked_by_user_id: uuid.UUID | None = None
    # Теги (замечание 17.09.2026): закупка проходит, если у неё есть хотя бы один из них.
    tag_ids: list[uuid.UUID] = field(default_factory=list)
    # Канал сбора (переключатель на странице тендеров, 28.09.2026): `standard` — площадки
    # из «Источников тендеров» и ручные заявки, `gosplan`/`tenderplan` — внешний
    # сервис с тем же именем (см. `FEEDS`), `all` — все каналы без дублей одной закупки
    # (08.11.2026), `None` — все записи как есть (внутренние вызовы).
    feed: str | None = None


# По каким столбцам разрешена сортировка (раздел 5.6 ТЗ — «по всем столбцам»). Явный
# перечень, а не `getattr(Tender, name)`: имя столбца приходит из query-параметра, и
# сортировка по произвольному атрибуту модели была бы дырой в API.
_SORTABLE_COLUMNS: dict[str, object] = {
    "publish_date": Tender.publish_date,
    "application_end": Tender.application_end,
    "price": Tender.price,
    "title": Tender.title,
    "customer_name": Tender.customer_name,
    "status": Tender.shown_status,
    "okpd2_code": Tender.okpd2_code,
    "tender_type": Tender.tender_type,
    "relevance_status": Tender.relevance_status,
    "stage": Tender.stage,
    "created_at": Tender.created_at,
}

DEFAULT_SORT = "created_at"

# Ключ, под которым и счётчики, и колонки собирают тендеры с пустым статусом. Тем же
# словом интерфейс называет колонку «Без статуса».
UNCLASSIFIED = "unclassified"


def fold_yo(text: str) -> str:
    """«Ё» → «е» для поиска без учёта разницы между ними."""

    return text.replace("ё", "е").replace("Ё", "Е")


def _folded(column):
    return func.replace(func.replace(column, "ё", "е"), "Ё", "Е")


# Организационно-правовая форма в поиске не различает (замечание 22.10.2026): заказчика
# пишут то «АКЦИОНЕРНОЕ ОБЩЕСТВО "ЭНЕРГОСБЫТ ПЛЮС"», то «АО «ЭнергосбыТ Плюс»», и поиск
# целой строкой с кавычками не находил ничего. Форма и кавычки из запроса выбрасываются,
# остальные слова ищутся каждое по отдельности.
_LEGAL_FORM_WORDS = frozenset(
    {
        "акционерное", "общество", "публичное", "открытое", "закрытое", "непубличное",
        "ограниченной", "ответственностью", "ао", "пао", "оао", "зао", "нао", "ооо",
    }
)
_SEARCH_WORD = re.compile(r"[0-9a-zа-я]+")


def search_words(text: str) -> list[str]:
    """Слова запроса для поиска: без кавычек, знаков и организационно-правовой формы.
    Запрос из одной формы («ООО») ищется как есть."""

    words = _SEARCH_WORD.findall(fold_yo(text).lower())
    meaningful = [word for word in words if word not in _LEGAL_FORM_WORDS and len(word) > 1]
    return meaningful or words


def analyzed_condition():
    """Закупка разобрана — ИИ-разбор извлёк из документации хотя бы одно требование.
    Требования лежат у записи с разбором (`analysed_tender_id`), поэтому двойник из
    Госплана считается разобранным вместе с оригиналом."""

    from app.models.analysis import Requirement

    return (
        select(Requirement.id)
        .where(Requirement.tender_id == analysed_tender_id())
        .correlate(Tender)
        .exists()
    )


def analysed_tender_id():
    """Запись, у которой хранится разбор закупки, — для коррелированных подзапросов по
    оценке и проценту: у записи-двойника из Госплана они свои не считаются (29.09.2026,
    см. `app/services/tender_twins.py`)."""

    return func.coalesce(Tender.analysis_tender_id, Tender.id)


def mirtek_win_percentage_subquery():
    """Коррелированный подзапрос «процент победителя МИРТЕК по этому тендеру».

    Нужен и для фильтра, и для сортировки по проценту. Именно подзапрос, а не JOIN:
    join с `win_percentages` размножил бы строки тендеров по числу производителей, и
    пришлось бы городить distinct поверх сортировки.
    """

    # Импорт внутри функции: `analysis` ссылается на тендеры, и импорт на уровне модуля
    # замкнул бы кольцо через `models.tender`.
    from app.models.analysis import WinPercentage
    from app.models.manufacturer import Manufacturer

    return (
        select(WinPercentage.percentage)
        .join(Manufacturer, Manufacturer.id == WinPercentage.manufacturer_id)
        .where(
            WinPercentage.tender_id == analysed_tender_id(),
            Manufacturer.is_mirtek.is_(True),
            WinPercentage.is_current.is_(True),
        )
        .correlate(Tender)
        .limit(1)
        .scalar_subquery()
    )


def ai_score_subquery():
    """Коррелированный подзапрос «итоговая AI-оценка по профилю у этого тендера».

    Ровно та же роль, что у `mirtek_win_percentage_subquery`, но по другой метрике: с
    03.09.2026 в списке, фильтрах и уведомлениях главной стала именно она. Берётся текущая
    версия оценки — пересчёты хранятся историей (раздел 7 ТЗ).
    """

    from app.models.ai_profile import AiProfileScore

    return (
        select(AiProfileScore.overall_score)
        .where(
            AiProfileScore.tender_id == analysed_tender_id(),
            AiProfileScore.is_current.is_(True),
        )
        .correlate(Tender)
        .limit(1)
        .scalar_subquery()
    )


def feed_condition_for(feed: str | None, prefer=None):
    """Условие «закупка из этого канала сбора» — для списка, доски, выгрузки и счётчиков.

    `prefer` — остальные условия фильтра: в канале «Все» представителем закупки становится
    запись, которая им отвечает (см. `_all_feeds_representatives`)."""

    if feed in SEPARATE_FEED_SOURCE_TYPES:
        types = select(Source.id).where(Source.type == feed)
        return Tender.source_id.in_(types)
    if feed == FEED_STANDARD:
        types = select(Source.id).where(Source.type.notin_(SEPARATE_FEED_SOURCE_TYPES))
        return Tender.source_id.in_(types)
    if feed == FEED_ALL:
        return Tender.id.in_(_all_feeds_representatives(prefer))
    return None


def _all_feeds_representatives(prefer=None):
    """Канал «Все» (08.11.2026): по одной записи на закупку из всех каналов.

    Внутри канала дубли не создаются (`_upsert_tender`), но между каналами — намеренно:
    одна закупка лежит строкой ЕИС, строкой Госплана и строкой Тендерплана. В общей куче
    это три одинаковые карточки, поэтому из записей с одним реестровым номером остаётся
    одна: сначала та, по которой человек уже вынес решение («Релевантна»/«Неактуально» —
    его работа не должна пропасть из виду), затем запись стандартных ресурсов (там
    площадка проведения и ссылка на неё), затем Госплан, Тендерплан, затем самая ранняя.

    Вторая ступень (09.11.2026) — закупки без номера ЕИС, см. `_twin_key`: из записей с
    одним ключом остаются записи одной площадки — той, чья запись лучшая по тому же
    порядку. Записи самой этой площадки не схлопываются между собой: на одной площадке
    одинаковые наименование, заказчик и день — это разные процедуры (лоты отдельными
    закупками), а не перепубликация. Кроме точных копий (16.12.2026): та же сумма и тот же
    срок подачи у записи без номера лота — одна закупка, пришедшая под двумя `_id`.
    Где ещё нашлась закупка, карточке подсказывает `feed_sources_by_tender`.

    Представитель выбирается среди записей, отвечающих фильтру (`prefer`, 16.11.2026).
    Раньше им становилась самая ранняя запись, а фильтр накладывался уже на неё: если именно
    она не проходила (модель отклонила строку ЕИС, у строки Госплана нет заказчика для поиска,
    срок у площадки другой), из списка пропадала вся закупка, хотя соседняя запись фильтру
    отвечала. Так «пропали» 32616555108 и 32616535832 (Холодов видел их в пятницу, в
    понедельник их не было). Решение человека по-прежнему главнее: отмеченная запись —
    представитель, даже если не проходит, иначе «Неактуально» обходилось бы двойником."""

    feed_rank = case(
        (Source.type == SourceType.GOSPLAN.value, 1),
        (Source.type == SourceType.TENDERPLAN.value, 2),
        else_=0,
    )
    passes = () if prefer is None else (case((prefer, 0), else_=1).label("passes"),)
    order = (
        Tender.relevance_marked_at.is_(None).label("unmarked"),
        *passes,
        feed_rank.label("feed_rank"),
        Tender.created_at.label("created_at"),
    )
    by_number = (
        select(
            Tender.id.label("id"),
            Tender.source_id.label("source_id"),
            # 64-битный хеш вместо самого ключа (~200 символов): строка набора узкая, и
            # сортировки второй ступени не уходят на диск. Совпадение хешей у разных ключей
            # при сотнях тысяч закупок — порядка 1e-10.
            func.hashtextextended(_twin_key(), 0).label("twin_key"),
            Tender.price.label("price"),
            Tender.application_end.label("application_end"),
            Tender.lot_no.label("lot_no"),
            *order,
            func.row_number()
            .over(
                # Лоты одной процедуры — разные закупки (10.12.2026): шесть лотов RAD260047485
                # из Тендерплана схлопывались в одну строку. Запись без номера лота (ЕИС,
                # Госплан — извещение целиком) идёт в паре с первым лотом.
                partition_by=(
                    func.coalesce(Tender.registry_number, cast(Tender.id, String)),
                    func.coalesce(Tender.lot_no, 1),
                ),
                order_by=(*order, Tender.id),
            )
            .label("rn"),
        )
        .join(Source, Source.id == Tender.source_id)
    )
    if prefer is not None:
        # Скорость (09.12.2026, раздел 175): представителя ищем только среди записей, которые
        # могут им стать и попасть в выдачу, — отвечающих фильтру и отмеченных человеком.
        # Остальные ничего не меняют: запись, не отвечающая фильтру и без отметки, стоит в
        # порядке после любой отвечающей и любой отмеченной — представителем (и победителем
        # второй ступени) она становится, только когда в группе нет ни тех, ни других, а тогда
        # группа в выдачу не попадает всё равно. Раньше окно шло по всей таблице на каждый
        # подсчёт, и воронка (~20 подсчётов) на 21 тыс. закупок считалась 10 с.
        by_number = by_number.where(or_(prefer, Tender.relevance_marked_at.is_not(None)))
    by_number = by_number.cte("by_number")
    # Вторая ступень — по тем же строкам первой, без повторного чтения таблицы: порядок
    # записей уже посчитан там же (столбцы `unmarked`, `passes`, `feed_rank`, `created_at`).
    # Окно — только по записям с ключом перепубликации; остальные представители проходят
    # сразу (у большинства закупок номер ЕИС, ключа нет — сортировать их незачем).
    stage_order = [by_number.c[column.name] for column in order] + [by_number.c.id]
    by_twin = (
        select(
            by_number.c.id,
            by_number.c.source_id,
            func.first_value(by_number.c.source_id)
            .over(partition_by=by_number.c.twin_key, order_by=stage_order)
            .label("winner_source_id"),
            by_number.c.price,
            by_number.c.application_end,
            by_number.c.lot_no,
            func.row_number()
            .over(
                partition_by=(
                    by_number.c.twin_key,
                    by_number.c.source_id,
                    by_number.c.price,
                    by_number.c.application_end,
                ),
                order_by=stage_order,
            )
            .label("copy_rn"),
        )
        .where(by_number.c.rn == 1, by_number.c.twin_key.is_not(None))
        .subquery()
    )
    # Точная копия на той же площадке (замечание тендерного специалиста 16.12.2026: две
    # карточки Тендерплана «МАОУ "ЦЕНТР ОБРАЗОВАНИЯ"», 182 600 ₽, срок 17.12 14:42 — разные
    # `_id`, всё остальное одно). Лоты одной площадки по-прежнему не склеиваются: у них
    # своя сумма, а у лотов одной процедуры — номер лота. Без суммы или срока подачи сравнивать
    # не по чему — такие записи остаются отдельными, как раньше.
    not_a_copy = or_(
        by_twin.c.copy_rn == 1,
        by_twin.c.price.is_(None),
        by_twin.c.application_end.is_(None),
        by_twin.c.lot_no.is_not(None),
    )
    return union_all(
        select(by_number.c.id).where(by_number.c.rn == 1, by_number.c.twin_key.is_(None)),
        select(by_twin.c.id).where(by_twin.c.source_id == by_twin.c.winner_source_id, not_a_copy),
    )


def _folded_key(column):
    """Строка для сравнения: нижний регистр, «ё» → «е», только буквы и цифры — кавычки,
    дефисы, точки и пробелы площадки расставляют по-разному («АО ТРАНСНЕФТЬ - ДРУЖБА» и
    «АО "ТРАНСНЕФТЬ - ДРУЖБА"»)."""

    return func.regexp_replace(
        func.replace(func.lower(func.coalesce(column, "")), "ё", "е"), "[^0-9a-zа-я]+", "", "g"
    )


# Формы собственности полностью → сокращённо, длинные раньше коротких («публичное акционерное
# общество» раньше «акционерного общества»). Тот же перечень — в SQL-функции `fold_org_name`
# (миграция 0145); совпадение сверяет `test_holodov_remarks.py`.
ORG_FORMS: tuple[tuple[str, str], ...] = (
    ("непубличное акционерное общество", "ао"),
    ("публичное акционерное общество", "пао"),
    ("закрытое акционерное общество", "зао"),
    ("открытое акционерное общество", "оао"),
    ("акционерное общество", "ао"),
    ("общество с ограниченной ответственностью", "ооо"),
    ("федеральное государственное унитарное предприятие", "фгуп"),
    ("государственное унитарное предприятие", "гуп"),
    ("муниципальное унитарное предприятие", "муп"),
)
_NON_ALNUM_RE = re.compile(r"[^0-9a-zа-я]+")


def fold_text(value: str | None) -> str:
    """То же, что `_folded_key`, на стороне Python."""

    return _NON_ALNUM_RE.sub("", (value or "").lower().replace("ё", "е"))


def fold_org_name(value: str | None) -> str:
    """То же, что SQL-функция `fold_org_name`: форма собственности сокращённо, затем `fold_text`."""

    text = " " + re.sub(r"\s+", " ", (value or "").lower().replace("ё", "е")) + " "
    for full, short in ORG_FORMS:
        text = re.sub(rf"([^0-9a-zа-я]){full}([^0-9a-zа-я])", rf"\g<1>{short}\g<2>", text)
    return _NON_ALNUM_RE.sub("", text)


# Запись площадки и запись ЕИС одной закупки (≈13.11.2026, «Поставка счётчиков
# электроэнергии» Екатеринбургского МУП за 128 926,68 ₽ — в ЕИС и на ТЭК-Торге): ТЭК-Торг номер
# ЕИС не отдаёт, а ключ перепубликации у записи с номером ЕИС намеренно пуст — две записи жили
# рядом. Сводим, только когда совпадает всё: наименование, заказчик, цена до копейки и день
# публикации (±1 день — площадка и ЕИС публикуют в разных часовых поясах), и кандидат ровно один.
_EIS_TWIN_DAYS = 1


def _same_purchase_rows(db: Session, source: Source, title: str | None, customer: str | None,
                     price: Decimal | None, day: date | None, *, exclude_id=None) -> list:
    """Записи-кандидаты своего канала с тем же наименованием, заказчиком, ценой и днём."""

    folded_title, folded_customer = fold_text(title), fold_org_name(customer)
    if price is None or day is None or not folded_title or not folded_customer:
        return []
    query = (
        select(Tender)
        .join(Source, Source.id == Tender.source_id)
        .where(
            Tender.publish_date.between(day - timedelta(days=_EIS_TWIN_DAYS), day + timedelta(days=_EIS_TWIN_DAYS)),
            Tender.price == price,
            Tender.source_id != source.id,
            _same_feed_condition(source),
        )
    )
    if exclude_id is not None:
        query = query.where(Tender.id != exclude_id)
    return [
        row
        for row in db.scalars(query)
        if fold_text(row.title) == folded_title and fold_org_name(row.customer_name) == folded_customer
    ]


def eis_number_for_platform_record(db: Session, source: Source, summary: TenderSummary) -> str | None:
    """Номер ЕИС для новой записи площадки без номера — если та же закупка уже есть из ЕИС."""

    numbers = {
        row.registry_number
        for row in _same_purchase_rows(db, source, summary.title, summary.customer_name, summary.price, summary.publish_date)
        if row.registry_number and _REGISTRY_NUMBER_RE.match(row.registry_number)
    }
    return numbers.pop() if len(numbers) == 1 else None


def adopt_platform_twins(db: Session, source: Source, tender: Tender) -> None:
    """Новая запись ЕИС: записи площадок без номера с той же закупкой получают её номер — и
    в «Всех» сводятся с ней, и разбор у них общий. По одной записи на площадку: две подходящие
    записи одной площадки — это лоты, а не перепубликация."""

    if not tender.registry_number or not _REGISTRY_NUMBER_RE.match(tender.registry_number):
        return
    by_source: dict = {}
    for row in _same_purchase_rows(
        db, source, tender.title, tender.customer_name, tender.price, tender.publish_date, exclude_id=tender.id
    ):
        if row.registry_number is None:
            by_source.setdefault(row.source_id, []).append(row)
    from app.services import tender_twins

    for rows in by_source.values():
        if len(rows) != 1:
            continue
        twin = rows[0]
        twin.registry_number = tender.registry_number
        db.add(twin)
        db.flush()
        primary = tender_twins.link(db, twin)
        if primary.id != twin.id:
            tender_twins.share_fields(db, primary)
        logger.info(f"Запись {twin.external_id} ({twin.source_id}) — та же закупка, что {tender.registry_number} в ЕИС")


def _twin_key(model=Tender):
    """Ключ перепубликации закупки на другой площадке — для записей без номера ЕИС.

    Замечание 09.11.2026: ценовой запрос «АО Транснефть – Дружба» лежит на ЭТП ГПБ
    (№1043057) и на Сбербанк-АСТ (№71349566) — коммерческая процедура, номера ЕИС у неё нет,
    и склейка по реестровому номеру её не видит. Совпадают наименование, заказчик и день
    публикации — по ним и сводим. День обязателен: тот же заказчик повторяет закупку с тем
    же наименованием, и без даты прошлогодняя спряталась бы за свежей.
    У записи с номером ЕИС ключа нет (`NULL`): её дубли надёжно ловит сам номер, а две
    закупки с разными номерами ЕИС — заведомо разные, как бы ни совпадали названия.

    С 09.12.2026 (раздел 175) ключ хранится в `tenders.twin_key` — его пишет триггер
    (миграция `0141_tenders_search_keys`) по выражению `_twin_key_expression`."""

    return model.twin_key


def _twin_key_expression(model=Tender):
    """Ключ перепубликации, вычисленный выражением, — то же, что делает триггер
    `tenders_derived_keys`; держится для сверки в тестах (`test_stored_keys_match_expressions`)."""

    title = _folded_key(model.title)
    # Форма собственности — сокращённо (≈13.11.2026): «АКЦИОНЕРНОЕ ОБЩЕСТВО "…"» у Тендерплана и
    # «АО "…"» у ТЭК-Торга — один заказчик. Функцию `fold_org_name` создаёт миграция 0145.
    customer = func.fold_org_name(model.customer_name)
    day = func.coalesce(model.publish_date, cast(model.created_at, Date))
    has_eis_number = func.coalesce(model.registry_number, "").op("~")(_REGISTRY_NUMBER_RE.pattern)
    return case(
        (
            and_(~has_eis_number, func.length(title) > 0, func.length(customer) > 0),
            func.concat(title, "|", customer, "|", cast(day, String)),
        ),
        else_=None,
    )


def _found_in_sources_condition(source_keys: list[str]):
    """Фильтр площадок в канале «Все»: закупка нашлась хотя бы на одной из них.

    Сама строка может быть записью другого канала (дубли схлопнуты в одну), поэтому
    смотрим и на записи с тем же реестровым номером — иначе выбор «Госплан» терял бы все
    закупки, которые Госплан нашёл вслед за ЕИС. То же для перепубликаций без номера ЕИС
    (`_twin_key`): выбор «Сбербанк-АСТ» не должен терять закупку, представленную записью ГПБ."""

    selected = select(Source.id).where(Source.key.in_(source_keys))
    twin_key = _twin_key()
    return or_(
        Tender.source_id.in_(selected),
        and_(
            Tender.registry_number.is_not(None),
            Tender.registry_number.in_(
                select(Tender.registry_number).where(
                    Tender.source_id.in_(selected), Tender.registry_number.is_not(None)
                )
            ),
        ),
        and_(
            twin_key.is_not(None),
            twin_key.in_(
                select(_twin_key(_TwinTender)).where(_TwinTender.source_id.in_(selected))
            ),
        ),
    )


_TwinTender = aliased(Tender)


def feed_sources_by_tender(db: Session, tenders: list[Tender]) -> dict[uuid.UUID, list[Source]]:
    """Все ресурсы, где нашлась закупка, — метка карточки в канале «Все».

    Своя площадка записи — первой, остальные — источники записей с тем же реестровым
    номером или тем же ключом перепубликации (`_twin_key`), без повторов. Два запроса на
    всю выдачу."""

    numbers = {tender.registry_number for tender in tenders if tender.registry_number}
    others: dict[str, list[Source]] = {}
    if numbers:
        for number, source in db.execute(
            select(Tender.registry_number, Source)
            .join(Source, Source.id == Tender.source_id)
            .where(Tender.registry_number.in_(numbers))
            .order_by(Tender.created_at)
        ).all():
            others.setdefault(number, []).append(source)

    twins: dict[uuid.UUID, list[Source]] = {}
    ids = [tender.id for tender in tenders]
    if ids:
        own_key = _twin_key(_TwinTender)
        for tender_id, source in db.execute(
            select(_TwinTender.id, Source)
            .join(Tender, and_(_twin_key() == own_key, Tender.id != _TwinTender.id))
            .join(Source, Source.id == Tender.source_id)
            .where(_TwinTender.id.in_(ids), own_key.is_not(None))
            .order_by(Tender.created_at)
        ).all():
            twins.setdefault(tender_id, []).append(source)

    result: dict[uuid.UUID, list[Source]] = {}
    for tender in tenders:
        found = [tender.source]
        for source in [*others.get(tender.registry_number or "", []), *twins.get(tender.id, [])]:
            if all(source.id != known.id for known in found):
                found.append(source)
        result[tender.id] = found
    return result


@dataclass(frozen=True)
class ProfileScope:
    """Выбранный профиль и площадки, на которые он действует (`None` — на все)."""

    profile_id: uuid.UUID
    source_ids: tuple[uuid.UUID, ...] | None


def _profiles_condition(profiles: list[ProfileScope], mode: str, strict: bool = False):
    """Условие по выбранным профилям с учётом их площадок.

    Профиль сужает только закупки своих площадок. Закупка с площадки, к которой не привязан
    ни один выбранный профиль, при «общих по умолчанию» не трогается — иначе общий профиль,
    привязанный к Тендерплану, опустошал бы Госплан. При явном выборе (`strict`) она
    скрывается: созвон 29.10.2026 — личный профиль «Счетчики газа», привязанный к Тендерплану,
    в «Стандартных ресурсах» показывал все 5 524 закупки (обувь, лекарства), и человек видел
    «фильтр не работает». Выбрал профиль — видишь только то, что он отобрал.
    Несколько профилей на одной площадке комбинируются: `any` — достаточно любого из
    применимых, `all` — нужны все применимые.
    """

    from app.models.relevance_profile import RelevanceProfileMatch

    applies = []
    matched = []
    for scope in profiles:
        applies.append(
            true() if scope.source_ids is None else Tender.source_id.in_(list(scope.source_ids))
        )
        matched.append(
            Tender.id.in_(
                select(RelevanceProfileMatch.tender_id).where(
                    RelevanceProfileMatch.profile_id == scope.profile_id
                )
            )
        )
    if mode == "all":
        condition = and_(*(or_(~a, m) for a, m in zip(applies, matched)))
        return and_(or_(*applies), condition) if strict else condition
    matched_any = [and_(a, m) for a, m in zip(applies, matched)]
    if strict:
        return or_(*matched_any)
    untouched = and_(*(~a for a in applies))
    return or_(untouched, *matched_any)


def search_word_condition(word: str):
    """Условие «слово есть в закупке» для строки поиска — по полям блока «Основное» карточки.

    22.10.2026 — наименование, заказчик, номер площадки. 01.12.2026 — номер ЕИС: у закупок с
    коммерческих площадок `external_id` свой (RAD…, COM…, SBR…), а менеджер ищет по номеру из
    Bitrix24 (32616501618 не находился, хотя запись была). Тогда же, по просьбе пользователя,
    остальное, что видно в карточке и по чему ищут: ИНН заказчика, организатор, способ закупки
    (223-ФЗ, «запрос котировок»), ОКПД2, регионы заказчика и поставки, площадка. Документация и
    разделы «Дополнительно» сюда не входят — по ним поиск нашёл бы почти всё.

    Регион и площадка были веткой `IN (подзапрос)` (коррелированный подзапрос на каждую
    закупку шёл в 3,5 раза дольше); с 09.12.2026 их названия — в общей хранимой строке."""

    # 09.12.2026, раздел 175: все поля, включая названия регионов и площадки, — в хранимой
    # строке `tenders.search_text` под триграммным индексом. Раньше регион и площадка были
    # отдельными ветками OR с подзапросами, и Postgres перебирал всю таблицу (4–5 с на 215 тыс.).
    return Tender.search_text.ilike(f"%{word}%")


def _search_text_expression(model=Tender):
    """Строка поиска, вычисленная выражением, — то же, что пишет триггер
    `tenders_derived_keys` в `tenders.search_text`; для сверки в тестах."""

    from app.models.region import Region

    def region_name(code):
        return select(Region.name).where(Region.code == code).scalar_subquery()

    return _folded(
        func.concat_ws(
            " ",
            model.title,
            model.customer_name,
            model.customer_inn,
            model.organizer_name,
            model.procurement_method,
            model.external_id,
            model.registry_number,
            model.okpd2_code,
            region_name(model.region_organizer_code),
            region_name(model.region_delivery_code),
            select(Source.name).where(Source.id == model.source_id).scalar_subquery(),
        )
    )


def _build_conditions(filters: TenderFilters) -> list:
    conditions = []

    if filters.search:
        # Е и Ё не различаются (14.10.2026): пользователь пишет «счетчик», а в наименовании
        # «счётчик» (или наоборот) — и закупка не находилась. Обе стороны приводятся к «е».
        # Каждое слово — в любом поле блока «Основное» карточки (`search_word_condition`).
        for word in search_words(filters.search):
            conditions.append(search_word_condition(word))
    if filters.customer:
        # Слова — в названии заказчика, форма и кавычки не мешают (как в общем поиске).
        customer_haystack = _folded(func.coalesce(Tender.customer_name, ""))
        for word in search_words(filters.customer):
            conditions.append(customer_haystack.ilike(f"%{word}%"))
    if filters.source_keys and filters.feed == FEED_ALL:
        conditions.append(_found_in_sources_condition(filters.source_keys))
    elif filters.source_keys:
        conditions.append(
            Tender.source_id.in_(select(Source.id).where(Source.key.in_(filters.source_keys)))
        )
    if filters.publish_date_from:
        conditions.append(Tender.publish_date >= filters.publish_date_from)
    if filters.publish_date_to:
        conditions.append(Tender.publish_date <= filters.publish_date_to)
    # Границы суток — по Москве, как у «минуток» и в карточке (17.12.2026): по UTC закупка со
    # сроком «20.12 в 01:00» (это 19.12 в UTC) не находилась фильтром «срок подачи с 20.12» и
    # попадала в «по 19.12».
    if filters.deadline_from:
        conditions.append(
            Tender.application_end >= datetime.combine(filters.deadline_from, time.min, tzinfo=_MSK)
        )
    if filters.deadline_to:
        conditions.append(
            Tender.application_end <= datetime.combine(filters.deadline_to, time.max, tzinfo=_MSK)
        )
    if filters.price_min is not None:
        conditions.append(Tender.price >= filters.price_min)
    if filters.price_max is not None:
        conditions.append(Tender.price <= filters.price_max)
    if filters.only_profile_relevant:
        # `None` («фильтр ещё не применялся») пропускаем наравне с прошедшими: тендеры,
        # собранные до появления профиля, не проверялись, и скрывать их как
        # нерелевантные значило бы соврать.
        conditions.append(
            Tender.passed_relevance_filter.is_(None)
            | Tender.passed_relevance_filter.is_(True)
        )
        # Второй слой того же отбора — модель (раздел 5.4 ТЗ). Ключевые слова слепы:
        # «счетчик*» пропускает счётчики банкнот и посетителей, и без этого условия всё,
        # что модель уже признала чужим, продолжало висеть в списке «по профилю». Прячется
        # только явное «нет»; непроверенное (NULL) остаётся — это «не смотрели», а не
        # «не подходит».
        conditions.append(Tender.ai_relevant.is_not(False))
    if filters.hide_ai_rejected:
        conditions.append(Tender.ai_relevant.is_not(False))
    if filters.only_ai_selected:
        conditions.append(Tender.ai_relevant.is_(True))
    if filters.marked == "relevant":
        conditions.append(Tender.relevance_status == RelevanceStatus.CONFIRMED.value)
    elif filters.marked == "rejected":
        conditions.append(Tender.relevance_status == RelevanceStatus.REJECTED.value)
    elif filters.marked == "finished":
        # «Завершённые» (01.12.2026, раздел 148): закончившиеся закупки с победителем. Не
        # отметка человека, как два соседних раздела, а состояние закупки — поэтому профили
        # и модель продолжают действовать (иначе тысячи чужих завершённых закупок).
        from app.services.tender_winner_service import finished_condition

        conditions.append(finished_condition())
    if filters.analyzed:
        conditions.append(analyzed_condition())
    if filters.same_day_deadline:
        conditions.append(
            cast(func.timezone("Europe/Moscow", Tender.application_end), Date)
            == Tender.publish_date
        )
    if filters.hide_expired:
        # «Истёкший» — это не только просроченная дата. Площадки массово отдают закупки без
        # срока подачи вообще (у ЕИС таких больше половины), и почти все они уже завершены:
        # проверка одной только даты пропускала их в выдачу, и при включённой галочке в
        # списке всё равно висели «Завершено». Поэтому скрываем и по дате, и по статусу —
        # подать заявку нельзя ни туда, ни туда. Тендеры без даты и без финального статуса
        # остаются: это неизвестность, а не заведомо закрытая закупка.
        conditions.append(
            Tender.application_end.is_(None) | (Tender.application_end >= func.now())
        )
        conditions.append(
            Tender.status.is_(None)
            | Tender.status.notin_([TenderStatus.COMPLETED.value, TenderStatus.CANCELLED.value])
        )
    if filters.region_codes:
        # Регион заказчика ИЛИ регион поставки: пользователь ищет «закупки, связанные с
        # регионом», а не конкретную роль региона в карточке (раздел 5.6 ТЗ).
        conditions.append(
            Tender.region_organizer_code.in_(filters.region_codes)
            | Tender.region_delivery_code.in_(filters.region_codes)
        )
    if filters.federal_district_codes:
        conditions.append(Tender.federal_district_code.in_(filters.federal_district_codes))
    if filters.tender_types:
        conditions.append(Tender.tender_type.in_(filters.tender_types))
    if filters.meter_kinds:
        conditions.append(Tender.meter_kinds.overlap(filters.meter_kinds))
    if filters.statuses:
        # Статус на сегодня (раздел 223): «Сбор заявок» после срока подачи — уже «Оценка».
        conditions.append(Tender.shown_status.in_(filters.statuses))
    if filters.relevance_statuses:
        conditions.append(Tender.relevance_status.in_(filters.relevance_statuses))
    if filters.stages:
        conditions.append(Tender.stage.in_(filters.stages))
    if filters.assignee_ids:
        conditions.append(Tender.assignee_id.in_(filters.assignee_ids))
    if filters.bookmarked_by_user_id is not None:
        from app.models.tender_bookmark import TenderBookmark

        conditions.append(
            Tender.id.in_(
                select(TenderBookmark.tender_id).where(
                    TenderBookmark.user_id == filters.bookmarked_by_user_id
                )
            )
        )
    if filters.tag_ids:
        from app.models.tender_tag import TenderTagLink

        conditions.append(
            Tender.id.in_(
                select(TenderTagLink.tender_id).where(TenderTagLink.tag_id.in_(filters.tag_ids))
            )
        )
    if filters.okpd2_prefixes:
        # Именно префикс, а не точное совпадение: ОКПД2 иерархичен, и «26.51» должно
        # находить в том числе 26.51.63.130 (Приложение F ТЗ).
        conditions.append(
            or_(
                *(
                    Tender.okpd2_code.startswith(prefix, autoescape=True)
                    for prefix in filters.okpd2_prefixes
                )
            )
        )
    if filters.relevance_profiles:
        conditions.append(
            _profiles_condition(
                filters.relevance_profiles,
                filters.relevance_profiles_mode,
                filters.relevance_profiles_strict,
            )
        )
    if filters.win_percentage_min is not None or filters.win_percentage_max is not None:
        percentage = mirtek_win_percentage_subquery()
        if filters.win_percentage_min is not None:
            conditions.append(percentage >= filters.win_percentage_min)
        if filters.win_percentage_max is not None:
            conditions.append(percentage <= filters.win_percentage_max)
    if filters.ai_score_min is not None or filters.ai_score_max is not None:
        ai_score = ai_score_subquery()
        if filters.ai_score_min is not None:
            conditions.append(ai_score >= filters.ai_score_min)
        if filters.ai_score_max is not None:
            conditions.append(ai_score <= filters.ai_score_max)

    # Канал — последним: в «Всех» представитель закупки выбирается среди записей, которые
    # отвечают остальным условиям (`_all_feeds_representatives`).
    feed_condition = feed_condition_for(filters.feed, and_(*conditions) if conditions else None)
    if feed_condition is not None:
        conditions.append(feed_condition)
    return conditions


def apply_tender_filters(query, filters: TenderFilters | None):
    """Накладывает фильтры раздела 5.6 ТЗ на произвольный запрос по `Tender`.

    Вынесено из `list_tenders`, чтобы аналитика и выгрузка в Excel считались ровно по тому
    же набору записей, что видит пользователь в списке: иначе цифры на дашборде и строки в
    отчёте расходились бы с выдачей, и объяснить это расхождение было бы нечем.
    """

    conditions = _build_conditions(filters or TenderFilters())
    return query.where(and_(*conditions)) if conditions else query


def count_tenders(db: Session, *, filters: TenderFilters | None = None) -> int:
    """Сколько записей отвечает фильтрам — для пагинации (раздел 5.6 ТЗ)."""

    query = select(func.count()).select_from(Tender)
    conditions = _build_conditions(filters or TenderFilters())
    if conditions:
        query = query.where(and_(*conditions))
    return db.scalar(query) or 0


def count_tenders_by_stage(db: Session, *, filters: TenderFilters | None = None) -> dict[str, int]:
    """Разбивка по этапам пайплайна — счётчики колонок Kanban (раздел 5.6 ТЗ, 03.09.2026).

    Отдельно от `count_tenders_by_status`: доска перешла на `stage`, а разбивка по `status`
    осталась нужна фильтрам и бейджам («идёт приём заявок» / «завершена»).
    """

    query = select(Tender.stage, func.count()).select_from(Tender).group_by(Tender.stage)
    conditions = _build_conditions(filters or TenderFilters())
    if conditions:
        query = query.where(and_(*conditions))
    return {(stage or UNCLASSIFIED): count for stage, count in db.execute(query).all()}


def count_tenders_by_status(db: Session, *, filters: TenderFilters | None = None) -> dict[str, int]:
    """Разбивка отобранных тендеров по статусам — по ВСЕЙ выборке, а не по текущей странице.

    Колонки Kanban раньше считали то, что пришло в ответе, то есть максимум `limit` записей.
    При выдаче в сотни тендеров это давало заведомо ложные цифры: сумма по колонкам всегда
    равнялась размеру страницы, и любое изменение сортировки перекидывало десятки закупок
    из колонки в колонку, хотя выборка не менялась. Считаем отдельным агрегатом с теми же
    условиями, что и `count_tenders`.

    Тендеры без статуса собираются под ключом `unclassified` — тем же, которым интерфейс
    называет колонку «Без статуса».
    """

    query = select(Tender.shown_status, func.count()).select_from(Tender).group_by(Tender.shown_status)
    conditions = _build_conditions(filters or TenderFilters())
    if conditions:
        query = query.where(and_(*conditions))
    return {(status or UNCLASSIFIED): count for status, count in db.execute(query).all()}


def _ordering(sort_by: str, descending: bool):
    """Выражение сортировки списка. Вынесено из `list_tenders`, чтобы колонки Kanban
    упорядочивались ровно так же, как строки таблицы, — иначе один и тот же тендер стоял бы
    в списке и на доске на разных местах."""

    if sort_by == "win_percentage":
        sort_column = mirtek_win_percentage_subquery()
    elif sort_by == "result_date":
        from app.services.tender_winner_service import result_date_expression

        sort_column = result_date_expression()
    elif sort_by == "ai_score":
        sort_column = ai_score_subquery()
    else:
        sort_column = _SORTABLE_COLUMNS.get(sort_by, _SORTABLE_COLUMNS[DEFAULT_SORT])

    # Пустые значения — всегда в конце, в обоих направлениях: тендеры без даты окончания
    # или без рассчитанного процента не должны занимать первые экраны выдачи.
    ordering = sort_column.desc() if descending else sort_column.asc()
    return ordering.nullslast()


def _ordering_keys(sort_by: str, descending: bool):
    """Ключи сортировки списка.

    При сортировке по умолчанию подобранные моделью закупки идут первыми: список читают
    сверху, и то, что ИИ признал нашим, должно попадаться на глаза раньше остального
    (`NULLS LAST` — непроверенные ниже отклонённых не опускаем, они просто после
    подобранных). Как только человек выбрал столбец сам, это правило снимается: он попросил
    конкретный порядок, и подмешивать в него свой — значит спорить с пользователем.
    """

    keys = []
    if sort_by == DEFAULT_SORT:
        keys.append(Tender.ai_relevant.desc().nullslast())
    if sort_by == "result_date":
        # «Завершённые» (01.12.2026): закупки с известным победителем — первыми, раздел ради них.
        from app.services.tender_winner_service import has_winner_expression

        keys.append(has_winner_expression().desc())
    keys.append(_ordering(sort_by, descending))
    keys.append(Tender.created_at.desc())
    # Последний ключ — `id` (09.12.2026, раздел 175): записи с одинаковыми датой и временем
    # создания (пачка сбора) шли в случайном порядке — от запроса к запросу по-разному, и при
    # листании страниц одна закупка могла попасть на две страницы, а соседняя — ни на одну.
    keys.append(Tender.id)
    return keys


def list_tenders(
    db: Session,
    *,
    limit: int = 200,
    offset: int = 0,
    sort_by: str = DEFAULT_SORT,
    descending: bool = True,
    filters: TenderFilters | None = None,
) -> list[Tender]:
    query = select(Tender)
    conditions = _build_conditions(filters or TenderFilters())
    if conditions:
        query = query.where(and_(*conditions))

    query = query.order_by(*_ordering_keys(sort_by, descending))
    query = query.limit(limit).offset(offset)
    return list(db.scalars(query))



def list_board_columns(
    db: Session,
    *,
    per_column: int = 20,
    sort_by: str = DEFAULT_SORT,
    descending: bool = True,
    filters: TenderFilters | None = None,
) -> dict[str, list[Tender]]:
    """Верхние `per_column` тендеров ОТДЕЛЬНО в каждой колонке Kanban.

    Доска не может набираться обычной страницей списка: страница режет выдачу сквозным
    срезом по одной сортировке, и колонки достаются ей как придётся. На реальных данных это
    выглядело как пропажа тендеров — при сортировке по сроку подачи по возрастанию первые
    полсотни записей оказывались закупками 2010-2015 годов со статусом «Завершено», доска
    показывала одну заполненную колонку из пяти, а «Сбор заявок» уезжал на шестидесятую
    страницу. Причём включение фильтра «скрывать закрытые» тендеры в колонке возвращало —
    ровно наоборот тому, чего ждёшь от фильтра.

    Поэтому здесь оконная функция: нумеруем строки внутри каждой колонки и берём начало
    каждой группы. Один запрос вместо пяти, порядок внутри колонки — тот же, что в списке.

    **С 03.09.2026 колонки — это этапы (`stage`), а не статусы закупки на площадке**
    (раздел 5.6 ТЗ). Доска показывает наш пайплайн: «новая → на проверке → заявка
    подана → выиграли/проиграли/отклонили». `status` при этом никуда не делся — он остался
    фильтром и бейджем карточки, потому что отвечает на другой вопрос.
    """

    ordering = _ordering(sort_by, descending)
    row_number = (
        func.row_number()
        .over(partition_by=Tender.stage, order_by=(ordering, Tender.created_at.desc()))
        .label("row_number")
    )

    numbered = select(Tender.id.label("id"), row_number)
    conditions = _build_conditions(filters or TenderFilters())
    if conditions:
        numbered = numbered.where(and_(*conditions))
    numbered = numbered.subquery()

    query = (
        select(Tender)
        .join(numbered, Tender.id == numbered.c.id)
        .where(numbered.c.row_number <= per_column)
        .order_by(ordering, Tender.created_at.desc())
    )

    columns: dict[str, list[Tender]] = {}
    for tender in db.scalars(query):
        columns.setdefault(tender.stage or UNCLASSIFIED, []).append(tender)
    return columns


def get_tender_stats(db: Session, feed: str | None = None) -> dict:
    condition = feed_condition_for(feed)
    conditions = [condition] if condition is not None else []
    total = db.scalar(select(func.count()).select_from(Tender).where(*conditions)) or 0
    rows = db.execute(
        select(Tender.shown_status, func.count()).where(*conditions).group_by(Tender.shown_status)
    ).all()
    by_status = {(status or "unknown"): count for status, count in rows}
    return {"total": total, "by_status": by_status}


# --- воронка отбора ---------------------------------------------------------------------------


def _profile_applies(scope: ProfileScope):
    return true() if scope.source_ids is None else Tender.source_id.in_(list(scope.source_ids))


def _profile_matched(scope: ProfileScope):
    from app.models.relevance_profile import RelevanceProfileMatch

    return Tender.id.in_(
        select(RelevanceProfileMatch.tender_id).where(
            RelevanceProfileMatch.profile_id == scope.profile_id
        )
    )


# «Собрано» воронки по отпечатку данных (17.12.2026, раздел 224). Склейка канала «Все» по всей таблице —
# 1,0–1,3 с на копии боевой базы (153 тыс. закупок), и воронка считала её на каждом открытии списка, хотя
# число меняется только с новыми и изменёнными закупками. Ключ — канал и выбранные профили; значение —
# отпечаток и строка счётчиков. Размер ограничен: личные профили дают новые сочетания.
_COLLECTED_CACHE: dict[tuple, tuple[tuple, tuple]] = {}
_COLLECTED_CACHE_LIMIT = 256


def _collected_fingerprint(db: Session, scopes: list[ProfileScope]) -> tuple:
    """Всё, от чего зависят «Собрано» и счётчики профилей. Закупки — число строк, время последней правки
    и счётчики вставок/правок/удалений таблицы из статистики Postgres вместе с текущей транзакцией:
    `updated_at` — это `now()` начала транзакции, и долгий опрос мог записать правку «в прошлое»
    относительно уже снятого отпечатка; счётчики растут при любой правке, в том числе голым SQL.
    Профили — версии правил: полностью совпадения пересчитываются только при их смене, иначе — по правкам
    закупок. ~35 мс против секунды склейки."""

    from sqlalchemy import text

    from app.models.relevance_profile import RelevanceProfile

    count, last = db.execute(select(func.count(), func.max(Tender.updated_at)).select_from(Tender)).one()
    changes = db.execute(
        text(
            "SELECT coalesce((SELECT n_tup_ins + n_tup_upd + n_tup_del FROM pg_stat_user_tables"
            " WHERE relid = 'tenders'::regclass), 0)"
            " + coalesce((SELECT n_tup_ins + n_tup_upd + n_tup_del FROM pg_stat_xact_user_tables"
            " WHERE relid = 'tenders'::regclass), 0)"
        )
    ).scalar()
    ids = [scope.profile_id for scope in scopes]
    versions = (
        tuple(sorted(db.execute(select(RelevanceProfile.id, RelevanceProfile.rules_version).where(RelevanceProfile.id.in_(ids))).all()))
        if ids
        else ()
    )
    return count, last, changes, versions


def _collected_row(db: Session, base: TenderFilters, scopes: list[ProfileScope], query) -> tuple:
    if base.bookmarked_by_user_id is not None:
        # «Избранное» зависит и от закладок — маленький набор, считается быстро и без запоминания.
        return tuple(db.execute(query).one())
    key = (base.feed, tuple(scopes))
    fingerprint = _collected_fingerprint(db, scopes)
    cached = _COLLECTED_CACHE.get(key)
    if cached is not None and cached[0] == fingerprint:
        return cached[1]
    row = tuple(db.execute(query).one())
    if len(_COLLECTED_CACHE) >= _COLLECTED_CACHE_LIMIT:
        _COLLECTED_CACHE.clear()
    _COLLECTED_CACHE[key] = (fingerprint, row)
    return row


def selection_funnel(db: Session, filters: TenderFilters) -> dict:
    """Путь закупок от сбора до списка — с числом на каждом слое (05.10.2026).

    Отвечает на вопрос «почему я вижу это и не вижу того»: сколько собрано в канале, сколько
    прошло выбранные профили (и сколько отобрал каждый), сколько скрыла модель и сколько
    отрезали остальные фильтры. Слои — в том же порядке, в каком их применяет список, поэтому
    последнее число совпадает с итогом списка.
    """

    from dataclasses import replace

    base = TenderFilters(feed=filters.feed, bookmarked_by_user_id=filters.bookmarked_by_user_id)
    profiles_layer = replace(
        base,
        relevance_profiles=filters.relevance_profiles,
        relevance_profiles_mode=filters.relevance_profiles_mode,
        relevance_profiles_strict=filters.relevance_profiles_strict,
    )

    # «Собрано», охват и отбор каждого профиля, «не тронуто профилями» — один проход по
    # собранному (09.12.2026, раздел 175): условия профиля накладываются поверх того же
    # набора, поэтому всё это — счётчики с FILTER одного запроса. Раньше было по два запроса
    # на профиль, и каждый заново склеивал канал «Все»: 9 общих профилей — 20 проходов.
    scopes = list(filters.relevance_profiles)
    checks_untouched = bool(scopes) and any(s.source_ids is not None for s in scopes)
    counters = [func.count()]
    for scope in scopes:
        counters.append(func.count().filter(_profile_applies(scope)))
        counters.append(func.count().filter(and_(_profile_applies(scope), _profile_matched(scope))))
    if checks_untouched:
        counters.append(func.count().filter(and_(*(~_profile_applies(s) for s in scopes))))
    query = select(*counters).select_from(Tender)
    base_conditions = _build_conditions(base)
    if base_conditions:
        query = query.where(and_(*base_conditions))
    row = _collected_row(db, base, scopes, query)
    collected = row[0]
    per_profile = [
        {"profile_id": scope.profile_id, "in_scope": row[1 + 2 * i], "matched": row[2 + 2 * i]}
        for i, scope in enumerate(scopes)
    ]
    untouched = row[-1] if checks_untouched else 0

    after_profiles = count_tenders(db, filters=profiles_layer) if scopes else collected

    ai_layer = replace(profiles_layer, hide_ai_rejected=filters.hide_ai_rejected)
    after_ai = count_tenders(db, filters=ai_layer) if filters.hide_ai_rejected else after_profiles
    shown = count_tenders(db, filters=filters)
    # Сколько из прошедших все слои убрала галочка «Скрывать закрытые» (08.12.2026): закупка
    # 32616666160 с профилем «с 01.01.2026» «не нашлась», хотя была в базе и в Excel — срок
    # подачи истёк 04.12, и список её прятал. Без числа это выглядело как сломанный фильтр.
    # Без других фильтров список «без галочки» — ровно слой модели: тот же подсчёт второй раз не нужен
    # (17.12.2026, раздел 224; 0,4 с на копии боевой базы).
    unexpired = replace(filters, hide_expired=False)
    if not filters.hide_expired:
        closed_hidden = 0
    elif unexpired == ai_layer:
        closed_hidden = after_ai - shown
    else:
        closed_hidden = count_tenders(db, filters=unexpired) - shown
    # Новые за сутки (09.12.2026): зелёная стрелка у числа закупок в шапке «Тендеров» —
    # сколько из списка появилось в системе за последние 24 часа. Считаем среди показанных:
    # новая закупка, спрятанная фильтрами, человеку не «новая», он её не увидит.
    new_query = select(func.count()).select_from(Tender).where(
        Tender.created_at >= datetime.now(timezone.utc) - timedelta(hours=24)
    )
    shown_conditions = _build_conditions(filters)
    if shown_conditions:
        new_query = new_query.where(and_(*shown_conditions))
    new_recent = db.scalar(new_query) or 0
    return {
        "collected": collected,
        "new_recent": new_recent,
        "after_profiles": after_profiles,
        "profiles": per_profile,
        "untouched_by_profiles": untouched,
        # Явный выбор: закупки площадок без выбранных профилей скрыты, а не пропущены.
        "untouched_hidden": filters.relevance_profiles_strict,
        "profiles_mode": filters.relevance_profiles_mode,
        "ai_enabled": filters.hide_ai_rejected,
        "after_ai": after_ai,
        "shown": shown,
        "closed_hidden": closed_hidden,
    }
