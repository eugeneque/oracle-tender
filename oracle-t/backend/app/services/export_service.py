"""Выгрузка тендеров в Excel (раздел 5.7 ТЗ).

Один лист со сводной информацией по выбранному периоду/фильтру, 19 обязательных полей
Приложения D, автофильтр в заголовках, закреплённая шапка, условное форматирование по сроку
подачи и по проценту победителя, гиперссылки на закупку.

Почему `openpyxl` в режиме обычной (не write-only) книги: условное форматирование,
`freeze_panes` и `auto_filter` в write-only режиме недоступны, а объём выгрузки — тысячи
строк, а не миллионы; на 5401 тендере файл собирается за секунды и укладывается в
требование «не более 30 секунд» (REQ-5.7-12) с большим запасом.

Пороги цвета для процента победителя намеренно совпадают с интерфейсом (80/50 — раздел 5.6
ТЗ): отчёт и экран должны красить одну и ту же цифру одинаково, иначе выгрузку перестают
считать достоверной.
"""

from __future__ import annotations

import io
from copy import copy
from datetime import date, datetime, timezone
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.timezones import MOSCOW_TZ
from app.models.ai_profile import AiProfileScore
from app.models.bitrix_deal import BitrixDealLink
from app.models.analysis import WinPercentage
from app.models.log import LogLevel
from app.models.manufacturer import Manufacturer
from app.models.region import FederalDistrict, Region, RegionResponsible
from app.models.tender import Tender
from app.models.tender_tag import TenderTag, TenderTagLink
from app.models.user import User
from app.core.timezones import now_msk
from app.services.audit import log_action
from app.services.tender_service import TenderFilters, feed_sources_by_tender, list_tenders

# Порядок колонок — Приложение D ТЗ, 19 полей, плюс «Название конкурса» перед «Тип конкурса»
# (08.12.2026, решение пользователя: «отсутствует столбец „Название конкурса“, а он нужен, есть только
# тип»). Номера колонок в коде не пишем — берём по названию (`_col`), чтобы вставка ничего не сдвинула.
# (заголовок, ширина колонки)
COLUMNS: list[tuple[str, int]] = [
    ("Статус", 16),
    ("Начало приёма заявок", 20),
    ("Окончание приёма заявок", 22),
    ("Осталось дней", 14),
    ("Месяц", 10),
    ("Сумма", 18),
    ("Валюта", 9),
    ("Название конкурса", 60),
    ("Тип конкурса", 22),
    ("Способ закупки", 24),
    ("Организатор", 40),
    ("ФО", 26),
    ("Регион организатора", 22),
    ("Регион поставки", 22),
    ("Ответственный за регион", 24),
    ("Руководитель ответственный за регион", 30),
    ("Наименование ЭТП", 20),
    ("Ссылка", 34),
    ("ID сделки", 20),
    ("Комментарий", 60),
]

# Дополнительные колонки, идущие ПОСЛЕ обязательных девятнадцати (Приложение D ТЗ,
# добавлены 03.09.2026). Порядок обязательных при этом не меняется — заказчик сверяет
# выгрузку с приложением по позициям.
EXTRA_COLUMNS: list[tuple[str, int]] = [
    ("AI-оценка", 12),
    ("Вердикт", 22),
    ("Этап", 18),
    ("Ответственный за тендер", 24),
    # Процент соответствия характеристик (раздел 5.5.2) — не главная метрика с 03.09.2026,
    # но из выгрузки не убирается: по нему в отделе сравнивают приборы.
    ("% соответствия МИРТЕК", 18),
    # НМЦК с НДС и без НДС из документации (12.11.2026, раздел 106 ARCHITECTURE.md): «Сумма»
    # площадки не говорит, с НДС она или без. Досчитанная цена — та же колонка, пометка «расчётно»
    # есть только в карточке.
    ("НМЦК с НДС", 18),
    ("НМЦК без НДС", 18),
    # Победитель завершённой закупки (01.12.2026, раздел 148): договор в ЕИС или итоговый протокол.
    ("Победитель", 36),
    ("ИНН победителя", 14),
    ("Цена победителя", 18),
    # Что видно в карточке и в списке Совы, но в файл не попадало (08.12.2026): номер закупки
    # («ID сделки» с этого дня — сделка Bitrix24, как и задумано Приложением D), дата размещения
    # (по ней фильтруют период, а в файле был только «Месяц»), код ОКПД2, решение модели, теги
    # и все ресурсы, где закупка нашлась (канал «Все» схлопывает дубли каналов в одну строку).
    ("Номер закупки", 22),
    ("Дата размещения", 14),
    ("ОКПД2", 14),
    ("Отбор ИИ", 14),
    ("Теги", 24),
    ("Где нашлась", 28),
]

