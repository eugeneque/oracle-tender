"""Раздел «Завершённые»: завершённые закупки и их победители (01.12.2026, раздел 148).

Пользователь: «Сова должна отслеживать законченные тендеры и показывать, кто в них победил» —
отдельным списком рядом с «Релевантными» и «Неактуальными».

Откуда победитель — по убыванию надёжности:

1. **Договор в реестре ЕИС** — поставщик, ИНН и цена договора. Это факт: с ним подписали.
   С 16.12.2026 (раздел 199) — из открытых данных ЕИС через Госплан (`GosplanAdapter.
   winner_contract`): страницы реестра договоров закрыты проверкой браузера (раздел 195). Сайт
   ЕИС (`eis_registries.fetch_winner_contract`: 44-ФЗ — по номеру закупки, 223-ФЗ — по номерам
   договоров из карточки) спрашивается, только если Госплан не ответил. Если договоры уже
   забирал мониторинг (`tender_eis_registry.contracts`), второй раз не спрашиваем.
2. **Итоговый протокол** — победитель лота из разбора протоколов (`protocol_results_service`,
   раздел 96). Он появляется раньше договора, но договор с победителем могут и не заключить,
   поэтому после него проверка продолжается, пока не найдётся договор.

Модель здесь не вызывается: разбор протоколов — отдельный платный шаг, у которого свои
запуски; здесь берётся только то, что он уже извлёк.

Что проверяет планировщик (`run`): основные записи групп (`tender_twins`) с номером ЕИС, которые
прошли отбор (профиль и модель) или которых коснулся человек, у которых закупка завершена
(статус площадки) или срок подачи прошёл больше `AFTER_DEADLINE` назад. Без договора — повтор
с нарастающим интервалом (`_next_check`), через `GIVE_UP_AFTER` после срока подачи — перестаём:
договор по 44-ФЗ заключают в пределах месяца, по 223-ФЗ — обычно в пределах двух.

Найденный договор переводит закупку в «Завершено» (статус площадки устаревает: записи
собранных когда-то закупок площадки не переопрашивают).

Договор без поставщика (19.12.2026, раздел 231): у 223-ФЗ в открытых данных ЕИС поставщика нет,
и до 19.12 такой договор отбрасывался — по сделке 2092 СОВА «не нашла» договор, заключённый
16.12. Теперь договор записывается всегда (номер, дата, цена, состояние, срок исполнения), а
наименование победителя берётся из итогового протокола (`winner_source`). Новый договор уходит
в Bitrix24 событием `CONTRACT_CONCLUDED` сразу (`_announce`), если о нём не сообщит наблюдение.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from loguru import logger
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.models.tender import Tender, TenderStatus
from app.models.tender_winner import TenderWinner, WinnerSource

AFTER_DEADLINE = timedelta(days=3)
GIVE_UP_AFTER = timedelta(days=120)
DEFAULT_LIMIT = 40

SOURCE_LABELS = {
    WinnerSource.CONTRACT: "договор в реестре ЕИС",
    WinnerSource.PROTOCOL: "итоговый протокол",
}


# --- отбор ------------------------------------------------------------------------------------


def _group_key():
    """Запись, у которой хранится итог закупки: основная запись группы (`tender_twins`)."""

    return func.coalesce(Tender.analysis_tender_id, Tender.id)


def finished_condition():
    """Условие раздела «Завершённые»: площадка показывает «Завершено» или победитель уже
    известен (договор заключён, а статус записи с площадки так и остался «Оценка»)."""

    return or_(
        Tender.status == TenderStatus.COMPLETED.value,
        _group_key().in_(select(TenderWinner.tender_id).where(_result_known())),
    )


def _result_known():
    """Итог известен: победитель или договор (у 223-ФЗ договор в открытых данных ЕИС — без
    поставщика, 19.12.2026, раздел 231)."""

    return or_(TenderWinner.winner_name.is_not(None), TenderWinner.contract_number.is_not(None))


FINISHED_LOCK_MESSAGE = (
    "Закупка завершена — повторный разбор недоступен. Прошлый разбор, если он был, "
    "по-прежнему виден в карточке."
)


def is_finished(db: Session, tender: Tender) -> bool:
    """Закупка закончилась: «Завершено» у записи или её основной, либо известен победитель.
    Такие закупки повторно не разбираются (01.12.2026): разбор нужен для решения об участии,
    а участвовать уже не в чем — модель потратила бы токены на историю."""

    from app.services import tender_twins

    subject = tender_twins.subject(db, tender)
    if TenderStatus.COMPLETED.value in (tender.status, subject.status):
        return True
    row = db.get(TenderWinner, subject.id)
    return row is not None and (row.winner_name is not None or row.contract_number is not None)


def has_winner_expression():
    """Победитель закупки известен — для сортировки раздела «Завершённые»."""

    return (
        select(TenderWinner.tender_id)
        .where(TenderWinner.tender_id == _group_key(), TenderWinner.winner_name.is_not(None))
        .exists()
    )


def result_date_expression():
    """Дата итога закупки для сортировки «Завершённых» (01.12.2026): заключение договора или
    дата итогового протокола; без них — окончание подачи, затем дата размещения. Раньше раздел
    шёл по дате размещения, и закупки, закончившиеся вчера, терялись среди размещённых давно."""

    from sqlalchemy import Date, cast

    concluded = (
        select(TenderWinner.concluded_on)
        .where(TenderWinner.tender_id == _group_key())
        .correlate(Tender)
        .scalar_subquery()
    )
    return func.coalesce(concluded, cast(Tender.application_end, Date), Tender.publish_date)


_EIS_NUMBER_SQL = func.length(
    func.regexp_replace(func.coalesce(Tender.registry_number, Tender.external_id, ""), r"\D", "", "g")
)


def _eis_number(tender: Tender) -> str | None:
    digits = re.sub(r"\D", "", tender.registry_number or tender.external_id or "")
    return digits if len(digits) in (11, 19) else None


def _card_has_contract():
    """Во вкладке «Сведения о договорах» карточки ЕИС уже есть договор (223-ФЗ): победитель
    почти наверняка найдётся — такие закупки проверяются первыми."""

    from app.models.tender_card import TenderCard

    return (
        select(TenderCard.tender_id)
        .where(
            TenderCard.tender_id == Tender.id,
            func.jsonb_array_length(
                func.coalesce(TenderCard.payload["tables"]["contracts"]["rows"], func.jsonb("[]"))
            )
            > 0,
        )
        .exists()
    )


def candidates(db: Session, *, limit: int, now: datetime | None = None) -> list[Tender]:
    """Закупки, которым пора проверить итог.

    Порядок (исправлено 01.12.2026 — за первый день не нашлось ни одного победителя):
    сначала ни разу не проверенные; среди них — с договором в карточке ЕИС, потом со статусом
    «Завершено», потом остальные с прошедшим сроком подачи; внутри — свежие первыми. Раньше
    первыми шли закупки, у которых срок подачи истёк три дня назад: договор по ним ещё не
    заключён, и проход за проходом тратился впустую.

    Возраст: завершённые закупки проверяются хоть раз в любом возрасте — раньше закупки
    старше `GIVE_UP_AFTER` в проверку не попадали вовсе, а это 681 из 809 закупок с уже
    заключённым договором на локальной базе. Повторы без договора — только в пределах
    `GIVE_UP_AFTER` (см. `check`)."""

    now = now or datetime.now(timezone.utc)
    winner = TenderWinner.__table__
    never_checked = winner.c.tender_id.is_(None)
    deadline_passed = and_(
        Tender.application_end.is_not(None),
        Tender.application_end < now - AFTER_DEADLINE,
    )
    completed = Tender.status == TenderStatus.COMPLETED.value
    has_contract = _card_has_contract()
    # Старые закупки без договора — только первая проверка: повторять их незачем.
    young = or_(Tender.application_end.is_(None), Tender.application_end > now - GIVE_UP_AFTER)
    # Чужие для нас закупки (счётчики банкнот) ЕИС опрашивать незачем: только прошедшие
    # отбор профилями и не отвергнутые моделью, либо те, где человек уже что-то решил.
    interesting = or_(
        and_(Tender.passed_relevance_filter.is_(True), Tender.ai_relevant.is_not(False)),
        Tender.ai_relevant.is_(True),
        Tender.stage != "ai_selected",
    )
    priority = case((has_contract, 0), (completed, 1), else_=2)
    query = (
        select(Tender)
        .outerjoin(winner, winner.c.tender_id == Tender.id)
        .where(
            or_(Tender.analysis_tender_id.is_(None), Tender.analysis_tender_id == Tender.id),
            _EIS_NUMBER_SQL.in_((11, 19)),
            Tender.status.is_distinct_from(TenderStatus.CANCELLED.value),
            or_(deadline_passed, completed, has_contract),
            interesting,
            or_(
                never_checked,
                and_(winner.c.next_check_at <= now, or_(young, winner.c.last_error.is_not(None))),
            ),
        )
        .order_by(
            winner.c.checked_at.asc().nulls_first(),
            priority,
            Tender.application_end.desc().nulls_last(),
        )
        .limit(limit)
    )
    return list(db.scalars(query))


# --- источники --------------------------------------------------------------------------------


def _money(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def _parse_date(value: Any) -> date | None:
    match = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", str(value or ""))
    if not match:
        return None
    try:
        return date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
    except ValueError:
        return None


def _from_contract(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Договор в виде строки `tender_winners`. Поставщика может не быть (223-ФЗ в открытых
    данных ЕИС, раздел 231): тогда победитель пуст, а договор — номер, дата, цена, состояние —
    всё равно записывается; наименование дополнит итоговый протокол (`_with_protocol_winner`)."""

    number = (entry.get("number") or "").strip()
    supplier = (entry.get("supplier") or "").strip()
    if not number and not supplier:
        return None
    inn = re.sub(r"\D", "", entry.get("supplier_inn") or "")
    price = _money(entry.get("price"))
    return {
        "winner_name": supplier[:2000] or None,
        "winner_inn": inn if supplier and len(inn) in (10, 12) else None,
        "winner_price": price if supplier else None,
        "winner_source": WinnerSource.CONTRACT if supplier else None,
        "source": WinnerSource.CONTRACT,
        "contract_number": number[:30] or None,
        "contract_price": price,
        "contract_status": (entry.get("contract_status") or None) and entry["contract_status"][:60],
        "execution_end": _parse_date(entry.get("execution_end")),
        "concluded_on": _parse_date(entry.get("concluded")),
        "source_url": entry.get("url"),
    }


