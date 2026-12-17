import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, computed_field

from app.schemas.job import BackgroundJobOut


class TenderSourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    name: str


class TenderTagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    color: str


class CustomerInnOriginOut(BaseModel):
    """Откуда ИНН заказчика (раздел 147): `platform` | `card` | `rusprofile` | `manual` | `none`.
    `parent_name` — головная организация, если заказчик — филиал."""

    source: str
    parent_name: str | None = None
    note: str | None = None
    by: str | None = None
    at: datetime | None = None


class TenderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    external_id: str
    title: str
    customer_name: str | None
    customer_inn: str | None
    organizer_name: str | None
    procurement_method: str | None
    # Статус на сегодня (`Tender.shown_status`, раздел 223): «Сбор заявок» после срока подачи — «Оценка».
    status: str | None = Field(validation_alias=AliasChoices("shown_status", "status"))
    price: Decimal | None
    currency: str
    application_start: datetime | None
    application_end: datetime | None
    publish_date: date | None
    okpd2_code: str | None
    source_url: str | None
    source: TenderSourceOut
    # Все ресурсы, где нашлась закупка (канал «Все», 08.11.2026): своя площадка первой, затем
    # источники записей с тем же реестровым номером. В остальных каналах — пусто.
    found_in: list[TenderSourceOut] = Field(default_factory=list)
    # Поля этапа 5: заполняются ИИ-анализом документации, до него остаются пустыми.
    tender_type: str | None = None
    # Типы приборов учёта из одиннадцати (файл «Параметры для ПУ»); коды —
    # `app.services.meter_kind.METER_KINDS`, `null` — не определено.
    meter_kinds: list[str] | None = None
    # НМЦК с НДС / без НДС из документации (`price_vat_service`, раздел 106); null — не найдено.
    price_vat: dict | None = None
    region_organizer_code: str | None = None
    region_delivery_code: str | None = None
    federal_district_code: int | None = None
    ai_comment: str | None = None
    # Алиас поверх `stage` (раздел 7 ТЗ): в БД колонки нет, но внешние потребители поле
    # читают, и убирать его из ответа нельзя.
    relevance_status: str = "new"
    stage: str = "ai_selected"
    registry_number: str | None = None
    lot_no: int | None = None
    # «RAD260047485 (2)» — номер с лотом для карточки (10.12.2026).
    display_number: str | None = None
    customer_contact_name: str | None = None
    customer_contact_phone: str | None = None
    customer_contact_email: str | None = None
    assignee_id: uuid.UUID | None = None
    assignee_name: str | None = None
    # Кто и когда отметил «Релевантна» / «Неактуально» (06.10.2026) — метка «уже
    # посмотрели» в списках и разделы «Релевантные» / «Неактуальные».
    relevance_marked_by_id: uuid.UUID | None = None
    relevance_marked_by_name: str | None = None
    relevance_marked_at: datetime | None = None
    # Итоговая AI-оценка по профилю (раздел 5.5.1 ТЗ) — главная метрика списка с
    # 03.09.2026. Как и процент победителя, не колонка таблицы: подставляется
    # `attach_analysis_fields` одним запросом на выдачу.
    ai_score: Decimal | None = None
    ai_verdict: str | None = None
    # Решение ИИ «смотреть / не смотреть» по трём измерениям (замечание 17.09.2026):
    # `True`/`False` — вынесено, `None` — не выносилось. Знак в списке, доске и таблице.
    ai_decision: bool | None = None
    # Процент победителя МИРТЕК (этап 6). Не колонка таблицы, а результат подзапроса в
    # `list_tenders` — в списке он нужен на каждой карточке, отдельным запросом на тендер
    # это дало бы N+1.
    win_percentage: Decimal | None = None
    requirements_count: int = 0
    # В избранном ли у текущего пользователя (замечание тестировщика 16.09.2026).
    is_bookmarked: bool = False
    # Теги закупки (замечание 17.09.2026) — общие для команды, подставляются
    # `attach_analysis_fields` одним запросом на выдачу.
    tags: list[TenderTagOut] = Field(default_factory=list)
    # Победитель завершённой закупки (раздел «Завершённые», 01.12.2026): кто, ИНН, цена,
    # откуда — договор в ЕИС или итоговый протокол (`tender_winner_service.serialize`).
    winner: dict | None = None
    # Решение модели «это правда наша закупка» (раздел 5.4 ТЗ). `None` — не проверяли;
    # это не то же самое, что `false`, и интерфейс показывает их по-разному.
    ai_relevant: bool | None = None
    ai_relevance_reason: str | None = None
    ai_relevance_confidence: int | None = None
    # Кто работал с закупкой (раздел 197): до трёх последних участников для аватаров в списке
    # и сколько их всего (`tender_info_service.participants_for_list`).
    participants: list[dict] = Field(default_factory=list)
    participants_count: int = 0
    created_at: datetime
    updated_at: datetime


