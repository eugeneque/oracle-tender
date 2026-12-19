"""Сведения реестров ЕИС по закупке: жалобы, договоры, история заказчика (19.11.2026, раздел 115).

Пункты перечня Bitrix24 «Что еще нужно от ИИ», которые упирались в источники, а не в портал:
пп. 41–47, 89 (жалобы и решения ФАС), 90, 94 (окончательный договор и допсоглашения), 7 (закупки
заказчика по ОКПД2 за год). Адаптер — `adapters/eis_registries.py`, хранение —
`tender_eis_registry`.

Когда обновляется: из мониторинга закупок под наблюдением (выгруженных в Bitrix24) — жалобы и
договоры не чаще раза в `REGISTRY_INTERVAL`, история заказчика — раз в `HISTORY_INTERVAL`
(каждая — десятки обращений к ЕИС); вручную — `refresh(force=True)`. Сбой реестра оставляет
прежние сведения и пишет `last_error`.

История заказчика (с 19.12.2026, раздел 231): открытые данные ЕИС через Госплан — закупки по ИНН
заказчика и группе ОКПД2, итог — по договорам заказчика. Квалификация переиспользуется из разбора
либо извлекается текущим экстрактором документов (не больше `HISTORY_CARDS` закупок).
Жалобы 44-ФЗ и договоры закупки — тоже из открытых данных; жалобы 223-ФЗ там не публикуются, их
реестр — только на сайте ЕИС, закрытом «Проверкой браузера» (`complaints_source`). `customer_history_for` также обслуживает внешний
запрос Bitrix24 по ИНН/ОКПД2 до публикации ожидаемой закупки (п. 7).
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tender import Tender
from app.models.tender_card import TenderCard
from app.models.tender_eis_registry import TenderEisRegistry

REGISTRY_INTERVAL = timedelta(hours=6)
HISTORY_INTERVAL = timedelta(days=7)
HISTORY_CARDS = 8

_METER_RE = re.compile(r"сч[её]тчик|прибор\w*\s+уч[её]т|уч[её]т\w*\s+электро|АСКУЭ|АИИС|ИСУ|интеллектуальн\w+\s+систем", re.I)


def record(db: Session, tender: Tender, *, create: bool = False) -> TenderEisRegistry | None:
    from app.services import tender_twins

    subject = tender_twins.subject(db, tender)
    item = db.get(TenderEisRegistry, subject.id)
    if item is None and create:
        item = TenderEisRegistry(tender_id=subject.id, complaints=[], contracts=[], customer_history=[])
        db.add(item)
    return item


def get(db: Session, tender: Tender) -> dict[str, Any]:
    item = record(db, tender)
    if item is None:
        return {"complaints": [], "contracts": [], "customer_history": [], "registry_checked_at": None}
    return {
        "complaints": item.complaints or [],
        "contracts": item.contracts or [],
        "customer_history": item.customer_history or [],
        "registry_checked_at": item.registry_checked_at,
    }


def _number(tender: Tender) -> str | None:
    digits = re.sub(r"\D", "", tender.registry_number or tender.external_id or "")
    return digits if len(digits) in (11, 19) else None


def _known_contracts(db: Session, tender: Tender) -> list[str]:
    from app.services import eis_card_tables, tender_twins

    numbers = []
    for item in dict.fromkeys((tender, tender_twins.subject(db, tender))):
        card = db.get(TenderCard, item.id)
        for doc in eis_card_tables.card_documents(card.payload if card else None, "contracts"):
            if match := re.search(r"(\d{15,25})", doc.name):
                numbers.append(match.group(1))
    return list(dict.fromkeys(numbers))


def _stems(text: str | None) -> set[str]:
    return {w[:5] for w in re.findall(r"[а-яёa-z]{5,}", (text or "").lower().replace("ё", "е"))}


def _okpd_group(code: str | None) -> str | None:
    match = re.match(r"(\d{2}\.\d{2}(?:\.\d{1,2})?)", code or "")
    return match.group(1) if match else None


def _known_qualification(db: Session, number: str) -> list[dict[str, Any]]:
    """Квалификация уже разобранной закупки — без повторного обращения к модели."""

    from app.models.analysis import Requirement, RequirementKind
    from app.services import qualification_service

    tender = db.scalar(
        select(Tender)
        .where((Tender.registry_number == number) | (Tender.external_id == number))
        .order_by(Tender.created_at.desc())
    )
    if tender is None:
        return []
    out = []
    for requirement in db.scalars(
        select(Requirement).where(
            Requirement.tender_id == tender.id,
            Requirement.kind == RequirementKind.PARTICIPANT.value,
        )
    ):
        code, label = qualification_service.classify(requirement.text)
        if not code or "закона" in (label or ""):
            continue
        out.append({"requirement": requirement.text, "qualification_kind": label, **qualification_service.parse(requirement.text)})
    return out


def _document_qualification(number: str, source_url: str) -> tuple[list[dict[str, Any]], str | None]:
    """Квалификация из документов исторической закупки текущим экстрактором текста.

    Полный разбор и запись нового тендера не нужны: читаются до трёх документов, требования
    выделяются тем же справочником `qualification_service`, что и в основном анализе.
    """

    from app.adapters.eis import EisAdapter
    from app.services import document_service, qualification_service
    from app.services.document_extraction import extract_text, sniff_extension

    try:
        refs = EisAdapter().download_documents(number, source_url)
    except Exception as exc:  # noqa: BLE001
        return [], f"документы недоступны: {exc}"
    refs = [ref for ref in refs if "протокол" not in ref.file_name.lower()][:3]
    if not refs:
        return [], "документы для проверки квалификации не опубликованы"
    out = []
    errors = []
    for ref in refs:
        try:
            content = document_service._download_bytes(ref.url)  # noqa: SLF001 - тот же загрузчик ЕИС
            extension = document_service._guess_extension(ref.file_name, ref.url) or sniff_extension(content)  # noqa: SLF001
            text = extract_text(extension, content)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{ref.file_name}: {exc}")
            continue
        for line in text.splitlines():
            line = " ".join(line.split()).strip()
            if not 20 <= len(line) <= 1500:
                continue
            code, label = qualification_service.classify(line)
            if not code or "закона" in (label or ""):
                continue
            out.append({"requirement": line, "qualification_kind": label, **qualification_service.parse(line)})
    unique = list({item["requirement"]: item for item in out}.values())
    if not unique:
        errors.append("квалификационные требования из доступного текста не извлечены")
    return unique, "; ".join(errors) if errors else None


class CustomerHistoryUnavailable(RuntimeError):
    """Историю заказчика получить не удалось: источник не ответил (раздел 231)."""


def _known_winner(db: Session, number: str) -> tuple[str | None, str | None]:
    """Победитель закупки истории, если СОВА его уже знает (раздел 148): у 223-ФЗ в открытых
    данных договора поставщика нет."""

    from app.models.tender_winner import TenderWinner

    row = db.execute(
        select(TenderWinner.winner_name, TenderWinner.winner_inn)
        .join(Tender, Tender.id == TenderWinner.tender_id)
        .where((Tender.registry_number == number) | (Tender.external_id == number), TenderWinner.winner_name.is_not(None))
        .limit(1)
    ).first()
    return (row.winner_name, row.winner_inn) if row else (None, None)


def customer_history_for(
    db: Session,
    *,
    customer_inn: str,
    okpd2_code: str | None,
    title: str = "",
    as_of: date | None = None,
    exclude_number: str | None = None,
    fetch_qualification_documents: bool = False,
    completed_only: bool = False,
) -> dict[str, Any]:
    """История по произвольному запросу Bitrix24 или по текущей закупке (п. 7).

    С 19.12.2026 (раздел 231) — из открытых данных ЕИС (`GosplanAdapter.customer_history`): поиск
    и карточки сайта ЕИС закрыты «Проверкой браузера», и запрос падал. Закупки заказчика за год
    до `as_of` по ИНН и группе ОКПД2 (до 3-го уровня), итоговая цена — по договорам закупки,
    победитель — ИНН поставщика договора 44-ФЗ или победитель, уже известный СОВЕ (раздел 148).

    Ответ говорит, полна ли история (вопрос Bitrix24 № 16): `complete` и `incomplete_reasons` —
    упёрлись в предел выдачи, квалификацию читали не у всех; `sources` — какой источник спрошен и
    с каким итогом. Источник не ответил — `CustomerHistoryUnavailable` (у API — 503 с причиной),
    а не пустая история."""

    from app.adapters.gosplan import GosplanAdapter

    group = _okpd_group(okpd2_code)
    title_stems = _stems(title)
    meter = bool(_METER_RE.search(title or ""))
    until = as_of or date.today()
    since = until - timedelta(days=365)
    checked_at = datetime.now(timezone.utc)

    def score(item: dict[str, Any]) -> int:
        item_title = item.get("title") or ""
        return len(_stems(item_title) & title_stems) + (5 if meter and _METER_RE.search(item_title) else 0)

    try:
        found = GosplanAdapter.with_stored_key().customer_history(customer_inn, since=since, until=until, classifier=group)
    except Exception as exc:  # noqa: BLE001 - причина уходит вызывающему текстом
        logger.warning(f"История заказчика {customer_inn}: открытые данные ЕИС не ответили — {exc}")
        raise CustomerHistoryUnavailable(f"открытые данные ЕИС (Госплан) не ответили: {exc}") from exc
    reasons: list[str] = []
    if any(item.get("truncated") for item in found):
        reasons.append("у заказчика за год больше 100 закупок по одному закону — в истории последние 100")
    items = [item for item in found if item["number"] != exclude_number]
    if group is None and title_stems:
        # Без ОКПД2 выдача — все закупки заказчика: оставляем похожие по предмету.
        items = [item for item in items if score(item) >= 2]
    if completed_only:
        items = [item for item in items if item.get("stage") == 3]
    items.sort(key=lambda item: (score(item), item.get("published") or ""), reverse=True)
    skipped_qualification = 0
    for index, item in enumerate(items):
        item.pop("truncated", None)
        item["okpd2_matched"] = bool(group and item.get("okpd2"))
        name, inn = _known_winner(db, item["number"])
        if name:
            item["winner"], item["winner_inn"] = name, inn or item.get("winner_inn")
        if item.get("final_price") is None and item.get("stage") == 3:
            item["outcome_note"] = "Договор в открытых данных ЕИС не найден — итоговая цена неизвестна"
        elif item["law"] == "223" and not item.get("winner") and item.get("contract_numbers"):
            item["outcome_note"] = "Поставщик договора 223-ФЗ в открытых данных ЕИС не публикуется"
        item["final_protocol"] = None
        qualification = _known_qualification(db, item["number"])
        qualification_note = None
        if not qualification and fetch_qualification_documents:
            if index < HISTORY_CARDS:
                qualification, qualification_note = _document_qualification(item["number"], item["url"])
            else:
                skipped_qualification += 1
                qualification_note = f"документы не читались: квалификация извлекается у первых {HISTORY_CARDS} закупок"
        item["qualification"] = qualification
        item["qualification_status"] = "EXTRACTED" if qualification else "NOT_EXTRACTED"
        if qualification_note:
            item["qualification_note"] = qualification_note
    if skipped_qualification:
        reasons.append(
            f"квалификация не извлекалась у {skipped_qualification} закупок: документы читаются у первых {HISTORY_CARDS}"
        )
    return {
        "items": items,
        "warnings": list(reasons),
        "checked_at": checked_at,
        "complete": not reasons,
        "incomplete_reasons": reasons,
        "sources": [{
            "source": "EIS_OPEN_DATA",
            "title": "Открытые данные ЕИС (Госплан): закупки и договоры заказчика",
            "status": "OK",
            "found": len(found),
            "period_from": since.isoformat(),
            "period_to": until.isoformat(),
        }],
    }


def customer_history(db: Session, tender: Tender) -> list[dict[str, Any]]:
    """Закупки заказчика за год с тем же ОКПД2 (до 3-го уровня), итоговой ценой и победителем."""

    from app.services import bitrix_ai_service

    inn = bitrix_ai_service.customer_inn(db, tender)
    if not inn:
        return []
    return customer_history_for(
        db,
        customer_inn=inn,
        okpd2_code=tender.okpd2_code,
        title=tender.title or "",
        exclude_number=_number(tender),
    )["items"]


def fetch_complaints(number: str, law: str | None) -> list[dict[str, Any]]:
    """Жалобы по закупке (раздел 231): 44-ФЗ — из открытых данных ЕИС (Госплан); 223-ФЗ — там
    их нет, только реестр жалоб на сайте ЕИС (закрыт «Проверкой браузера» с 11.12.2026 — тогда
    исключение с причиной). Госплан не ответил — тоже сайт ЕИС."""

    from app.adapters import eis_registries
    from app.adapters.gosplan import GosplanAdapter

    open_error = None
    if law == "44" or len(number) == 19:
        try:
            found = GosplanAdapter.with_stored_key().complaints(number)
        except Exception as exc:  # noqa: BLE001 - запасной путь — сайт ЕИС
            open_error = exc
        else:
            if found is not None:
                return found
    try:
        return eis_registries.fetch_complaints(number)
    except Exception as exc:
        where = (
            f"открытые данные ЕИС не ответили ({open_error}), сайт ЕИС: {exc}" if open_error is not None
            else f"жалобы 223-ФЗ в открытых данных ЕИС не публикуются, сайт ЕИС: {exc}"
        )
        raise RuntimeError(where) from exc


def _merge_complaints(before: list[dict[str, Any]], found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Новые сведения поверх прежних по номеру жалобы: в открытых данных нет даты заседания и
    частей решения, прочитанных раньше с сайта ЕИС, — пустое значение их не стирает."""

    known = {item.get("number"): item for item in before}
    out = []
    for item in found:
        prev = known.get(item.get("number")) or {}
        out.append({**prev, **{key: value for key, value in item.items() if value is not None}})
    return out