def _with_protocol_winner(db: Session, subject: Tender, found: dict[str, Any]) -> dict[str, Any]:
    """Договор без поставщика + победитель из итогового протокола: наименование, ИНН и цена
    заявки победителя — из протокола, остальное — из договора."""

    if found.get("winner_name"):
        return found
    protocol = _from_protocols(db, subject)
    if protocol is None:
        return found
    return {
        **found,
        "winner_name": protocol["winner_name"],
        "winner_inn": protocol["winner_inn"],
        "winner_price": protocol["winner_price"],
        "winner_source": WinnerSource.PROTOCOL,
    }


def _cached_contract(db: Session, tender: Tender) -> dict[str, Any] | None:
    """Договор, который уже забрал мониторинг (раздел 115), — без нового обращения к ЕИС."""

    from app.services import eis_registry_service

    without_supplier = None
    for entry in eis_registry_service.get(db, tender)["contracts"]:
        if re.search(r"аннулир", entry.get("status") or "", re.IGNORECASE):
            continue
        found = _from_contract(entry)
        if found and found["winner_name"]:
            return found
        without_supplier = without_supplier or found
    return without_supplier


def open_data_contract(db: Session, number: str) -> dict[str, Any] | None:
    """Договор из открытых данных ЕИС (раздел 199): с поставщиком, если такой есть, иначе без него
    (раздел 231). Исключение — Госплан не ответил; None — договора там нет."""

    from app.adapters.gosplan import GosplanAdapter
    from app.services import protocol_results_service

    return GosplanAdapter.with_stored_key().winner_contract(number, protocol_results_service.our_inns(db))