class TenderStatsOut(BaseModel):
    total: int
    by_status: dict[str, int]


class TenderDocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    file_name: str
    file_type: str | None
    parse_status: str
    parse_error: str | None
    downloaded_at: datetime | None
    # Класс документа и звёздочка приоритета (раздел 5.6 ТЗ, вкладка «Документы»).
    document_class: str | None = None
    document_class_label: str | None = None
    is_priority_source: bool = False
    # Разобран ли документ до текста: статуса `success` для этого мало — у неподдержанного
    # формата он тоже `success`, просто текста нет (и в ИИ-анализ такой документ уйдёт пустым).
    has_text: bool


class RequirementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tender_id: uuid.UUID
    text: str
    normalized_text: str | None
    criticality: str
    kind: str
    category: str | None
    # Параметр файла «Параметры для ПУ» (1-39) и его название.
    parameter_no: int | None = None
    # Позиция спецификации в закупке из нескольких позиций (раздел 61 ARCHITECTURE.md).
    position: str | None = None
    verified_by_user: bool
    created_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def parameter_name(self) -> str | None:
        from app.seed.meter_parameters import PARAMETERS_BY_NO

        item = PARAMETERS_BY_NO.get(self.parameter_no or 0)
        return item.name if item else None


class TenderPositionOut(BaseModel):
    """Позиция закупки — строка спецификации заказчика (23.10.2026)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    position_no: str | None
    lot_number: str
    name: str
    unit: str | None
    quantity: Decimal | None
    quantity_text: str | None
    document_name: str | None
    quote: str | None


class ComplianceReviewOut(BaseModel):
    """Оценка вердикта специалистом (23.10.2026): согласие или исправление со снимком того,
    что ответила модель."""

    id: uuid.UUID
    requirement_id: uuid.UUID | None
    manufacturer_id: uuid.UUID
    user_id: uuid.UUID | None
    user_name: str | None
    kind: str
    corrected_status: str | None
    reason: str | None
    comment: str | None
    model_status: str | None
    model_explanation: str | None
    created_at: datetime


class ComplianceReviewCreate(BaseModel):
    requirement_id: uuid.UUID
    manufacturer_id: uuid.UUID
    kind: str
    corrected_status: str | None = None
    reason: str | None = None
    comment: str | None = None


class RequirementTriageCreate(BaseModel):
    """Решение по нераспознанному требованию (раздел 228): `parameter` / `meets_all` / `not_product`."""

    decision: str
    parameter_no: int | None = None
    kind: str | None = None
    comment: str | None = None


class RequirementTriageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    requirement_id: uuid.UUID | None
    decision: str
    parameter_no: int | None
    kind: str | None
    comment: str | None
    requirement_text: str
    user_name: str | None = None
    created_at: datetime


class ComplianceEntryOut(BaseModel):
    """Ячейка матрицы соответствия. `manufacturer_name`/`brand_name` подставляются сервисом:
    матрица всегда показывается по производителям, и отдавать голые идентификаторы значило бы
    заставить фронт делать второй запрос ради подписей колонок."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    requirement_id: uuid.UUID
    manufacturer_id: uuid.UUID
    manufacturer_name: str
    status: str
    explanation: str | None
    source: str
    confidence: Decimal | None
    needs_human_review: bool
    # Действующие оценки специалистов по ячейке — согласия и исправление.
    reviews: list[ComplianceReviewOut] = []


class WinPercentageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    manufacturer_id: uuid.UUID
    manufacturer_name: str
    is_mirtek: bool
    percentage: Decimal
    reason_summary: str | None
    requirements_total: int
    requirements_scored: int
    # Итог «проходит / с оговорками / не проходит / не хватает данных» (`WinVerdict`);
    # `null` у расчётов до 25.09.2026.
    verdict: str | None = None
    # ТЗ составлено по модели этого производителя (06.10.2026).
    tz_reference: bool = False
    calculated_at: datetime


class ComplianceGroupResultOut(BaseModel):
    """Итог одного производителя по одной позиции закупки (17.11.2026)."""

    manufacturer_id: uuid.UUID
    percentage: Decimal
    verdict: str
    requirements_total: int
    requirements_scored: int


class ComplianceGroupOut(BaseModel):
    """Позиция закупки в матрице: свои требования и свой итог по каждому производителю.

    17.11.2026: в закупке из нескольких изделий (однофазный Split, трёхфазный Split, щитовые…)
    одна общая таблица смешивала требования разных приборов, а итог был один на лот. Теперь
    матрица разбита по позициям спецификации; `key = "general"` — требования ко всем
    позициям сразу."""

    key: str
    label: str
    position_no: str | None = None
    quantity_text: str | None = None
    unit: str | None = None
    requirement_ids: list[uuid.UUID]
    results: list[ComplianceGroupResultOut]


class ComplianceMatrixOut(BaseModel):
    """Матрица целиком — в том виде, в каком её рисует карточка тендера (раздел 5.6 ТЗ):
    строки-требования, колонки-производители, проценты снизу."""

    requirements: list[RequirementOut]
    entries: list[ComplianceEntryOut]
    win_percentages: list[WinPercentageOut]
    # Разбивка по позициям закупки; пусто, если позиция одна или требования не привязаны.
    groups: list[ComplianceGroupOut] = Field(default_factory=list)
    # Решения специалистов по нераспознанным требованиям (раздел 228).
    triage: list[RequirementTriageOut] = Field(default_factory=list)


class RelevanceUpdate(BaseModel):
    """Подтверждение/отклонение релевантности тендера человеком (раздел 5.6 ТЗ)."""

    relevance_status: str


class TenderPageOut(BaseModel):
    """Страница списка тендеров (раздел 5.6 ТЗ). `total` — сколько записей отвечает
    фильтрам целиком, а не сколько уместилось на странице: без него интерфейс не может
    показать ни число найденного, ни количество страниц."""

    items: list[TenderOut]
    total: int
    limit: int
    offset: int
    # Разбивка по статусам считается на сервере по всей выборке: колонки Kanban не могут
    # получить её из `items`, там лежит только текущая страница (см.
    # `tender_service.count_tenders_by_status`). Ключ `unclassified` — тендеры без статуса.
    status_counts: dict[str, int] = Field(default_factory=dict)
    # Сколько из `total` уже разобрано (есть извлечённые требования) — показывается рядом
    # с общим числом и открывает раздел «Разобранные» (14.10.2026).
    analyzed_total: int = 0


class TenderBoardOut(BaseModel):
    """Доска Kanban (раздел 5.6 ТЗ). Колонки набираются независимо друг от друга, поэтому
    у доски нет ни `offset`, ни общей страницы: `columns` — начало каждой колонки,
    `counts` — сколько всего в ней по текущим фильтрам, `total` — по всей выборке.

    Ключ и там, и там — статус тендера; пустой статус приходит как `unclassified`."""

    columns: dict[str, list[TenderOut]]
    counts: dict[str, int]
    total: int
    per_column: int


