"""Карточка закупки ЕИС из открытых данных ЕИС (15.12.2026, раздел 196).

**Зачем.** С 11.12.2026 HTML-страницы zakupki.gov.ru закрыты «Проверкой браузера» (раздел 195),
и карточка закупки (`eis_card.fetch_card`) перестала обновляться: отслеживание видело одну и ту же
карточку, а сроки, этап, протоколы и договоры — замороженными на 11.12. Те же сведения ЕИС
публикует в открытых данных — XML извещений, протоколов, разъяснений и договоров, которые
раздают посредники с API. Сейчас это Госплан (`GosplanAdapter.card_bundle`): у 223-ФЗ весь XML
закупки в одном ответе, у 44-ФЗ — по разделам.

**Что строим.** Ту же `TenderCard`, что и разбор страницы: разделы с подписями полей, как на сайте
ЕИС, и таблицы `lots`/`protocols`/`changes`/`contracts`. Подписи выбраны так, чтобы их понимали
все читатели карточки без правок: сроки — `eis_card_dates.CARD_DATE_FIELDS` (формат
«25.06.2026 09:00 (МСК+1)»), этап — «Этап закупки», заказчик — раздел «Сведения о заказчике» с
«ИНН», «Почтовый адрес», обеспечение — поля со словом «обеспечение», таблицы документов —
«Наименование документа / Редакция / Статус / Размещено».

**Чего нет.** Журнала событий ЕИС в открытых данных нет: приостановка процедуры по 223-ФЗ из
них не видна, по 44-ФЗ — из реестра жалоб (раздел 115). Протоколы и жалобы посредник выкачивает
раз в сутки, извещения — в течение двух часов.

**Источник помечен** (`TenderCard.source = "gosplan"`): названия протоколов, полей обеспечения и
строк изменений здесь свои, не как на странице, поэтому отслеживание при смене источника
карточки снимает слепок заново, а не сравнивает несравнимое (`tender_monitor_service`).

Модуль только переводит данные в карточку — без сети и базы; запросы — у адаптера Госплана.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from app.adapters.eis_card import BASE_URL, MAX_TABLE_ROWS, CardSection, CardTable, TenderCard
from app.adapters.eis_file_list import (
    _as_list,
    _version_key,
    is_protocol_223,
    protocol_files_223,
    protocol_files_44,
)

SOURCE = "gosplan"

_MSK = ZoneInfo("Europe/Moscow")

# Этап закупки (`stage` Госплана) — дословно как в ЕИС: у 44-ФЗ и 223-ФЗ этапы называются
# по-разному («Определение поставщика завершено» / «Закупка завершена»). Приостановки среди
# этапов открытых данных нет.
STAGES_44 = {
    1: "Подача заявок",
    2: "Работа комиссии",
    3: "Определение поставщика завершено",
    4: "Определение поставщика отменено",
}
STAGES_223 = {
    1: "Подача заявок",
    2: "Работа комиссии",
    3: "Закупка завершена",
    4: "Закупка отменена",
}

_ETP_NAME = "Наименование электронной площадки в информационно-телекоммуникационной сети «Интернет»"
_ETP_URL = "Адрес электронной площадки в информационно-телекоммуникационной сети «Интернет»"
_DOC_HEADERS = ["Наименование документа", "Редакция", "Статус", "Размещено"]
# Служебная приписка ЕИС к названию вида протокола: «Протокол …/pID303085pID/».
_PID_RE = re.compile(r"/?pID\d+pID/?")


# --- значения ------------------------------------------------------------------------------------


def _text(value: Any) -> str:
    if isinstance(value, dict):
        # Значение поля в XML → JSON — объект с одним ключом по типу: {"text": …}, {"date": …}.
        value = next(iter(value.values()), "") if len(value) == 1 else ""
    return " ".join(str(value or "").split())


def _yes_no(value: Any) -> str | None:
    raw = _text(value).lower()
    if raw == "true":
        return "Да"
    if raw == "false":
        return "Нет"
    return None


def _decimal(value: Any) -> Decimal | None:
    raw = _text(value).replace(" ", "").replace(",", ".")
    if not raw:
        return None
    try:
        return Decimal(raw)
    except (InvalidOperation, ValueError):
        return None


def _money(value: Any, currency: str | None = "RUB") -> str | None:
    """«4 862 270,47 ₽» — как на сайте ЕИС (`eis_card_tables.lots` читает цену по знаку ₽)."""

    amount = _decimal(value)
    if amount is None:
        return None
    digits = f"{amount.quantize(Decimal('0.01')):,.2f}".replace(",", " ").replace(".", ",")
    code = (currency or "RUB").upper()
    return f"{digits} ₽" if code in ("RUB", "643") else f"{digits} {code}"


def _offset_label(offset: int | None) -> str:
    if offset is None:
        return ""
    if offset == 0:
        return " (МСК)"
    return f" (МСК{offset:+d})"


def _offset(value: Any) -> int | None:
    """Сдвиг пояса заказчика от Москвы, часов (`timeZone.offset` извещения 223-ФЗ)."""

    try:
        return int(_text(value))
    except ValueError:
        return None


def _parse(value: Any) -> datetime | date | None:
    raw = _text(value)
    if not raw:
        return None
    # 44-ФЗ пишет дату с поясом без времени: «2026-09-23+03:00».
    only_date = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:[+-]\d{2}:\d{2}|Z)?", raw)
    if only_date:
        try:
            return date.fromisoformat(only_date.group(1))
        except ValueError:
            return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def local_stamp(value: Any, offset: int | None, *, with_time: bool = True) -> str | None:
    """Время 223-ФЗ — «настенное» время заказчика без пояса (проверено по карточкам ЕИС:
    32616096332 «09:00» в XML = «25.06.2026 09:00 (МСК+1)» на сайте). Полночь без смысла
    времени («2026-07-02T00:00:00» у даты подведения итогов) — только дата, как на сайте."""

    parsed = _parse(value)
    if parsed is None:
        return None
    if isinstance(parsed, datetime) and parsed.tzinfo is not None:
        return zoned_stamp(value)
    if not isinstance(parsed, datetime) or not with_time or (parsed.hour, parsed.minute) == (0, 0):
        return f"{parsed:%d.%m.%Y}"
    return f"{parsed:%d.%m.%Y %H:%M}{_offset_label(offset)}"


def zoned_stamp(value: Any) -> str | None:
    """Время 44-ФЗ — с поясом («2026-09-21T10:00:00+03:00»): переводим в Москву и пишем «(МСК)».
    Пояса заказчика в XML 44-ФЗ нет, а момент времени так сохраняется точно."""

    parsed = _parse(value)
    if parsed is None:
        return None
    if not isinstance(parsed, datetime):
        return f"{parsed:%d.%m.%Y}"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_MSK)
    moscow = parsed.astimezone(_MSK)
    return f"{moscow:%d.%m.%Y %H:%M} (МСК)"


def _date_only(value: Any) -> str | None:
    parsed = _parse(value)
    if parsed is None:
        return None
    return f"{parsed:%d.%m.%Y}"


def _add(fields: list[tuple[str, str]], name: str, value: Any) -> None:
    text = value if isinstance(value, str) else _text(value)
    text = " ".join((text or "").split())
    if text:
        fields.append((name, text))


def _section(title: str, fields: list[tuple[str, str]]) -> CardSection | None:
    return CardSection(title=title, fields=fields) if fields else None


def _person(contact: dict | None) -> str:
    contact = contact or {}
    return " ".join(
        part for part in (_text(contact.get("lastName")), _text(contact.get("firstName")), _text(contact.get("middleName"))) if part
    )


def _stage(stages: dict[int, str], value: Any) -> str | None:
    try:
        return stages.get(int(value))
    except (TypeError, ValueError):
        return None


def _status(code: Any) -> str:
    """Статус документа в открытых данных ЕИС: «P» — размещён (действует). Другие коды пишем
    как есть: «Недействующая» ставим только там, где это известно точно (старая редакция), —
    по этому слову отслеживание сообщает «протокол признан недействующим»."""

    raw = _text(code)
    return "Действующая" if raw in ("", "P") else f"Статус ЕИС: {raw}"


# --- 223-ФЗ ----------------------------------------------------------------------------------


def _main_info(org: dict | None) -> dict:
    return ((org or {}).get("mainInfo") or {}) if isinstance(org, dict) else {}


def _extend_fields(source: dict) -> list[tuple[str, str, str]]:
    """Дополнительные поля шаблона извещения 223-ФЗ (`extendFields`): (вкладка, подпись, значение).
    Подписи — те же, что ЕИС показывает на странице («Дата рассмотрения первых частей заявок»)."""

    out: list[tuple[str, str, str]] = []
    for item in _as_list((source.get("extendFields") or {}).get("noticeExtendField")):
        if not isinstance(item, dict):
            continue
        tab = _text((item.get("position") or {}).get("tabName"))
        for field in _as_list(item.get("extendField")):
            if not isinstance(field, dict):
                continue
            name = _text(field.get("description"))
            kind = _text(field.get("type")).upper()
            raw = field.get("value")
            inner = next(iter(raw.values()), None) if isinstance(raw, dict) and raw else raw
            if kind == "BOOLEAN":
                value = _yes_no(inner)
            elif kind == "DATE":
                value = _date_only(inner)
            elif kind in ("DATETIME", "DATE_TIME"):
                value = local_stamp(inner, _offset(_main_info(source.get("customer")).get("timeZone", {}).get("offset")))
            else:
                value = _text(inner)
            if name and value:
                out.append((tab, name, value))
    return out


def _lot_items(lot_data: dict) -> list[dict]:
    return [item for item in _as_list((lot_data.get("lotItems") or {}).get("lotItem")) if isinstance(item, dict)]


def _codes(items: list[dict], key: str) -> str:
    seen: dict[str, None] = {}
    for item in items:
        node = item.get(key) or {}
        code, name = _text(node.get("code")), _text(node.get("name"))
        if code:
            seen.setdefault(f"{code} {name}".strip(), None)
    return "; ".join(seen)


def _lots_223(source: dict) -> tuple[CardTable, list[tuple[str, str]]]:
    """«Список лотов» (те же столбцы, что на сайте) и поля обеспечения по лотам."""

    lots = [lot for lot in _as_list((source.get("lots") or {}).get("lot")) if isinstance(lot, dict)]
    table = CardTable(
        title="Список лотов",
        headers=[
            "Номер, наименование лота",
            "Централизованная закупка",
            "Сведения о цене договора",
            "Классификация по ОКПД2",
            "Классификация по ОКВЭД2",
        ],
    )
    security: list[tuple[str, str]] = []
    many = len(lots) > 1
    for index, lot in enumerate(lots, start=1):
        data = lot.get("lotData") or {}
        number = _text(lot.get("ordinalNumber")) or str(index)
        currency = _text((data.get("currency") or {}).get("code")) or "RUB"
        if data.get("initialSum") is not None:
            price = f"Начальная (максимальная) цена договора: {_money(data.get('initialSum'), currency)}"
        elif data.get("maxContractPrice") is not None:
            price = f"Максимальная цена договора: {_money(data.get('maxContractPrice'), currency)}"
        else:
            price = ""
        items = _lot_items(data)
        table.rows.append([
            f"{number} {_text(data.get('subject'))}".strip(),
            _yes_no(data.get("centralized")) or "",
            price,
            _codes(items, "okpd2"),
            _codes(items, "okved2"),
        ])

        prefix = f"Лот {number}: " if many else ""
        needed = _yes_no(data.get("applicationSupplyNeeded"))
        if needed:
            _add(security, f"{prefix}Требуется обеспечение заявки", needed)
        if needed == "Да":
            supply_currency = _text((data.get("applicationSupplyCurrency") or {}).get("code")) or currency
            _add(security, f"{prefix}Размер обеспечения заявки", _money(data.get("applicationSupplySumm"), supply_currency) or _text(data.get("applicationSupplySumm")))
            _add(security, f"{prefix}Порядок предоставления обеспечения заявки", data.get("applicationSupplyExtra"))
        completing = _yes_no(data.get("completingSupplyNeeded"))
        if completing:
            _add(security, f"{prefix}Требуется обеспечение исполнения договора", completing)
        if completing == "Да":
            info = data.get("completingSupplyInfo") or {}
            _add(security, f"{prefix}Размер обеспечения исполнения договора", info.get("sum"))
            _add(security, f"{prefix}Порядок предоставления обеспечения исполнения договора", info.get("extra"))
    table.rows = table.rows[:MAX_TABLE_ROWS]
    return table, security


_PLACING_223 = (
    ("examinationDateTime", "Дата рассмотрения заявок"),
    ("examinationPlace", "Место рассмотрения заявок"),
    ("summingupPlace", "Место подведения итогов"),
)


def card_223(purchase: dict, contracts: list[dict] | None = None) -> TenderCard | None:
    """Карточка закупки 223-ФЗ из ответа `/fz223/purchases/{номер}` (весь XML закупки в `docs`)
    и договоров `/fz223/contracts?purchase_number=` (если читались). `None` — извещения нет."""

    docs = [doc for doc in _as_list((purchase or {}).get("docs")) if isinstance(doc, dict)]
    notices = [doc for doc in docs if str(doc.get("doc_type") or "").startswith("purchaseNotice")]
    if not notices:
        return None
    notices.sort(key=_version_key)
    latest = notices[-1].get("source") or {}
    first = notices[0].get("source") or {}
    number = _text(latest.get("registrationNumber")) or _text(purchase.get("purchase_number"))
    customer = _main_info(latest.get("customer"))
    offset = _offset((customer.get("timeZone") or {}).get("offset"))

    def stamp(value: Any, *, with_time: bool = True) -> str | None:
        return local_stamp(value, offset, with_time=with_time)

    about: list[tuple[str, str]] = []
    _add(about, "Реестровый номер извещения", number)
    _add(about, "Способ осуществления закупки", latest.get("purchaseCodeName"))
    _add(about, "Наименование закупки", latest.get("name"))
    _add(about, "Этап закупки", _stage(STAGES_223, purchase.get("stage")))
    _add(about, "Редакция", latest.get("version"))
    _add(about, "Дата размещения извещения", _date_only(first.get("publicationDateTime")))
    _add(about, "Дата размещения текущей редакции извещения", _date_only(latest.get("publicationDateTime")))
    if len(notices) > 1:
        _add(about, "Дата принятия решения о внесении изменений", _date_only(latest.get("changeDecisionDate")))
        _add(about, "Причина внесения изменений", latest.get("modificationDescription"))
    etp = latest.get("electronicPlaceInfo") or {}
    _add(about, _ETP_NAME, etp.get("name"))
    _add(about, _ETP_URL, etp.get("url"))

    whom: list[tuple[str, str]] = []
    _add(whom, "Наименование организации", customer.get("fullName"))
    _add(whom, "Место нахождения", customer.get("legalAddress"))
    _add(whom, "Почтовый адрес", customer.get("postalAddress"))
    _add(whom, "ИНН", customer.get("inn"))
    _add(whom, "КПП", customer.get("kpp"))
    _add(whom, "ОГРН", customer.get("ogrn"))

    contact = latest.get("contact") or {}
    contacts: list[tuple[str, str]] = []
    _add(contacts, "Контактное лицо", _person(contact))
    _add(contacts, "Адрес электронной почты", contact.get("email"))
    _add(contacts, "Контактный телефон", contact.get("phone"))

    extend = _extend_fields(latest)
    procedure: list[tuple[str, str]] = []
    # Начало подачи у 223-ФЗ — только дата, но сайт пишет её с поясом: «09.06.2026 (МСК+1)».
    start_date = _date_only(latest.get("applSubmisionStartDate"))
    _add(procedure, "Дата начала срока подачи заявок", start_date and start_date + _offset_label(offset))
    _add(procedure, "Дата и время окончания срока подачи заявок (по местному времени заказчика)", stamp(latest.get("submissionCloseDateTime")))
    _add(procedure, "Место подачи заявок", latest.get("applSubmisionPlace"))
    _add(procedure, "Порядок подачи заявок", latest.get("applSubmisionOrder"))
    placing = latest.get("placingProcedure") or {}
    for key, label in _PLACING_223:
        value = placing.get(key)
        _add(procedure, label, stamp(value) if key.endswith("DateTime") else value)
    for tab, name, value in extend:
        if tab.upper() == "COMMISSION":
            _add(procedure, name, value)
    _add(procedure, "Дата подведения итогов", stamp(placing.get("summingupDateTime")))
    _add(procedure, "Порядок подведения итогов", latest.get("summingupOrder"))

    lots_table, security = _lots_223(latest)

    delivery = latest.get("documentationDelivery") or {}
    documentation: list[tuple[str, str]] = []
    start, end = _date_only(delivery.get("deliveryStartDateTime")), _date_only(delivery.get("deliveryEndDateTime"))
    if start or end:
        _add(documentation, "Срок предоставления", f"с {start or '—'} по {end or '—'}")
    _add(documentation, "Место предоставления", delivery.get("place"))
    _add(documentation, "Порядок предоставления", delivery.get("procedure"))

    other = [(name, value) for tab, name, value in extend if tab.upper() != "COMMISSION"]

    card = TenderCard(source=SOURCE)
    card.sections = [
        section
        for section in (
            _section("Сведения о закупке", about),
            _section("Сведения о заказчике", whom),
            _section("Контактная информация", contacts),
            _section("Порядок проведения процедуры", procedure),
            _section("Обеспечение заявки и исполнения договора", security),
            _section("Предоставление документации", documentation),
            _section("Дополнительные сведения", other),
        )
        if section is not None
    ]
    if lots_table.rows:
        card.tables["lots"] = lots_table
    card.tables["changes"] = _changes_223(docs, notices, number, stamp)
    card.tables["protocols"] = _protocols_223(docs, stamp)
    files = _files_by_name(
        (_protocol_name_223(doc), protocol_files_223(doc)) for doc in docs if is_protocol_223(doc)
    )
    if files:
        card.files["protocols"] = files
    if contracts is not None:
        card.tables["contracts"] = contracts_table(contracts)

    guid = _text(latest.get("guid"))
    common = f"{BASE_URL}/epz/order/notice/notice223/common-info.html?regNumber={number}"
    card.tab_urls["common"] = common + (f"&noticeGuid={guid}" if guid else "")
    for key, page in (
        ("lots", "lot-list"),
        ("changes", "changes-and-explanations"),
        ("protocols", "protocols"),
        ("contracts", "contract-info"),
    ):
        card.tab_urls[key] = f"{BASE_URL}/epz/order/notice/notice223/{page}.html?purchaseNoticeNumber={number}" + (
            f"&noticeGuid={guid}" if guid and key in ("lots", "changes") else ""
        )
    return card


def _changes_223(docs: list[dict], notices: list[dict], number: str, stamp) -> CardTable:
    """«Изменения, разъяснения, запросы заказчика»: редакции извещения одной строкой с номером
    последней редакции (по ней отслеживание видит «новую редакцию»), разъяснения и прочее."""

    table = CardTable(title="Изменения, разъяснения, запросы заказчика", headers=[*_DOC_HEADERS, "Описание"])
    latest = notices[-1].get("source") or {}
    table.rows.append([
        f"Извещение о закупке № {number}",
        _text(latest.get("version")) or "1",
        _status(latest.get("status")),
        stamp(latest.get("publicationDateTime")) or "",
        _text(latest.get("modificationDescription")),
    ])
    for doc in docs:
        kind = str(doc.get("doc_type") or "")
        if kind.startswith("purchaseNotice") or kind.startswith("purchaseProtocol"):
            continue
        source = doc.get("source") or {}
        name = _text(source.get("description")) or _text(source.get("name")) or kind
        placed = source.get("publishDate") or source.get("publicationDateTime") or doc.get("published_at")
        subject = _text(source.get("requestSubjectInfo"))
        table.rows.append([
            name,
            _text(source.get("version")) or "1",
            _status(source.get("status")),
            stamp(placed) or "",
            subject[:1000],
        ])
    table.rows = table.rows[:MAX_TABLE_ROWS]
    return table


def protocol_name(type_name: Any, number: Any) -> str:
    kind = _PID_RE.sub("", _text(type_name)).strip(" /") or "Протокол"
    return f"{kind} №{_text(number)}" if _text(number) else kind


def _protocol_name_223(doc: dict) -> str:
    source = doc.get("source") or {}
    return protocol_name(source.get("typeName"), source.get("registrationNumber"))


def _protocols_223(docs: list[dict], stamp) -> CardTable:
    """«Протоколы»: каждая редакция строкой; прежние редакции того же протокола — «Недействующая»
    (в открытых данных у них остаётся статус «размещён»)."""

    table = CardTable(title="Протоколы", headers=["", *_DOC_HEADERS])
    protocols = [doc for doc in docs if str(doc.get("doc_type") or "").startswith("purchaseProtocol")]
    latest: dict[str, tuple] = {}
    for doc in protocols:
        source = doc.get("source") or {}
        key = _text(source.get("registrationNumber")) or _text(source.get("guid"))
        if key not in latest or _version_key(doc) > latest[key]:
            latest[key] = _version_key(doc)
    for doc in sorted(protocols, key=lambda d: str(d.get("published_at") or "")):
        source = doc.get("source") or {}
        key = _text(source.get("registrationNumber")) or _text(source.get("guid"))
        status = _status(source.get("status")) if _version_key(doc) == latest.get(key) else "Недействующая"
        table.rows.append([
            "",
            _protocol_name_223(doc),
            _text(source.get("version")) or "1",
            status,
            stamp(source.get("publicationDateTime") or doc.get("published_at")) or "",
        ])
    table.rows = table.rows[:MAX_TABLE_ROWS]
    return table


def contracts_table(
    contracts: list[dict],
    *,
    kind: str = "Договор",
    title: str = "Сведения о договорах",
    count_editions: bool = True,
) -> CardTable:
    """«Сведения о договорах (контрактах)»: «Договор №<реестровый номер>», как на сайте ЕИС, цена и
    ИНН поставщика. Элемент списка договоров Госплана: `reg_num`, `published_at` (UTC), `price`,
    `suppliers`, `docs` — документы сведений о договоре.

    Редакция у 223-ФЗ — число документов `contract` в `docs`, время — последнего из них (сверено
    15.12.2026 с сайтом ЕИС по 32615819388: у 55260200603260017820000 два документа — «Редакция 2»,
    «05.05.2026 16:19 (МСК)»). У 44-ФЗ так сверить не с чем — столбец редакции пустой, а не «1»:
    по нему отслеживание сообщает об изменении сведений о договоре."""

    table = CardTable(title=title, headers=[*_DOC_HEADERS, "Цена", "Поставщик (ИНН)"])
    for item in sorted((c for c in contracts if isinstance(c, dict)), key=lambda c: str(c.get("published_at") or "")):
        number = _text(item.get("reg_num"))
        if not number:
            continue
        editions = sorted(
            str(doc.get("published_at") or "")
            for doc in _as_list(item.get("docs"))
            if isinstance(doc, dict) and doc.get("doc_type") == "contract"
        )
        revision = str(len(editions)) if count_editions and editions else ""
        placed = (editions[-1] if count_editions and editions else None) or item.get("published_at")
        suppliers = ", ".join(_text(inn) for inn in _as_list(item.get("suppliers")) if _text(inn))
        table.rows.append([
            f"{kind} №{number}",
            revision,
            "Действующая",
            _utc_stamp(placed) or "",
            _money(item.get("price"), _text(item.get("currency_code")) or "RUB") or "",
            suppliers,
        ])
    table.rows = table.rows[:MAX_TABLE_ROWS]
    return table


# --- победитель по договору (16.12.2026, раздел 199) ------------------------------------------------

# Этап контракта в Госплане: E — исполнение, EC — исполнение завершено, ET — прекращено,
# IN — аннулирован. Аннулированный — не итог закупки (как и раньше с реестром ЕИС).
_ANNULLED_STAGE = "IN"
_CONTRACT_CARD_44 = f"{BASE_URL}/epz/contract/contractCard/common-info.html?reestrNumber={{number}}"
_CONTRACT_CARD_223 = f"{BASE_URL}/epz/contractfz223/card/contract-info.html?reestrNumber={{number}}"


def live_contracts(contracts: Any) -> list[dict]:
    """Договоры по закупке без аннулированных, по времени размещения."""

    items = [c for c in _as_list(contracts) if isinstance(c, dict) and _text(c.get("reg_num"))]
    items = [c for c in items if _text(c.get("stage")).upper() != _ANNULLED_STAGE]
    return sorted(items, key=lambda c: str(c.get("published_at") or ""))


def _person_name(node: dict) -> str:
    parts = [_text(node.get(key)) for key in ("lastName", "firstName", "middleName")]
    return " ".join(part for part in parts if part)


def _supplier(node: Any) -> tuple[str, str] | None:
    """Первый поставщик внутри сведений о договоре: наименование и ИНН. Вид поставщика у ЕИС
    разный (`legalEntityRF.EGRULInfo`, `individualPersonRF`, иностранные), общий признак — ИНН
    рядом с наименованием или ФИО."""

    if isinstance(node, list):
        for item in node:
            if found := _supplier(item):
                return found
        return None
    if not isinstance(node, dict):
        return None
    inn = re.sub(r"\D", "", _text(node.get("INN") or node.get("inn")))
    name = _text(node.get("fullName")) or _text(node.get("shortName")) or _person_name(node)
    if name and len(inn) in (10, 12):
        return name, inn
    for value in node.values():
        if isinstance(value, (dict, list)) and (found := _supplier(value)):
            return found
    return None


def _latest_contract_source(card: dict | None) -> dict:
    editions = [
        doc for doc in _as_list((card or {}).get("docs"))
        if isinstance(doc, dict) and doc.get("doc_type") == "contract" and isinstance(doc.get("source"), dict)
    ]
    if not editions:
        return {}

    def edition(doc: dict) -> tuple:
        source = doc["source"]
        try:
            number = int(_text(source.get("versionNumber") or source.get("version")) or 0)
        except ValueError:
            number = 0
        return number, str(doc.get("published_at") or "")

    return max(editions, key=edition)["source"]


# Этап контракта 44-ФЗ (`stage` списка Госплана) — словами, как в реестре контрактов ЕИС.
_CONTRACT_STAGES_44 = {
    "E": "Исполнение",
    "EC": "Исполнение завершено",
    "ET": "Исполнение прекращено",
}


def _contract_status(item: dict, source: dict, *, law: str) -> str:
    """Состояние договора словами: у 44-ФЗ — этап контракта, у 223-ФЗ — признак расторжения
    в последней редакции сведений (`termination`), иначе «Заключён»."""

    if law == "44":
        return _CONTRACT_STAGES_44.get(_text(item.get("stage")).upper(), "Заключён")
    if _text(source.get("termination")).lower() == "true":
        return "Расторгнут"
    return "Заключён"


def contract_winner(item: dict, card: dict | None, *, law: str) -> dict[str, Any]:
    """Договор по закупке — в том виде, в каком его давал реестр договоров ЕИС
    (`eis_registries.fetch_winner_contract`): `number`, `supplier`, `supplier_inn`, `price`,
    `concluded` («дд.мм.гггг»), `url`, `law`, а также состояние, срок исполнения и лот. `item` —
    элемент списка договоров Госплана, `card` — ответ `/fz44/contracts/{номер}` или
    `/fz223/contracts/{номер}`.

    Поставщика может не быть: у договоров 223-ФЗ его в открытых данных нет (сверено 16.12.2026 —
    13 договоров пяти закупок; 19.12.2026 — договор 59201519473260006370000 закупки 32616651940).
    До 19.12.2026 такой договор отбрасывался целиком, и СОВА не знала даже, что договор заключён
    (вопрос Bitrix24 по сделке 2092): теперь `supplier`/`supplier_inn` пустые, а наименование
    победителя даёт итоговый протокол (`tender_winner_service._from_protocols`)."""

    number = _text(item.get("reg_num"))
    source = _latest_contract_source(card)
    supplier = _supplier(source.get("suppliersInfo") or source.get("supplierInfo") or source.get("suppliers")
                         or source.get("supplier"))
    price_info = source.get("priceInfo") or {}
    price = _decimal(price_info.get("price") if isinstance(price_info, dict) else None)
    if price is None:
        price = _decimal(source.get("price")) or _decimal(item.get("price"))
    concluded = _date_only(source.get("signDate") or source.get("contractDate"))
    template = _CONTRACT_CARD_44 if law == "44" else _CONTRACT_CARD_223
    execution = source.get("executionPeriod") if isinstance(source.get("executionPeriod"), dict) else {}
    return {
        "number": number,
        "supplier": supplier[0] if supplier else None,
        "supplier_inn": supplier[1] if supplier else None,
        "price": float(price) if price is not None else None,
        "concluded": concluded,
        "url": template.format(number=number),
        "law": law,
        "status": "Действующая",
        "contract_status": _contract_status(item, source, law=law),
        "execution_end": _date_only(
            source.get("endExecutionDate") or execution.get("endDate") or item.get("exe_end")
        ),
        "lot": _text(source.get("lotNum")) or None,
        "published": _utc_stamp(item.get("published_at")),
    }


def _utc_stamp(value: Any) -> str | None:
    """Время Госплана без пояса (`published_at`) — UTC; с поясом — как есть."""

    parsed = _parse(value)
    if isinstance(parsed, datetime) and parsed.tzinfo is None:
        return zoned_stamp(parsed.replace(tzinfo=timezone.utc).isoformat())
    return zoned_stamp(value)


# --- 44-ФЗ ----------------------------------------------------------------------------------

# Кто размещает закупку (`responsibleRole`) — подписи, как на сайте ЕИС.
_ROLES_44 = {
    "CU": "Заказчик",
    "OCU": "Заказчик, осуществляющий закупки в соответствии с ч. 5 ст. 15 Закона № 44-ФЗ",
    "RA": "Уполномоченный орган",
    "AI": "Уполномоченное учреждение",
    "OA": "Организация, осуществляющая полномочия заказчика",
    "CS": "Специализированная организация",
}

# Сроки процедуры 44-ФЗ (`procedureInfo`) — подписи сайта ЕИС; по их началу даты находит
# `eis_card_dates.CARD_DATE_FIELDS`.
_PROCEDURE_44 = (
    ("biddingDate", "Дата проведения процедуры подачи предложений о цене контракта либо о сумме цен единиц товара, работы, услуги"),
    ("firstPartsDate", "Дата окончания срока рассмотрения и оценки первых частей заявок"),
    ("secondPartsDate", "Дата окончания срока рассмотрения и оценки вторых частей заявок"),
    ("summarizingDate", "Дата подведения итогов определения поставщика (подрядчика, исполнителя)"),
)

# Вид протокола 44-ФЗ по типу документа (`epProtocolEOK2020Final` и т.п.): названия вида в XML
# нет, а по нему отслеживание отличает итоговый протокол («итог» в названии).
_PROTOCOL_KINDS_44 = (
    ("Final", "Протокол подведения итогов определения поставщика (подрядчика, исполнителя)"),
    ("SubmitOffers", "Протокол подачи ценовых предложений"),
    ("FirstSections", "Протокол рассмотрения и оценки первых частей заявок"),
    ("SecondSections", "Протокол рассмотрения и оценки вторых частей заявок"),
    ("Evasion", "Протокол об уклонении участника закупки от заключения контракта"),
    ("Deviation", "Протокол об уклонении участника закупки от заключения контракта"),
    ("Cancel", "Протокол об отмене протокола"),
)


def protocol_kind_44(doc_type: str) -> str:
    for marker, name in _PROTOCOL_KINDS_44:
        if marker.lower() in doc_type.lower():
            return name
    return f"Протокол ({doc_type})" if doc_type else "Протокол"


def _is_protocol_44(doc_type: str) -> bool:
    return "protocol" in doc_type.lower()


def _is_notice_44(doc_type: str) -> bool:
    lowered = doc_type.lower()
    return "notification" in lowered and "cancel" not in lowered


def latest_notice_44(purchase: dict | None) -> dict | None:
    """Последняя редакция извещения из `docs` ответа о закупке 44-ФЗ (`None` — её там нет)."""

    docs = [doc for doc in _as_list((purchase or {}).get("docs")) if isinstance(doc, dict)]
    notices = [doc for doc in docs if _is_notice_44(str(doc.get("doc_type") or "")) and doc.get("source")]
    return max(notices, key=_version_44) if notices else None


def _version_44(doc: dict) -> tuple:
    source = doc.get("source") or {}
    try:
        version = int(_text(source.get("versionNumber")) or 0)
    except ValueError:
        version = 0
    return version, str(doc.get("published_at") or "")


def _percent(value: Any) -> str | None:
    amount = _decimal(value)
    if amount is None:
        return None
    text = f"{amount.normalize():f}".replace(".", ",")
    return f"{text} %"


def _account(node: dict | None) -> str:
    """Реквизиты счёта как на сайте ЕИС: «p/c …, л/c …, БИК …, <банк>, к/c …»."""

    node = node or {}
    parts = [
        f"p/c {_text(node.get('settlementAccount'))}" if node.get("settlementAccount") else "",
        f"л/c {_text(node.get('personalAccount'))}" if node.get("personalAccount") else "",
        f"БИК {_text(node.get('bik'))}" if node.get("bik") else "",
        _text(node.get("creditOrgName")),
        f"к/c {_text(node.get('corrAccountNumber'))}" if node.get("corrAccountNumber") else "",
    ]
    return ", ".join(part for part in parts if part)


def _guarantee(fields: list[tuple[str, str]], prefix: str, node: dict | None, labels: tuple[str, str, str, str]) -> None:
    """Обеспечение заявки, исполнения контракта или гарантийных обязательств: подписи сайта ЕИС
    (требуется, размер, порядок, реквизиты). Узла нет — «Нет»: в XML 44-ФЗ необязательное
    обеспечение просто не указывается."""

    required, size, order, account = labels
    if not isinstance(node, dict):
        _add(fields, f"{prefix}{required}", "Нет")
        return
    _add(fields, f"{prefix}{required}", "Да")
    amount, part = _money(node.get("amount")), _percent(node.get("part"))
    _add(fields, f"{prefix}{size}", " ".join(filter(None, (amount, f"({part})" if amount and part else part))))
    _add(fields, f"{prefix}{order}", node.get("procedureInfo"))
    _add(fields, f"{prefix}{account}", _account(node.get("account")))


_APPLICATION_GUARANTEE = (
    "Требуется обеспечение заявки",
    "Размер обеспечения заявки",
    "Порядок внесения денежных средств в качестве обеспечения заявки на участие в закупке, а также условия гарантии",
    "Реквизиты счета для учета операций со средствами, поступающими заказчику",
)
_CONTRACT_GUARANTEE = (
    "Требуется обеспечение исполнения контракта",
    "Размер обеспечения исполнения контракта",
    "Порядок предоставления обеспечения исполнения контракта, требования к обеспечению",
    "Платежные реквизиты для обеспечения исполнения контракта",
)
_WARRANTY_GUARANTEE = (
    "Требуется обеспечение гарантийных обязательств",
    "Размер обеспечения гарантийных обязательств",
    "Порядок предоставления обеспечения гарантийных обязательств, требования к обеспечению",
    "Платежные реквизиты для обеспечения гарантийных обязательств",
)


def _objects_44(info: dict) -> CardTable:
    """«Объект закупки»: позиции с кодом ОКПД2/КТРУ. Отдельная таблица (не «Список лотов»):
    код первой позиции не должен подменять ОКПД2 закупки (`fill_gaps_from_card` берёт его из лотов)."""

    table = CardTable(
        title="Объект закупки",
        headers=["Наименование товара, работы, услуги", "Код позиции", "Количество", "Единица измерения", "Цена за единицу", "Стоимость"],
    )
    objects = ((info.get("purchaseObjectsInfo") or {}).get("notDrugPurchaseObjectsInfo") or {}).get("purchaseObject")
    for item in _as_list(objects):
        if not isinstance(item, dict):
            continue
        code = _text((item.get("KTRU") or {}).get("code")) or _text((item.get("OKPD2") or {}).get("OKPDCode"))
        quantity = _decimal((item.get("quantity") or {}).get("value"))
        table.rows.append([
            _text(item.get("name")),
            code,
            f"{quantity.normalize():f}".replace(".", ",") if quantity is not None else "",
            _text((item.get("OKEI") or {}).get("name")),
            _money(item.get("price")) or "",
            _money(item.get("sum")) or "",
        ])
    table.rows = table.rows[:MAX_TABLE_ROWS]
    return table


def card_44(
    purchase: dict,
    notification: dict | None = None,
    protocols: Any = None,
    clarifications: Any = None,
    contracts: list[dict] | None = None,
) -> TenderCard | None:
    """Карточка закупки 44-ФЗ: `/fz44/purchases/{номер}` (этап, ИНН заказчиков и все документы
    закупки в `docs`), извещение (последняя редакция; если не передано — из `docs`), разъяснения
    и договоры. `None` — извещения нет."""

    docs = [doc for doc in _as_list((purchase or {}).get("docs")) if isinstance(doc, dict)]
    notices = sorted((doc for doc in docs if _is_notice_44(str(doc.get("doc_type") or ""))), key=_version_44)
    latest_doc = notification if isinstance(notification, dict) and notification.get("source") else (notices[-1] if notices else None)
    if latest_doc is None:
        return None
    source = latest_doc.get("source") or {}
    common = source.get("commonInfo") or {}
    info = source.get("notificationInfo") or {}
    number = _text(common.get("purchaseNumber")) or _text(purchase.get("purchase_number"))
    responsible = source.get("purchaseResponsibleInfo") or {}
    org = responsible.get("responsibleOrgInfo") or {}
    role = _text(responsible.get("responsibleRole"))
    contact_info = responsible.get("responsibleInfo") or {}

    requirements = [
        item for item in _as_list((info.get("customerRequirementsInfo") or {}).get("customerRequirementInfo")) if isinstance(item, dict)
    ]
    conditions = (requirements[0].get("contractConditionsInfo") or {}) if requirements else {}

    about: list[tuple[str, str]] = []
    _add(about, "Способ определения поставщика (подрядчика, исполнителя)", (common.get("placingWay") or {}).get("name"))
    etp = common.get("ETP") or {}
    _add(about, _ETP_NAME, etp.get("name"))
    _add(about, _ETP_URL, etp.get("url"))
    _add(about, "Размещение осуществляет", " ".join(filter(None, (_ROLES_44.get(role, role), _text(org.get("fullName"))))))
    _add(about, "Наименование объекта закупки", common.get("purchaseObjectInfo"))
    _add(about, "Этап закупки", _stage(STAGES_44, purchase.get("stage")))
    _add(about, "Сведения о связи с позицией плана-графика", (conditions.get("tenderPlan2020Info") or {}).get("position2020Number"))
    _add(about, "Редакция извещения", source.get("versionNumber"))

    contacts: list[tuple[str, str]] = []
    _add(contacts, "Организация, осуществляющая размещение", org.get("fullName"))
    _add(contacts, "Почтовый адрес", contact_info.get("orgPostAddress") or org.get("postAddress"))
    _add(contacts, "Место нахождения", contact_info.get("orgFactAddress") or org.get("factAddress"))
    _add(contacts, "Ответственное должностное лицо", _person(contact_info.get("contactPersonInfo")))
    _add(contacts, "Адрес электронной почты", contact_info.get("contactEMail"))
    _add(contacts, "Номер контактного телефона", contact_info.get("contactPhone"))
    _add(contacts, "Дополнительная информация", contact_info.get("addInfo"))

    # Заказчик: наименование — из требований заказчика; ИНН — из реестровых данных закупки
    # (`customers`), только если заказчик один (у совместной закупки порядок ИНН и наименований не
    # связан); адрес — только если размещает сам заказчик (иначе это адрес уполномоченного органа).
    inns = [_text(inn) for inn in _as_list(purchase.get("customers")) if _text(inn)]
    whom: list[tuple[str, str]] = []
    names = [_text((item.get("customer") or {}).get("fullName")) for item in requirements]
    names = [name for name in names if name]
    for name in names:
        _add(whom, "Наименование заказчика", name)
    if len(names) <= 1 and len(inns) == 1:
        _add(whom, "ИНН", inns[0])
    if role == "CU" and (not inns or _text(org.get("INN")) in inns):
        _add(whom, "Почтовый адрес", org.get("postAddress"))
        _add(whom, "Место нахождения", org.get("factAddress"))
        _add(whom, "КПП", org.get("KPP"))

    procedure_info = info.get("procedureInfo") or {}
    collecting = procedure_info.get("collectingInfo") or {}
    procedure: list[tuple[str, str]] = []
    _add(procedure, "Дата и время начала срока подачи заявок", zoned_stamp(collecting.get("startDT")))
    _add(procedure, "Дата и время окончания срока подачи заявок", zoned_stamp(collecting.get("endDT")))
    for key, label in _PROCEDURE_44:
        _add(procedure, label, zoned_stamp(procedure_info.get(key)))

    price_info = (info.get("contractConditionsInfo") or {}).get("maxPriceInfo") or {}
    price: list[tuple[str, str]] = []
    formula = _text(price_info.get("isContractPriceFormula")) == "true"
    amount = _money(price_info.get("maxPrice"), _text((price_info.get("currency") or {}).get("code")) or "RUB")
    _add(price, "Максимальное значение цены контракта" if formula else "Начальная (максимальная) цена контракта", amount)
    _add(price, "Валюта", (price_info.get("currency") or {}).get("name"))
    _add(price, "Формула цены контракта", requirements[0].get("contractPriceFormula") if requirements else None)
    codes = [_text((item.get("contractConditionsInfo") or {}).get("IKZInfo", {}).get("purchaseCode")) for item in requirements]
    _add(price, "Идентификационный код закупки (ИКЗ)", "; ".join(dict.fromkeys(code for code in codes if code)))

    # Обеспечение — разделами, как на сайте ЕИС; у совместной закупки — по заказчикам.
    application: list[tuple[str, str]] = []
    execution: list[tuple[str, str]] = []
    many = len(requirements) > 1
    for index, item in enumerate(requirements, start=1):
        prefix = f"Заказчик {index}: " if many else ""
        _guarantee(application, prefix, item.get("applicationGuarantee"), _APPLICATION_GUARANTEE)
        _guarantee(execution, prefix, item.get("contractGuarantee"), _CONTRACT_GUARANTEE)
        if isinstance(item.get("provisionWarranty"), dict):
            _guarantee(execution, prefix, item.get("provisionWarranty"), _WARRANTY_GUARANTEE)

    warranty: list[tuple[str, str]] = []
    warranty_info = (requirements[0].get("warrantyInfo") or {}) if requirements else {}
    if warranty_info:
        _add(warranty, "Требуется гарантия качества товара, работы, услуги", "Да")
        _add(warranty, "Срок, на который предоставляется гарантия и (или) требования к объему предоставления гарантий качества товара, работы, услуги", warranty_info.get("warrantyTerm"))
        _add(warranty, "Информация о требованиях к гарантийному обслуживанию товара", warranty_info.get("warrantyServiceRequirement"))
        _add(warranty, "Требования к гарантии производителя товара", warranty_info.get("manufacturersWarrantyRequirement"))

    terms: list[tuple[str, str]] = []
    plan = (conditions.get("contractExecutionPaymentPlan") or {}).get("contractExecutionTermsInfo") or {}
    fixed = plan.get("notRelativeTermsInfo") or {}
    _add(terms, "Дата начала исполнения контракта", _date_only(fixed.get("startDate")))
    _add(terms, "Срок исполнения контракта", _date_only(fixed.get("endDate")))

    places: list[str] = []
    for item in requirements:
        delivery = (item.get("contractConditionsInfo") or {}).get("deliveryPlacesInfo") or {}
        for place in _as_list(delivery.get("byGARInfo")):
            if isinstance(place, dict):
                places.append(", ".join(filter(None, (_text((place.get("GARInfo") or {}).get("GARAddress")), _text(place.get("deliveryPlace"))))))
        for place in _as_list(delivery.get("deliveryPlace")):
            places.append(_text(place))
    contract: list[tuple[str, str]] = []
    _add(contract, "Место поставки товара, выполнения работы или оказания услуги", "; ".join(dict.fromkeys(p for p in places if p)))

    preferences = [
        _text((item.get("preferenseRequirementInfo") or {}).get("name"))
        for item in _as_list((info.get("preferensesInfo") or {}).get("preferenseInfo"))
        if isinstance(item, dict)
    ]
    demands = [
        _text((item.get("preferenseRequirementInfo") or {}).get("name"))
        for item in _as_list((info.get("requirementsInfo") or {}).get("requirementInfo"))
        if isinstance(item, dict)
    ]
    participants: list[tuple[str, str]] = []
    _add(participants, "Преимущества", "; ".join(p for p in preferences if p) or "Не установлены")
    _add(participants, "Требования к участникам", " ".join(f"{i}. {d}" for i, d in enumerate((d for d in demands if d), start=1)))

    card = TenderCard(source=SOURCE)
    card.sections = [
        section
        for section in (
            _section("Общая информация о закупке", about),
            _section("Контактная информация", contacts),
            _section("Сведения о заказчике", whom),
            _section("Информация о процедуре закупки", procedure),
            _section("Начальная (максимальная) цена контракта", price),
            _section("Информация о сроках исполнения контракта и источниках финансирования", terms),
            _section("Обеспечение заявки", application),
            _section("Обеспечение исполнения контракта", execution),
            _section("Требования к гарантии качества товара, работы, услуги", warranty),
            _section("Условия контракта", contract),
            _section("Преимущества, требования к участникам", participants),
        )
        if section is not None
    ]
    objects = _objects_44(info)
    if objects.rows:
        card.tables["objects"] = objects
    card.tables["changes"] = _changes_44(docs, source, number, clarifications)
    card.tables["protocols"] = _protocols_44(docs, protocols)
    files = _files_by_name(
        (protocol_name_44(doc), protocol_files_44(doc, protocol_name_44(doc))) for doc in _protocol_docs_44(docs, protocols)
    )
    if files:
        card.files["protocols"] = files
    if contracts is not None:
        card.tables["contracts"] = contracts_table(contracts, kind="Контракт", title="Сведения о контрактах", count_editions=False)

    href = _text(common.get("href")) or f"{BASE_URL}/epz/order/notice/ea20/view/common-info.html?regNumber={number}"
    card.tab_urls["common"] = href
    if "common-info.html" in href:
        card.tab_urls["protocols"] = href.replace("common-info.html", "supplier-results.html")
        card.tab_urls["changes"] = href.replace("common-info.html", "documents.html")
    return card


def _changes_44(docs: list[dict], notice: dict, number: str, clarifications: Any) -> CardTable:
    """Редакции извещения (одной строкой с номером последней) и разъяснения положений извещения."""

    table = CardTable(title="Изменения и разъяснения", headers=[*_DOC_HEADERS, "Описание"])
    common = notice.get("commonInfo") or {}
    table.rows.append([
        f"Извещение о проведении закупки №{number}",
        _text(notice.get("versionNumber")) or "1",
        "Действующая",
        zoned_stamp(common.get("publishDTInEIS")) or "",
        _text((notice.get("modificationInfo") or {}).get("info")),
    ])
    for item in _clarification_docs(docs, clarifications):
        source = item.get("source") or {}
        common = source.get("commonInfo") or {}
        stamp = zoned_stamp(common.get("publishDTInEIS")) or zoned_stamp(item.get("published_at")) or ""
        name = f"Разъяснение положений извещения №{_text(common.get('docNumber')) or _text(source.get('id'))}"
        table.rows.append([name, _text(source.get("versionNumber")) or "1", "Действующая", stamp, _text(source.get("requestInfo") or source.get("topic"))[:1000]])
    table.rows = table.rows[:MAX_TABLE_ROWS]
    return table


def _clarification_docs(docs: list[dict], clarifications: Any) -> list[dict]:
    """Разъяснения: ответ `/clarifications` (список документов или объект с ними), иначе — из `docs`."""

    found: list[dict] = []
    if isinstance(clarifications, dict):
        clarifications = clarifications.get("docs") if "docs" in clarifications else [clarifications]
    for item in _as_list(clarifications):
        if isinstance(item, dict) and item.get("source"):
            found.append(item)
    if not found:
        found = [doc for doc in docs if "clarification" in str(doc.get("doc_type") or "").lower()]
    return sorted(found, key=lambda d: str(d.get("published_at") or ""))


def _protocols_44(docs: list[dict], protocols: Any) -> CardTable:
    """«Протоколы»: из `docs` закупки (там все протоколы, проверено на 0818500000826003930) и
    из ответа `/protocols`, если он передан. Прежние редакции протокола — «Недействующая»."""

    table = CardTable(title="Протоколы", headers=["", *_DOC_HEADERS])
    rows = _protocol_docs_44(docs, protocols)
    latest: dict[str, tuple] = {}
    for doc in rows:
        name = protocol_name_44(doc)
        latest[name] = max(latest.get(name, (0, "")), _version_44(doc))
    for doc in rows:
        source = doc.get("source") or {}
        common = source.get("commonInfo") or {}
        name = protocol_name_44(doc)
        table.rows.append([
            "",
            name,
            _text(source.get("versionNumber")) or "1",
            "Действующая" if _version_44(doc) == latest[name] else "Недействующая",
            zoned_stamp(common.get("publishDTInEIS")) or zoned_stamp(doc.get("published_at")) or "",
        ])
    table.rows = table.rows[:MAX_TABLE_ROWS]
    return table


def _protocol_docs_44(docs: list[dict], protocols: Any) -> list[dict]:
    """Протоколы закупки 44-ФЗ без повторов (каждая редакция — отдельно), по времени размещения."""

    found: dict[str, dict] = {}
    extra = protocols.get("docs") if isinstance(protocols, dict) and "docs" in protocols else protocols
    for doc in [*docs, *_as_list(extra)]:
        if not isinstance(doc, dict) or not _is_protocol_44(str(doc.get("doc_type") or "")):
            continue
        source = doc.get("source") or {}
        key = f"{_text(source.get('id'))}|{_text(source.get('versionNumber'))}|{doc.get('doc_type')}"
        found.setdefault(key, doc)
    return sorted(found.values(), key=lambda d: str(d.get("published_at") or ""))


def _files_by_name(items) -> dict[str, list[str]]:
    """Название протокола (как в таблице «Протоколы») → ссылки на его файлы, всех редакций (16.12.2026,
    раздел 199). По ним отслеживание узнаёт файл уже известного протокола и не сообщает о нём как о
    новом протоколе второй раз (`tender_monitor_service._protocol_file_urls`)."""

    out: dict[str, list[str]] = {}
    for name, refs in items:
        urls = out.setdefault(name, [])
        urls.extend(ref.url for ref in refs if ref.url not in urls)
    return {name: urls for name, urls in out.items() if urls}


def protocol_name_44(doc: dict) -> str:
    source = doc.get("source") or {}
    number = _text((source.get("commonInfo") or {}).get("docNumber"))
    kind = protocol_kind_44(str(doc.get("doc_type") or ""))
    return f"{kind} №{number}" if number else kind


__all__ = [
    "SOURCE",
    "STAGES_223",
    "STAGES_44",
    "card_223",
    "card_44",
    "latest_notice_44",
    "protocol_name_44",
    "contract_winner",
    "contracts_table",
    "live_contracts",
    "local_stamp",
    "protocol_name",
    "zoned_stamp",
]