def _fetched_contract(db: Session, tender: Tender, number: str) -> dict[str, Any] | None:
    """Договор: открытые данные ЕИС, а если Госплан не ответил — сайт ЕИС.

    Ответ Госплана «договора нет» — окончательный на эту проверку: сайт ЕИС закрыт проверкой
    браузера, и его ошибка превращала бы обычное «договор ещё не заключён» в сбой проверки с
    повтором через сутки. Не ответили оба — исключение с обеими причинами."""

    try:
        entry = open_data_contract(db, number)
    except Exception as exc:  # noqa: BLE001 - запасной путь — сайт ЕИС
        logger.info(f"Договор закупки {number} из открытых данных не получен ({exc}) — спрашиваем сайт ЕИС")
        try:
            return _site_contract(db, tender, number)
        except Exception as site_exc:  # noqa: BLE001 - причина — у вызывающего
            raise RuntimeError(f"Госплан: {exc}; сайт ЕИС: {site_exc}") from site_exc
    return _from_contract(entry) if entry else None


def _site_contract(db: Session, tender: Tender, number: str) -> dict[str, Any] | None:
    from app.adapters import eis_registries
    from app.services import eis_registry_service, tender_card_service
    from app.services.bitrix_extra_rows import law_of

    law = law_of(tender)
    known: list[str] = []
    if law == "223":
        # Номера договоров 223-ФЗ есть только в карточке закупки. Карточку забирали при первом
        # открытии — тогда договора ещё не было, поэтому старая карточка перечитывается.
        known = eis_registry_service._known_contracts(db, tender)
        card = tender_card_service.get_card(db, tender)
        stale = card is None or card.fetched_at is None or card.fetched_at < datetime.now(timezone.utc) - timedelta(hours=20)
        if not known and stale:
            tender_card_service.sync_card(db, tender, force=True)
            known = eis_registry_service._known_contracts(db, tender)
        if not known:
            return None
    entry = eis_registries.fetch_winner_contract(number, law, known)
    if entry:
        return _from_contract(entry)
    if law == "44":
        # Запасной путь 44-ФЗ: вкладка «Результаты определения поставщика» извещения
        # (`eis_results`) — если поиск в реестре контрактов по номеру закупки ничего не дал.
        from app.adapters.eis_results import fetch_outcome

        outcome = fetch_outcome(number)
        if outcome.winner_name:
            return {
                "winner_name": outcome.winner_name[:2000],
                "winner_inn": None,
                "winner_price": _money(outcome.contract_value),
                "source": WinnerSource.CONTRACT,
                "contract_number": outcome.contract_registry_number,
                "concluded_on": None,
                "source_url": outcome.source_url,
            }
    return None