class TenderUpdate(BaseModel):
    """Исправление классификации человеком (раздел 5.6 ТЗ).

    Все поля необязательны, и `None` — осмысленное значение («снять классификацию»),
    поэтому применяются только те, что реально пришли в запросе: сервис получает
    `model_dump(exclude_unset=True)`, а не полный словарь с None вместо нетронутых полей.
    """

    model_config = ConfigDict(extra="forbid")

    tender_type: str | None = None
    region_organizer_code: str | None = None
    region_delivery_code: str | None = None
    federal_district_code: int | None = None
    okpd2_code: str | None = None
    customer_inn: str | None = None
    relevance_status: str | None = None
    stage: str | None = None
    assignee_id: uuid.UUID | None = None


class TenderCommentCreate(BaseModel):
    text: str


class TenderHistoryOut(BaseModel):
    """Запись ленты изменений карточки. `field_label` — русская подпись поля: её даёт
    бэкенд, чтобы список редактируемых полей и их названия жили в одном месте."""

    id: uuid.UUID
    kind: str
    field_name: str | None
    field_label: str | None
    old_value: str | None
    new_value: str | None
    comment: str | None
    user_id: uuid.UUID | None
    user_name: str | None
    created_at: datetime


class RegionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    federal_district_code: int


class FederalDistrictOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: int
    name: str


class TenderCardSection(BaseModel):
    """Раздел карточки закупки: заголовок и пары «поле — значение» в порядке страницы."""

    title: str
    fields: list[tuple[str, str]]


class TenderCardTable(BaseModel):
    title: str
    headers: list[str]
    rows: list[list[str]]


class TenderCardOut(BaseModel):
    """Карточка закупки в том виде, в каком её показывает сайт источника (раздел 5.6 ТЗ):
    сведения о заказчике и контактах, предоставление документации, лоты, изменения,
    протоколы, договоры, журнал событий."""

    sections: list[TenderCardSection]
    tables: dict[str, TenderCardTable]
    tab_urls: dict[str, str]
    fetched_at: datetime | None
    # Источник (раздел 196): «eis» — страница ЕИС, «gosplan» — открытые данные ЕИС через Госплан,
    # «sberbank_ast» — карточка площадки.
    source: str | None = None


class StageUpdate(BaseModel):
    """Перевод тендера на другой этап пайплайна (раздел 5.6 ТЗ)."""

    stage: str


class AssigneeUpdate(BaseModel):
    """Ответственный за конкретный тендер. `None` — снять назначение."""

    assignee_id: uuid.UUID | None = None


class DocumentFlagsUpdate(BaseModel):
    """Отметки документа, которые ставит человек (раздел 5.6 ТЗ, вкладка «Документы»)."""

    model_config = ConfigDict(extra="forbid")

    is_priority_source: bool | None = None
    document_class: str | None = None


class ManualRequestOut(BaseModel):
    """Ответ на создание ручной заявки (`POST /tenders/manual`).

    Тендер, его документы и поставленная задача анализа — одним ответом: интерфейс сразу
    открывает карточку и показывает ход анализа, не собирая это тремя запросами. `job` пуст,
    если анализ не запрашивали (например, файлы ещё не все на руках).
    """

    tender: TenderOut
    documents: list[TenderDocumentOut]
    job: BackgroundJobOut | None = None


class EvidenceItemOut(BaseModel):
    """Ссылка, из которой сложилось число измерения (раздел 5.5.1 ТЗ, «Прослеживаемость»)."""

    type: str
    ref_id: str
    note: str | None = None


class WeakPointOut(BaseModel):
    severity: str
    severity_label: str
    text: str


class RecommendedStrategyOut(BaseModel):
    verdict: str
    price: str
    first_step: str