def _col(title: str) -> int:
    """Номер колонки (с 1) по заголовку."""

    return [t for t, _ in COLUMNS + EXTRA_COLUMNS].index(title) + 1


# Длинный текст — с переносом строк.
_WRAPPED = frozenset(_col(t) for t in ("Название конкурса", "Организатор", "Комментарий"))

# Номер колонки итоговой AI-оценки — по ней идёт условное форматирование (раздел 5.7 ТЗ).
AI_SCORE_COLUMN = len(COLUMNS) + 1
_EXTRA_TITLES = [title for title, _ in EXTRA_COLUMNS]
WIN_PERCENTAGE_COLUMN = len(COLUMNS) + _EXTRA_TITLES.index("% соответствия МИРТЕК") + 1
PRICE_VAT_COLUMNS = tuple(len(COLUMNS) + _EXTRA_TITLES.index(t) + 1 for t in ("НМЦК с НДС", "НМЦК без НДС"))
WINNER_PRICE_COLUMN = len(COLUMNS) + _EXTRA_TITLES.index("Цена победителя") + 1

AI_RELEVANT_LABELS = {True: "Подобрано", False: "Отклонено", None: "Не проверено"}

# Строка, с которой начинаются данные: 1-3 — шапка файла (название, дата, период),
# 4 — пустая, 5 — заголовки таблицы, 6 — первая запись.
HEADER_ROW = 5
FIRST_DATA_ROW = HEADER_ROW + 1

VERDICT_LABELS_XLSX = {
    "go": "ИДТИ",
    "go_with_reservations": "ИДТИ С ОГОВОРКАМИ",
    "no_go": "НЕ ИДТИ",
}
STAGE_LABELS_XLSX = {
    "ai_selected": "Новая",
    "under_review": "На проверке",
    "application_submitted": "Заявка подана",
    "won": "Выиграли",
    "lost": "Проиграли",
    "rejected": "Отклонён",
}
STATUS_LABELS = {
    "collecting_bids": "Сбор заявок",
    "evaluation": "Оценка",
    "completed": "Завершено",
    "cancelled": "Отменено",
}
TENDER_TYPE_LABELS = {
    "supply_only": "Поставка ИПУ",
    "complex": "Комплекс (ПУ + работы)",
    "works_only": "Работы (СМР и ПНР)",
    "reverification": "Переповерка",
    "other": "Прочее",
}
MONTH_NAMES = (
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
)

_HEADER_FILL = PatternFill("solid", fgColor="FF1F2937")
_TITLE_FONT = Font(bold=True, size=14)
_HEADER_FONT = Font(bold=True, color="FFFFFFFF")
_THIN = Side(style="thin", color="FFD9D9D9")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

# Заливки условного форматирования — те же смыслы, что и цвета в интерфейсе.
_FILL_GREEN = PatternFill("solid", fgColor="FFC6EFCE")
_FILL_YELLOW = PatternFill("solid", fgColor="FFFFEB9C")
_FILL_RED = PatternFill("solid", fgColor="FFFFC7CE")
_FONT_GREEN = Font(color="FF006100")
_FONT_YELLOW = Font(color="FF9C6500")
_FONT_RED = Font(color="FF9C0006")


def _days_left(application_end: datetime | None) -> int | None:
    """Дней до окончания приёма заявок по календарным датам.

    Сравниваются именно даты, а не полные метки времени: иначе дедлайн «сегодня в 18:00»
    после полуночи показывал бы -1, хотя заявку ещё принимают. Та же логика, что во
    фронтенде (`utils/format.ts::daysLeft`) — расхождение отчёта с экраном недопустимо.
    """

    if application_end is None:
        return None
    # Календарные даты — московские (17.12.2026, раздел 226), как в карточке: срок «12.01 в
    # 01:00 по Москве» — это 12-е, а в UTC — ещё 11-е.
    today = datetime.now(MOSCOW_TZ).date()
    return (_moscow(application_end).date() - today).days