def _from_protocols(db: Session, tender: Tender) -> dict[str, Any] | None:
    """Победитель из итоговых протоколов (раздел 96). По нескольким лотам — все победители
    через «;», цена — сумма, если она известна по каждому лоту."""

    from app.services import protocol_results_service

    lots = [lot for lot in protocol_results_service.get_results(db, tender)["lots"] if lot.get("winner")]
    if not lots:
        return None
    names = list(dict.fromkeys(lot["winner"] for lot in lots))
    inns = list(dict.fromkeys(lot.get("winner_inn") for lot in lots if lot.get("winner_inn")))
    prices = [_money(lot.get("winner_price")) for lot in lots]
    return {
        "winner_name": "; ".join(names)[:2000],
        "winner_inn": inns[0] if len(inns) == 1 and len(names) == 1 else None,
        "winner_price": sum(prices, Decimal("0")) if all(p is not None for p in prices) else None,
        "winner_source": WinnerSource.PROTOCOL,
        "source": WinnerSource.PROTOCOL,
        "contract_number": None,
        "concluded_on": _parse_date(lots[0].get("protocol_date")),
        "source_url": None,
    }


# --- запись -----------------------------------------------------------------------------------


def _next_check(attempts: int, now: datetime) -> datetime:
    """Повтор без договора: первые три раза — через сутки, потом раз в три дня, потом раз в
    неделю. Договор заключают не раньше чем через 10 дней после итогов (44-ФЗ)."""

    if attempts <= 3:
        return now + timedelta(days=1)
    if attempts <= 10:
        return now + timedelta(days=3)
    return now + timedelta(days=7)