def complaints_known(registry: dict[str, Any], now: datetime | None = None) -> bool:
    """Реестр жалоб прочитан недавно (не позже суток назад): только тогда «жалоб нет» — факт, а
    не отсутствие сведений (раздел 231)."""

    checked = registry.get("registry_checked_at")
    if checked is None:
        return False
    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) - checked <= timedelta(days=1)


def refresh(db: Session, tender: Tender, *, force: bool = False, history: bool = True) -> dict[str, Any]:
    """Обновляет сведения реестров. Без `force` — только если прошёл интервал."""

    from app.adapters import eis_registries
    from app.services.bitrix_extra_rows import law_of

    number = _number(tender)
    if number is None:
        return get(db, tender)
    item = record(db, tender, create=True)
    now = datetime.now(timezone.utc)
    errors = []
    if force or item.registry_checked_at is None or now - item.registry_checked_at >= REGISTRY_INTERVAL:
        # Жалобы и договоры — порознь (раздел 231): договоры по-прежнему читаются с сайта ЕИС,
        # закрытого проверкой браузера, и их сбой не должен отменять прочитанные жалобы.
        try:
            item.complaints = _merge_complaints(item.complaints or [], fetch_complaints(number, law_of(tender)))
            item.registry_checked_at = now
        except Exception as exc:  # noqa: BLE001 - реестр недоступен: прежние сведения остаются
            errors.append(f"реестр жалоб: {exc}")
        try:
            item.contracts = eis_registries.fetch_contracts(number, law_of(tender), _known_contracts(db, tender))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"реестр договоров: {exc}")
    if history and (force or item.history_checked_at is None or now - item.history_checked_at >= HISTORY_INTERVAL):
        try:
            item.customer_history = customer_history(db, tender)
            item.history_checked_at = now
        except Exception as exc:  # noqa: BLE001
            errors.append(f"история заказчика: {exc}")
    item.last_error = "; ".join(errors)[:2000] or None
    db.add(item)
    db.commit()
    return get(db, tender)