def _moscow(moment: datetime | None) -> datetime | None:
    """Время для ячейки Excel — московское и без пояса (Excel поясов не знает).

    Раньше пояс просто отбрасывался, и в ячейке оказывалось время в поясе сессии базы: на
    сервере с UTC сроки подачи в выгрузке были на 3 часа раньше, чем в карточке."""

    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(MOSCOW_TZ).replace(tzinfo=None)


def _month_label(publish_date: date | None) -> str | None:
    if publish_date is None:
        return None
    return MONTH_NAMES[publish_date.month - 1]


def _period_label(filters: TenderFilters) -> str:
    """Человекочитаемый период отбора для шапки файла (REQ-5.7-10).

    Приоритет у даты публикации: именно она отвечает на вопрос «за какой период отчёт».
    Если период не задан ни одним фильтром — так и пишем, чтобы никто не принял выгрузку
    за отчёт «за месяц».
    """

    def _fmt(value: date | None) -> str:
        return value.strftime("%d.%m.%Y") if value else "…"

    if filters.publish_date_from or filters.publish_date_to:
        return f"дата размещения с {_fmt(filters.publish_date_from)} по {_fmt(filters.publish_date_to)}"
    if filters.deadline_from or filters.deadline_to:
        return f"окончание приёма заявок с {_fmt(filters.deadline_from)} по {_fmt(filters.deadline_to)}"
    return "весь период (ограничение по датам не задано)"


def _load_reference_data(db: Session) -> tuple[dict, dict, dict]:
    """Справочники одним заходом: регионы, федеральные округа, ответственные.

    Тендеров в выгрузке тысячи, а регионов 89 — тянуть справочник на каждую строку значило
    бы получить тысячи лишних запросов.
    """

    regions = {row.code: row.name for row in db.scalars(select(Region))}
    districts = {row.code: row.name for row in db.scalars(select(FederalDistrict))}
    region_district = {row.code: row.federal_district_code for row in db.scalars(select(Region))}
    responsibles = {
        row.region_code: (row.responsible_name, row.manager_name)
        for row in db.scalars(select(RegionResponsible))
    }
    districts_by_region = {
        code: districts.get(district_code) for code, district_code in region_district.items()
    }
    return regions, districts_by_region, responsibles


def _tender_row(
    tender: Tender,
    *,
    regions: dict,
    districts_by_region: dict,
    responsibles: dict,
    deal_id: int | None = None,
) -> list:
    """Одна строка выгрузки в порядке Приложения D."""

    organizer_code = tender.region_organizer_code
    # Регион поставки: если не заполнен — дублируется регион организатора (Приложение D
    # и раздел 5.4 п.6 ТЗ). Подстановка делается здесь, а не в БД: пустое поле в базе
    # означает «не определено», и затирать это значение молчаливым дублем нельзя.
    delivery_code = tender.region_delivery_code or organizer_code
    responsible, manager = responsibles.get(organizer_code, (None, None))

    return [
        STATUS_LABELS.get(tender.shown_status or "", tender.shown_status),
        _moscow(tender.application_start),
        _moscow(tender.application_end),
        _days_left(tender.application_end),
        _month_label(tender.publish_date),
        float(tender.price) if tender.price is not None else None,
        tender.currency,
        tender.title,
        TENDER_TYPE_LABELS.get(tender.tender_type or "", tender.tender_type),
        tender.procurement_method,
        tender.organizer_name or tender.customer_name,
        districts_by_region.get(organizer_code),
        regions.get(organizer_code),
        regions.get(delivery_code),
        responsible,
        manager,
        tender.source.name if tender.source else None,
        tender.source_url,
        deal_id,
        tender.ai_comment,
    ]


def _ai_scores(db: Session, tender_ids: list) -> dict:
    """Текущие AI-оценки по тендерам — одним запросом на всю выгрузку, как и проценты."""

    if not tender_ids:
        return {}
    rows = db.execute(
        select(AiProfileScore.tender_id, AiProfileScore.overall_score, AiProfileScore.verdict)
        .where(
            AiProfileScore.tender_id.in_(tender_ids), AiProfileScore.is_current.is_(True)
        )
    ).all()
    return {tender_id: (overall, verdict) for tender_id, overall, verdict in rows}