def _record(db: Session, subject: Tender) -> TenderWinner:
    row = db.get(TenderWinner, subject.id)
    if row is None:
        row = TenderWinner(tender_id=subject.id, attempts=0, is_ours=False)
        db.add(row)
    return row


def _apply(db: Session, subject: Tender, row: TenderWinner, found: dict[str, Any], now: datetime) -> None:
    from app.services import protocol_results_service, tender_twins

    if row.winner_name != found["winner_name"] or row.source != found.get("source", row.source):
        row.found_at = now
    for key, value in found.items():
        setattr(row, key, value)
    ours = protocol_results_service.our_inns(db)
    row.is_ours = bool(found.get("winner_inn") and found["winner_inn"] in ours)
    if found.get("source") == WinnerSource.CONTRACT:
        # Договор заключён — процедура закончена, что бы ни показывал устаревший статус записи.
        for item in {subject, *tender_twins.twins(db, subject)}:
            if item.status != TenderStatus.COMPLETED.value:
                item.status = TenderStatus.COMPLETED.value
                db.add(item)


def check(
    db: Session, tender: Tender, *, fetch: bool = True, now: datetime | None = None, announce: bool = True
) -> TenderWinner | None:
    """Ищет победителя закупки и записывает итог. `fetch=False` — без обращения к ЕИС (после
    разбора протоколов). Сбой ЕИС не роняет вызов: пишется в `last_error`, повтор — позже.
    `announce=False` — о договоре сообщит вызывающий (наблюдение, `enrich_contract_changes`)."""

    from app.services import tender_twins

    now = now or datetime.now(timezone.utc)
    subject = tender_twins.subject(db, tender)
    number = _eis_number(subject) or _eis_number(tender)
    existing = db.get(TenderWinner, subject.id)
    before = _known(existing)
    if existing is not None and existing.source == WinnerSource.CONTRACT and not fetch:
        # Договор уже известен; без поставщика — наименование даёт итоговый протокол.
        if existing.winner_name is None and (protocol := _from_protocols(db, subject)) is not None:
            for key in ("winner_name", "winner_inn", "winner_price", "winner_source"):
                setattr(existing, key, protocol[key])
            existing.found_at = now
            db.commit()
            if announce:
                _announce(db, subject, existing, before)
        return existing

    found = _cached_contract(db, subject)
    error = None
    if found is None and fetch and number:
        try:
            found = _fetched_contract(db, subject, number)
        except Exception as exc:  # noqa: BLE001 - недоступность ЕИС — повтор в следующий раз
            logger.warning(f"Победитель закупки {number} не получен: {exc}")
            error = str(exc)[:1000]
    if found is not None and found["source"] == WinnerSource.CONTRACT:
        found = _with_protocol_winner(db, subject, found)
    if found is None:
        found = _from_protocols(db, subject)
        if found is not None and existing is not None and existing.contract_number:
            # Договор уже известен (а Госплан на этот раз не ответил) — протокол его не стирает,
            # а лишь называет победителя, если договор его не назвал.
            found = None if existing.winner_name else {
                key: found[key] for key in ("winner_name", "winner_inn", "winner_price", "winner_source")
            }
    if found is None and not fetch:
        return existing

    row = _record(db, subject)
    if fetch:
        row.checked_at = now
        row.attempts = (row.attempts or 0) + 1
        row.last_error = error
    if found is not None:
        _apply(db, subject, row, found, now)
    if row.source == WinnerSource.CONTRACT:
        row.next_check_at = None
    elif fetch:
        deadline = subject.application_end
        if error is not None:
            # ЕИС не ответила — это не «договора нет»: повтор через сутки в любом возрасте,
            # но не бесконечно.
            row.next_check_at = now + timedelta(days=1) if row.attempts < 10 else None
        elif deadline is not None and deadline < now - GIVE_UP_AFTER:
            row.next_check_at = None
        else:
            row.next_check_at = _next_check(row.attempts, now)
    db.commit()
    if announce:
        _announce(db, subject, row, before)
    return row