class ChecklistItemOut(BaseModel):
    """Пункт чек-листа измерения: из статусов пунктов код считает число (25.09.2026).
    `weight` есть у критериев «Задачи», `mandatory` — у требований «Компетенций»."""

    title: str
    status: str
    status_label: str
    comment: str
    weight: int | None = None
    mandatory: bool | None = None


class OutdatedEventOut(BaseModel):
    title: str
    event_type: str
    detected_at: datetime


class AiProfileScoreOut(BaseModel):
    """AI-оценка по профилю целиком — в том виде, в каком её рисует шапка карточки.

    Измерения приходят объектами со своим числом, комментарием и списком обоснований:
    интерфейс обязан показать не только процент, но и то, из чего он получился.
    `history_score = null` — это «недостаточно данных», а не ноль (раздел 5.5.1 ТЗ).
    """

    id: uuid.UUID
    tender_id: uuid.UUID

    history_score: Decimal | None
    history_comment: str | None
    history_evidence: list[EvidenceItemOut]

    task_score: Decimal | None
    task_comment: str | None
    task_evidence: list[EvidenceItemOut]

    competencies_score: Decimal | None
    competencies_comment: str | None
    competencies_evidence: list[EvidenceItemOut]

    # `null` — оценка посчитана до чек-листов (25.09.2026); `[]` у «Компетенций» — требований
    # к участнику нет, измерение не применимо.
    task_checklist: list[ChecklistItemOut] | None = None
    competencies_checklist: list[ChecklistItemOut] | None = None
    # Какая модель посчитала оценку; `null` у оценок до 25.09.2026.
    ai_provider: str | None = None
    ai_provider_label: str | None = None
    ai_model: str | None = None

    overall_score: Decimal | None
    summary: str | None
    verdict: str | None
    verdict_label: str | None
    decision: bool | None = None
    # Заключение (28.09.2026) — см. `ai_conclusion_service`; `null` у оценок до него.
    conclusion: dict | None = None
    weak_points: list[WeakPointOut]
    recommended_strategy: RecommendedStrategyOut | None
    similar_tender_ids: list[uuid.UUID]
    # Записи `company_participations`, на которые опирается History после уточнения
    # 03.09.2026: они, а не агрегаты, отвечают за «выигрывали ли мы такое раньше».
    participation_ids: list[uuid.UUID]
    company_profile_snapshot: dict | None
    calculated_at: datetime
    # Важные для оценки изменения закупки, найденные после этого разбора (12.11.2026, раздел
    # 100 ARCHITECTURE.md): непусто — карточка помечает разбор «Информация неактуальная».
    outdated_events: list[OutdatedEventOut] = []


class LicenseItem(BaseModel):
    """Допуск или лицензия компании. Поля необязательные: у СРО, лицензии ФСБ и сертификата
    ISO набор реквизитов разный, и требовать все от каждого — заставлять заполнять прочерки.

    `source` — откуда запись: `rusprofile` ставит синхронизация, и такие записи она же и
    обновляет; записи без источника (ручные) она не трогает."""

    name: str
    number: str | None = None
    issued_at: str | None = None
    valid_until: str | None = None
    issuer: str | None = None
    source: str | None = None


class PastProjectItem(BaseModel):
    """Реализованный проект — вход измерения Task (раздел 5.5.1 ТЗ). `source` — как у
    `LicenseItem`: проекты из выигранных закупок rusprofile помечены и обновляются
    синхронизацией, ручные остаются как есть."""

    work_type: str
    customer: str | None = None
    volume: str | None = None
    year: int | None = None
    description: str | None = None
    source: str | None = None


class StaffItem(BaseModel):
    """Персонал: роль, численность, квалификация (группа допуска, аттестация) — п. 11 перечня."""

    role: str
    count: int | None = Field(default=None, ge=0)
    qualification: str | None = None


class FacilityItem(BaseModel):
    """Склад, производственная площадка, офис: вид, адрес, площадь."""

    kind: str
    address: str | None = None
    area: str | None = None