def _assignee_names(db: Session, tenders: list[Tender]) -> dict:
    ids = [tender.assignee_id for tender in tenders if tender.assignee_id]
    if not ids:
        return {}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all())


def _deal_ids(db: Session, tender_ids: list) -> dict:
    """Сделки Bitrix24 по записям закупки — «ID сделки» Приложения D (08.12.2026). Раньше в
    колонку шёл номер закупки, а настоящей сделки в файле не было."""

    if not tender_ids:
        return {}
    rows = db.execute(
        select(BitrixDealLink.tender_id, BitrixDealLink.deal_id).where(
            BitrixDealLink.tender_id.in_(tender_ids), BitrixDealLink.deal_id.is_not(None)
        )
    ).all()
    return dict(rows)


def _tag_names(db: Session, tender_ids: list) -> dict:
    if not tender_ids:
        return {}
    names: dict = {}
    for tender_id, name in db.execute(
        select(TenderTagLink.tender_id, TenderTag.name)
        .join(TenderTag, TenderTag.id == TenderTagLink.tag_id)
        .where(TenderTagLink.tender_id.in_(tender_ids))
        .order_by(TenderTag.name)
    ).all():
        names.setdefault(tender_id, []).append(name)
    return {tender_id: ", ".join(items) for tender_id, items in names.items()}


def _win_percentages(db: Session, tender_ids: list) -> dict:
    """Процент победителя МИРТЕК по тендерам — одним запросом на всю выгрузку.

    В Приложении D этой колонки нет, но условное форматирование по проценту победителя
    требование 5.7-07 предписывает, а красить нечего, если числа в файле не будет. Поэтому
    колонка добавляется ПОСЛЕ девятнадцати обязательных — порядок Приложения D не ломается.
    """

    if not tender_ids:
        return {}
    rows = db.execute(
        select(WinPercentage.tender_id, WinPercentage.percentage)
        .join(Manufacturer, Manufacturer.id == WinPercentage.manufacturer_id)
        .where(
            WinPercentage.tender_id.in_(tender_ids),
            Manufacturer.is_mirtek.is_(True),
            WinPercentage.is_current.is_(True),
        )
    ).all()
    return {tender_id: percentage for tender_id, percentage in rows}