def _known(row: TenderWinner | None) -> tuple[str | None, str | None]:
    return (row.contract_number, row.winner_name) if row is not None else (None, None)


def _announce(db: Session, subject: Tender, row: TenderWinner, before: tuple[str | None, str | None]) -> None:
    """Новый договор — событием в Bitrix24 сразу, без повторной выгрузки (19.12.2026, раздел 231).

    Раньше итог проверки победителя («Проверить» в карточке, задание раз в час) в Bitrix24 не
    уходил вовсе (сделка 2092). Событие `CONTRACT_CONCLUDED` пишется, только если закупка
    выгружена в Bitrix24, о договоре событий ещё не было и наблюдение ни одной записи закупки не
    включено: включённое сообщит о договоре само, строкой «Сведения о договорах» карточки ЕИС, —
    иначе в сделке был бы второй такой же факт. Сбой не роняет проверку победителя."""

    if not row.contract_number or row.contract_number == before[0]:
        return
    try:
        _record_contract_event(db, subject, row)
    except Exception as exc:  # noqa: BLE001 - событие вторично, итог уже записан
        db.rollback()
        logger.warning(f"Событие о договоре {row.contract_number} не записано: {exc}")


def _record_contract_event(db: Session, subject: Tender, row: TenderWinner) -> None:
    from app.models.bitrix_deal import BitrixDealLink
    from app.models.tender_event import TenderEvent, TenderMonitor
    from app.services import bitrix_ai_service, tender_event_service, tender_monitor_service, tender_twins

    group = [subject, *tender_twins.twins(db, subject)]
    ids = [item.id for item in group]
    if db.scalar(select(BitrixDealLink.tender_id).where(BitrixDealLink.tender_id.in_(ids)).limit(1)) is None:
        return
    if db.scalar(
        select(TenderMonitor.tender_id).where(TenderMonitor.tender_id.in_(ids), TenderMonitor.enabled.is_(True)).limit(1)
    ) is not None:
        return
    if db.scalar(
        select(TenderEvent.id).where(TenderEvent.tender_id.in_(ids), TenderEvent.event_type == "CONTRACT_CONCLUDED").limit(1)
    ) is not None:
        return
    owner = bitrix_ai_service.deal_owner(db, subject)
    supplier = row.winner_name or "поставщик в открытых данных ЕИС не указан"
    tender_monitor_service.record_events(
        db,
        owner,
        [{
            "event_type": "CONTRACT_CONCLUDED",
            "field_key": f"winner-contract:{row.contract_number}",
            "title": f"Опубликованы сведения о заключённом договоре № {row.contract_number}",
            "old_value": None,
            "new_value": row.contract_number,
            "source_document": f"Реестр договоров ЕИС, договор № {row.contract_number}",
            "source_url": row.source_url,
            "effective_at": row.concluded_on.isoformat() + "T00:00:00+03:00" if row.concluded_on else None,
            "data": contract_event_data(row),
            "note": f"Проверка победителя СОВЫ: договор найден в реестре договоров ЕИС; поставщик — {supplier}.",
        }],
    )
    db.commit()
    tender_event_service.send_pending(db, owner)


def contract_event_data(row: TenderWinner) -> dict[str, Any]:
    """`data` события `CONTRACT_CONCLUDED`: договор и поставщик (раздел 231). `supplier_source` —
    откуда поставщик: «договор в реестре ЕИС» или «итоговый протокол» (у 223-ФЗ в открытых
    данных договора поставщика нет); `null` — поставщик пока неизвестен."""

    return {
        "contract_number": row.contract_number,
        "contract_date": row.concluded_on.isoformat() if row.concluded_on else None,
        "contract_price": float(row.contract_price) if row.contract_price is not None else None,
        "contract_status": row.contract_status,
        "execution_end": row.execution_end.isoformat() if row.execution_end else None,
        "supplier": row.winner_name,
        "supplier_inn": row.winner_inn,
        "supplier_source": SOURCE_LABELS.get(row.winner_source or "") if row.winner_name else None,
    }