class EquipmentItem(BaseModel):
    name: str
    count: int | None = Field(default=None, ge=0)
    note: str | None = None


class CompanyResources(BaseModel):
    """Ресурсы компании для сверки квалификационных требований (19.11.2026, раздел 115)."""

    staff: list[StaffItem] = Field(default_factory=list)
    facilities: list[FacilityItem] = Field(default_factory=list)
    equipment: list[EquipmentItem] = Field(default_factory=list)


class CompanyProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    # Привязка к справочнику производителей есть только у основной компании («наш»
    # производитель); дополнительные юрлица производителями не являются.
    manufacturer_id: uuid.UUID | None
    # Основная компания — та, с которой AI-оценка сравнивает требования тендера и по ИНН
    # которой тянется история участий. Ровно одна на систему.
    is_primary: bool
    legal_name: str | None
    inn: str | None
    kpp: str | None
    ogrn: str | None
    registration_date: date | None
    legal_address: str | None
    # {поле: {source, verified_by_user}} — откуда взялось значение и подтвердил ли его человек.
    field_sources: dict
    years_of_experience: int | None
    licenses: list[LicenseItem]
    past_projects: list[PastProjectItem]
    resources: CompanyResources = Field(default_factory=CompanyResources)
    bank_requisites: dict | None
    letterhead_file_path: str | None
    # Синхронизация с rusprofile.ru (18.09.2026): номер карточки, досье целиком и когда
    # обновлялось. Досье показывается в раскрытой строке компании и уходит в промпт оценки.
    rusprofile_card_id: str | None = None
    rusprofile_data: dict | None = None
    rusprofile_synced_at: datetime | None = None
    updated_at: datetime
    # Хватает ли профиля для расчёта Task/Competencies — считает бэкенд, чтобы правило
    # «чем именно профиль считается заполненным» жило в одном месте.
    is_filled: bool
    # Без ИНН историю участий не запросить: реестр контрактов ищется именно по нему.
    has_inn: bool


class CompanyProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    legal_name: str | None = None
    inn: str | None = Field(default=None, max_length=20)
    kpp: str | None = Field(default=None, max_length=20)
    ogrn: str | None = Field(default=None, max_length=20)
    registration_date: date | None = None
    legal_address: str | None = None
    field_sources: dict | None = None
    years_of_experience: int | None = Field(default=None, ge=0, le=200)
    licenses: list[LicenseItem] | None = None
    past_projects: list[PastProjectItem] | None = None
    resources: CompanyResources | None = None
    bank_requisites: dict | None = None


class ExtraSectionOut(BaseModel):
    """Один из девяти разделов вкладки «Дополнительно» (раздел 5.6 ТЗ)."""

    key: str
    title: str
    points: list[str]


class TenderExtraSectionsOut(BaseModel):
    sections: list[ExtraSectionOut]
    generated_at: str | None = None


class NicheStatisticsOut(BaseModel):
    """Данные вкладки «Расчёт» (раздел 5.6 ТЗ). Все поля могут быть пустыми: пока агрегаты
    по нише не собраны, вкладка показывает честное «анализ ещё не запускался», а не нули."""

    model_config = ConfigDict(from_attributes=True)

    okpd2_code: str
    region_code: str | None
    sample_size: int | None
    avg_participants: Decimal | None
    single_participant_share: Decimal | None
    median_price_reduction_pct: Decimal | None
    usual_submission_days: int | None
    top_winners: list[dict]
    source: str
    calculated_at: datetime


class SimilarTenderOut(BaseModel):
    """Строка вкладки «Похожие» (раздел 5.6 ТЗ)."""

    tender_id: uuid.UUID
    title: str
    customer_name: str | None
    price: Decimal | None
    publish_date: date | None
    similarity_score: Decimal