def build_tenders_workbook(
    db: Session,
    filters: TenderFilters,
    *,
    limit: int | None = None,
    sort_by: str = "publish_date",
    descending: bool = True,
) -> tuple[bytes, int]:
    """Собирает XLSX и возвращает (содержимое файла, число выгруженных строк).

    Строки и их порядок — `list_tenders`, как у списка на экране (08.12.2026): файл повторяет
    выдачу, а не собственный запрос, который однажды разойдётся с ней."""

    tenders = list_tenders(
        db,
        limit=limit if limit is not None else 1_000_000,
        sort_by=sort_by,
        descending=descending,
        filters=filters,
    )

    regions, districts_by_region, responsibles = _load_reference_data(db)
    tender_ids = [tender.id for tender in tenders]
    # Оценка и процент — у записи, где хранится разбор закупки (29.09.2026, tender_twins).
    from app.services.tender_twins import subject_ids

    subject_of = subject_ids(db, tender_ids)
    analysed = {tender_id: subject_of.get(tender_id, tender_id) for tender_id in tender_ids}
    by_subject_percentages = _win_percentages(db, list(set(analysed.values())))
    by_subject_scores = _ai_scores(db, list(set(analysed.values())))
    percentages = {
        tender_id: by_subject_percentages[subject]
        for tender_id, subject in analysed.items()
        if subject in by_subject_percentages
    }
    scores = {
        tender_id: by_subject_scores[subject]
        for tender_id, subject in analysed.items()
        if subject in by_subject_scores
    }
    assignees = _assignee_names(db, tenders)
    from app.services.tender_winner_service import winners_by_subject

    by_subject_winners = winners_by_subject(db, list(set(analysed.values())))
    deal_ids = _deal_ids(db, tender_ids)
    tags = _tag_names(db, tender_ids)
    found_in = feed_sources_by_tender(db, tenders)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Тендеры"

    # --- Шапка файла: название, дата формирования, период отбора (REQ-5.7-09, 5.7-10).
    sheet.cell(row=1, column=1, value="Sova — сводная выгрузка закупок").font = _TITLE_FONT
    sheet.cell(row=2, column=1, value="Дата формирования:")
    # МСК явно, а не по часам сервера: в Docker он обычно живёт в UTC, и дата
    # формирования отчёта разошлась бы с журналом на три часа (раздел 8 ТЗ).
    sheet.cell(row=2, column=2, value=now_msk().strftime("%d.%m.%Y %H:%M"))
    sheet.cell(row=3, column=1, value="Период отбора:")
    sheet.cell(row=3, column=2, value=_period_label(filters))
    for row in (2, 3):
        sheet.cell(row=row, column=1).font = Font(bold=True)

    # --- Заголовки таблицы.
    headers = [title for title, _ in COLUMNS] + [title for title, _ in EXTRA_COLUMNS]
    for index, title in enumerate(headers, start=1):
        cell = sheet.cell(row=HEADER_ROW, column=index, value=title)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        cell.border = _BORDER

    # --- Данные.
    number_formats = {
        _col("Начало приёма заявок"): "DD.MM.YYYY HH:MM",
        _col("Окончание приёма заявок"): "DD.MM.YYYY HH:MM",
        _col("Сумма"): "# ##0.00",
        _col("Дата размещения"): "DD.MM.YYYY",
        AI_SCORE_COLUMN: "0.0",
        WIN_PERCENTAGE_COLUMN: "0.0",
        **{column: "# ##0.00" for column in (*PRICE_VAT_COLUMNS, WINNER_PRICE_COLUMN)},
    }
    column_styles: dict = {}
    link_font = Font(color="FF0563C1", underline="single")
    for offset, tender in enumerate(tenders):
        row_number = FIRST_DATA_ROW + offset
        values = _tender_row(
            tender,
            regions=regions,
            districts_by_region=districts_by_region,
            responsibles=responsibles,
            deal_id=deal_ids.get(tender.id),
        )
        overall, verdict = scores.get(tender.id, (None, None))
        values.append(float(overall) if overall is not None else None)
        values.append(VERDICT_LABELS_XLSX.get(verdict or "", verdict))
        values.append(STAGE_LABELS_XLSX.get(tender.stage or "", tender.stage))
        values.append(assignees.get(tender.assignee_id) if tender.assignee_id else None)
        percentage = percentages.get(tender.id)
        values.append(float(percentage) if percentage is not None else None)
        vat = tender.price_vat or {}
        for key in ("price_with_vat", "price_without_vat"):
            values.append(float(vat[key]) if vat.get(key) else None)
        winner = by_subject_winners.get(analysed[tender.id]) or {}
        values.append(winner.get("name"))
        values.append(winner.get("inn"))
        values.append(float(winner["price"]) if winner.get("price") is not None else None)
        values.append(tender.display_number)
        values.append(tender.publish_date)
        values.append(tender.okpd2_code)
        values.append(AI_RELEVANT_LABELS.get(tender.ai_relevant))
        values.append(tags.get(tender.id))
        sources = found_in.get(tender.id) or ([tender.source] if tender.source else [])
        values.append(", ".join(dict.fromkeys(source.name for source in sources)) or None)

        for index, value in enumerate(values, start=1):
            cell = sheet.cell(row=row_number, column=index, value=value)
            proto = column_styles.get(index)
            if proto is not None:
                # Оформление ячеек колонки одинаковое — копируется готовое (09.12.2026,
                # раздел 175): новый `Alignment` на каждую ячейку openpyxl заново хеширует и
                # ищет в таблице стилей — 5 из 8,5 с выгрузки на тысяче закупок.
                cell._style = copy(proto)
                continue
            cell.border = _BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=index in _WRAPPED)
            # Даты и деньги — форматами ячеек, а не строками: иначе в Excel по ним нельзя ни
            # отсортировать, ни посчитать итог.
            if index in number_formats:
                cell.number_format = number_formats[index]
            column_styles[index] = copy(cell._style)

        # Гиперссылка на закупку (REQ-5.7-08) — на самой ячейке со ссылкой.
        if tender.source_url:
            link_cell = sheet.cell(row=row_number, column=_col("Ссылка"))
            link_cell.hyperlink = tender.source_url
            link_cell.value = "Открыть закупку"
            link_cell.font = link_font

    last_row = max(FIRST_DATA_ROW + len(tenders) - 1, FIRST_DATA_ROW)

    # --- Ширины колонок и высота строки заголовков.
    for index, (_, width) in enumerate(COLUMNS + EXTRA_COLUMNS, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[HEADER_ROW].height = 34

    # --- Автофильтр в заголовках (REQ-5.7-04) и закрепление шапки (REQ-5.7-05).
    last_column = get_column_letter(len(headers))
    sheet.auto_filter.ref = f"A{HEADER_ROW}:{last_column}{last_row}"
    sheet.freeze_panes = f"A{FIRST_DATA_ROW}"

    if tenders:
        _apply_conditional_formatting(sheet, last_row=last_row)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue(), len(tenders)


def _apply_conditional_formatting(sheet, *, last_row: int) -> None:
    """Условное форматирование: срок подачи, AI-оценка и процент соответствия
    (REQ-5.7-06, 5.7-07; раздел 5.7 ТЗ в редакции 03.09.2026 — цвет по `overall_score`).

    Правила именно условные, а не «покрасить ячейку при генерации»: пользователь правит
    выгрузку руками и пересортировывает её, и заливка должна следовать за значением, а не
    оставаться на месте.
    """

    # Осталось дней: меньше 5 — красный, 5-14 — жёлтый. Отрицательные значения (срок вышел)
    # попадают в первое правило и тоже краснеют, что верно по смыслу.
    days_column = get_column_letter(_col("Осталось дней"))
    days_range = f"{days_column}{FIRST_DATA_ROW}:{days_column}{last_row}"
    sheet.conditional_formatting.add(
        days_range,
        CellIsRule(operator="lessThan", formula=["5"], fill=_FILL_RED, font=_FONT_RED),
    )
    sheet.conditional_formatting.add(
        days_range,
        CellIsRule(
            operator="between", formula=["5", "14"], fill=_FILL_YELLOW, font=_FONT_YELLOW
        ),
    )

    # Пороги те же, что в интерфейсе (раздел 5.6 ТЗ): зелёный ≥80, жёлтый 50-80, красный
    # ниже. Красятся обе процентные колонки — главная метрика и процент соответствия.
    for column_index in (AI_SCORE_COLUMN, WIN_PERCENTAGE_COLUMN):
        column = get_column_letter(column_index)
        percent_range = f"{column}{FIRST_DATA_ROW}:{column}{last_row}"
        sheet.conditional_formatting.add(
            percent_range,
            CellIsRule(
                operator="greaterThanOrEqual", formula=["80"], fill=_FILL_GREEN, font=_FONT_GREEN
            ),
        )
        sheet.conditional_formatting.add(
            percent_range,
            CellIsRule(
                operator="between", formula=["50", "79.999"], fill=_FILL_YELLOW, font=_FONT_YELLOW
            ),
        )
        sheet.conditional_formatting.add(
            percent_range,
            CellIsRule(operator="lessThan", formula=["50"], fill=_FILL_RED, font=_FONT_RED),
        )


def export_tenders(
    db: Session,
    filters: TenderFilters,
    actor: User,
    *,
    limit: int | None = None,
    sort_by: str = "publish_date",
    descending: bool = True,
) -> tuple[bytes, str, int]:
    """Выгрузка с журналированием (REQ-5.9-07). Возвращает (файл, имя файла, число строк)."""

    started = datetime.now(timezone.utc)
    content, rows = build_tenders_workbook(
        db, filters, limit=limit, sort_by=sort_by, descending=descending
    )
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()

    file_name = f"sova-tenders-{now_msk().strftime('%Y%m%d-%H%M')}.xlsx"
    log_action(
        db,
        component="export",
        action="export_tenders_xlsx",
        result="success",
        level=LogLevel.INFO,
        details=(
            f"Строк выгружено: {rows}; период: {_period_label(filters)}; "
            f"время формирования: {elapsed:.1f} с; файл: {file_name}"
        ),
        user_id=actor.id,
    )
    db.commit()
    return content, file_name, rows