def after_protocols(db: Session, tender: Tender) -> None:
    """После разбора протоколов: победитель из итогового — сразу в раздел, без ЕИС."""

    try:
        check(db, tender, fetch=False)
    except Exception as exc:  # noqa: BLE001 - итог раздела не должен ронять разбор протоколов
        db.rollback()
        logger.warning(f"Победитель из протоколов не записан: {exc}")


def run(db: Session, *, limit: int = DEFAULT_LIMIT, verbose: bool = False) -> dict[str, int]:
    """Проход планировщика: `limit` закупок за раз, чтобы не нагружать ЕИС. Итог — в журнал
    операций (компонент `tender_winners`): по нему видно, работает ли поиск на сервере и
    что отвечает ЕИС (01.12.2026 — без журнала «ни одного победителя» было не объяснить)."""

    from app.models.log import LogLevel
    from app.services.audit import log_action

    checked = found = failed = 0
    errors: list[str] = []
    for tender in candidates(db, limit=limit):
        try:
            row = check(db, tender)
        except Exception as exc:  # noqa: BLE001 - одна закупка не должна прерывать проход
            db.rollback()
            failed += 1
            logger.warning(f"Итог закупки {tender.external_id} не проверен: {exc}")
            continue
        checked += 1
        if row is not None and row.last_error:
            failed += 1
            errors.append(f"{tender.registry_number or tender.external_id}: {row.last_error}")
        if row is not None and row.winner_name:
            found += 1
        if verbose:
            print(
                f"{tender.registry_number or tender.external_id}\t{tender.status}\t"
                f"{(row.winner_name if row else None) or '—'}\t{(row.source if row else None) or ''}\t"
                f"{(row.last_error if row else None) or ''}"
            )
    if checked:
        log_action(
            db,
            component="tender_winners",
            action="check_winners",
            result="error" if failed and not found else "success",
            level=LogLevel.WARNING if failed else LogLevel.INFO,
            details=(
                f"Проверено закупок {checked}, победитель найден {found}, ЕИС не ответила {failed}"
                + (f". Первая ошибка — {errors[0][:500]}" if errors else "")
            ),
        )
        db.commit()
    return {"checked": checked, "found": found, "failed": failed}


if __name__ == "__main__":
    # Ручной прогон на сервере: python -m app.services.tender_winner_service --limit 20
    import argparse

    from app.db.session import SessionLocal

    parser = argparse.ArgumentParser(description="Победители завершённых закупок (раздел 148)")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--dry-run", action="store_true", help="только показать, кого проверим")
    args = parser.parse_args()
    session = SessionLocal()
    try:
        if args.dry_run:
            for item in candidates(session, limit=args.limit):
                print(f"{item.registry_number or item.external_id}\t{item.status}\t{item.application_end}")
        else:
            print(run(session, limit=args.limit, verbose=True))
    finally:
        session.close()


# --- чтение -----------------------------------------------------------------------------------


def serialize(row: TenderWinner | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "name": row.winner_name,
        "inn": row.winner_inn,
        "price": row.winner_price,
        "is_ours": row.is_ours,
        "source": row.source,
        "source_label": SOURCE_LABELS.get(row.source or ""),
        "winner_source": row.winner_source,
        "winner_source_label": SOURCE_LABELS.get(row.winner_source or ""),
        "contract_number": row.contract_number,
        "contract_price": row.contract_price,
        "contract_status": row.contract_status,
        "execution_end": row.execution_end,
        "concluded_on": row.concluded_on,
        "source_url": row.source_url,
        "found_at": row.found_at,
        "checked_at": row.checked_at,
        "next_check_at": row.next_check_at,
        "last_error": row.last_error,
    }


def winners_by_subject(db: Session, subject_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    """Итоги для выдачи списка — одним запросом (только найденные победители)."""

    if not subject_ids:
        return {}
    rows = db.scalars(
        select(TenderWinner).where(TenderWinner.tender_id.in_(subject_ids), _result_known())
    )
    return {row.tender_id: serialize(row) for row in rows}


def get(db: Session, tender: Tender) -> dict[str, Any] | None:
    from app.services import tender_twins

    return serialize(db.get(TenderWinner, tender_twins.subject(db, tender).id))