class TenderTagIn(BaseModel):
    """Создание и правка тега. Цвет — ключ палитры (`TAG_COLORS`), проверяется сервисом."""

    name: str = Field(min_length=1, max_length=60)
    color: str | None = Field(default=None, max_length=20)


class TenderTagsUpdate(BaseModel):
    """Полный набор тегов закупки: интерфейс отправляет то, что должно остаться, а сервер
    сам считает, что добавить и что снять, — так две быстрые правки не разойдутся."""

    tag_ids: list[uuid.UUID]


class TenderBookmarkIn(BaseModel):
    """Заметка к избранному — зачем отложил закупку (замечание тестировщика 16.09.2026)."""

    note: str | None = Field(default=None, max_length=2000)


class TenderBookmarkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    tender_id: uuid.UUID
    note: str | None
    created_at: datetime


class AiFeedbackCreate(BaseModel):
    """Ответ специалиста на заключение ИИ: «согласен» или «не согласен» с причиной."""

    kind: str
    text: str | None = None


class AiFeedbackOut(BaseModel):
    id: uuid.UUID
    tender_id: uuid.UUID
    tender_title: str | None = None
    tender_external_id: str | None = None
    source_name: str | None = None
    user_id: uuid.UUID | None
    user_name: str | None
    kind: str
    text: str | None
    # recorded — согласие записано; pending/processing — замечание на пересмотре;
    # applied — заключение пересчитано с замечанием; error — пересмотр не удался.
    status: str
    error: str | None
    before: dict | None
    after: dict | None
    ai_response: str | None
    # Уходит ли несогласие прецедентом в похожие закупки (23.10.2026).
    share_as_precedent: bool = True
    created_at: datetime
    processed_at: datetime | None
    user_has_avatar: bool = False
    # Проверка ответа менеджера (раздел 197): awaiting_review — ждёт администратора и модели не
    # передан; rejected/replaced — отклонён или заменён ответом администратора.
    needs_review: bool = False
    review_outcome: str | None = None
    reviewed_by_id: uuid.UUID | None = None
    reviewed_by_name: str | None = None
    reviewed_by_has_avatar: bool = False
    reviewed_at: datetime | None = None
    review_note: str | None = None
    original_text: str | None = None


class AnswerTenderOut(BaseModel):
    id: uuid.UUID
    title: str
    number: str | None = None
    customer_name: str | None = None
    price: Decimal | None = None
    currency: str | None = None
    application_end: datetime | None = None
    source_name: str | None = None
    finished: bool = False


class AnswerOut(AiFeedbackOut):
    """Карточка страницы «Тендеры → Ответы»: ответ менеджера, закупка и текущее заключение."""

    tender: AnswerTenderOut | None = None
    current: dict | None = None
    conclusion_changed: bool = False


class AnswerPage(BaseModel):
    items: list[AnswerOut]
    total: int
    counts: dict[str, int]


class AnswerAccept(BaseModel):
    # Поправленный текст ответа; пусто — принять как есть.
    text: str | None = None
    share_as_precedent: bool = True
    note: str | None = None


class AnswerReject(BaseModel):
    note: str | None = None


class AnswerReplace(BaseModel):
    kind: str
    text: str | None = None
    share_as_precedent: bool = True


class AiFeedbackPrecedentUpdate(BaseModel):
    share_as_precedent: bool


class AiFeedbackCreated(BaseModel):
    feedback: AiFeedbackOut
    # Задача пересмотра — только у несогласия.
    job: BackgroundJobOut | None = None


class AiFeedbackPage(BaseModel):
    items: list[AiFeedbackOut]
    total: int


class TenderViewCounted(BaseModel):
    count: int
    counted: bool


class TenderInfoOut(BaseModel):
    """Вкладка «Информация» (раздел 197): просмотры, участники, версии разбора, выгрузки в
    Bitrix24 и лента действий."""

    views: dict
    participants: list[dict]
    analyses: list[dict]
    bitrix: list[dict]
    events: list[dict]
