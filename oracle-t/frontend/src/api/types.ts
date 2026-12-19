export type UserRole = "admin" | "tender_specialist" | "analyst" | "user" | "manager";

export interface User {
  id: string;
  username: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  /** Системный администратор — создан при первом запуске из `.env`; пароль ему из интерфейса не меняют. */
  is_system?: boolean;
  /** Когда загружен аватар; `null` — аватара нет. Байты отдаёт `/auth/me/avatar`. */
  avatar_updated_at: string | null;
  /** Последний заход: вход или работа в системе (с точностью до 5 минут); `null` — не заходил. */
  last_seen_at?: string | null;
  /** Личный выбор модели ИИ; `null` — действует системная по умолчанию. Поле есть только
   * у своей учётной записи (`/auth/me`). */
  ai_provider?: AiProviderKey | null;
  created_at: string;
  updated_at: string;
}

// --- Теги закупок (замечание 17.09.2026) ---

/** Ключи палитры тегов — те же, что `TAG_COLORS` на бэкенде. */
export const TAG_COLORS = [
  "zinc",
  "red",
  "orange",
  "amber",
  "emerald",
  "sky",
  "indigo",
  "violet",
  "pink",
] as const;
export type TagColor = (typeof TAG_COLORS)[number];

export interface TenderTag {
  id: string;
  name: string;
  color: TagColor;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
}

export type SourceStatus = "active" | "pending_access" | "disabled";
export type AdapterStatus = "not_implemented" | "implemented" | "blocked";
export type AvailabilityStatus = "available" | "unavailable" | null;

/** Типы источников, которые наполняют справочник продукции, а не ленту закупок
 * (`CATALOG_SOURCE_TYPES` в app/models/source.py). `/sources` отдаёт и те, и другие одним
 * списком, поэтому всё, что считает или фильтрует площадки закупок, обязано их отбросить —
 * иначе в счётчиках появляются сайты производителей. */
export const CATALOG_SOURCE_TYPES: string[] = [
  "fgis",
  "manufacturer_site",
  "upper_software",
  "admission_registry",
];

/** Тип системного источника ручных заявок (`SourceType.MANUAL` в app/models/source.py).
 * Закупки, которые заказчик прислал напрямую, минуя площадки (решение 15.09.2026). В фильтре
 * «Площадки» он полезен — «показать только заявки», — а в «Ресурсах», настройках и
 * счётчиках площадок ему не место: синхронизировать и пинговать там нечего. */
export const MANUAL_SOURCE_TYPE = "manual";

/** Госплан — API данных ЕИС отдельным каналом сбора (28.09.2026): на странице тендеров
 * переключатель «Стандартные ресурсы | Госплан», в настройках — своя вкладка. */
export const GOSPLAN_SOURCE_TYPE = "gosplan";
export const GOSPLAN_SOURCE_KEY = "gosplan";

/** Внешние каналы сбора: Госплан (28.09.2026) и Тендерплан (30.09.2026). У каждого свой
 * источник (имя канала = тип = ключ источника), своя кнопка на переключателе страницы
 * тендеров и своя вкладка в настройках. Селдон убран 08.10.2026: Seldon.API так и не открыли,
 * а сохранённый у кого-то канал «seldon» `parseTenderFeed` сбрасывает на стандартный. */
export type ExternalFeed = "gosplan" | "tenderplan";
export const EXTERNAL_FEEDS: readonly ExternalFeed[] = ["gosplan", "tenderplan"];

/** Источник образует отдельный канал — в «Источниках тендеров» и фильтре площадок ему не место. */
export function isExternalFeedSource(type: string): boolean {
  return (EXTERNAL_FEEDS as readonly string[]).includes(type);
}

/** Канал сбора закупок: площадки из «Источников тендеров» или один из внешних сервисов. */
/** «all» (08.11.2026) — все каналы разом, одна закупка одной строкой. */
export type TenderFeed = "all" | "standard" | ExternalFeed;

export function parseTenderFeed(value: string | null): TenderFeed | null {
  return value === "all" ||
    value === "standard" ||
    (EXTERNAL_FEEDS as readonly string[]).includes(value ?? "")
    ? (value as TenderFeed)
    : null;
}

export interface Source {
  id: string;
  key: string;
  name: string;
  url: string;
  type: string;
  status: SourceStatus;
  polling_schedule: string;
  adapter_key: string | null;
  adapter_status: AdapterStatus;
  note: string | null;
  last_polled_at: string | null;
  availability_status: AvailabilityStatus;
  availability_checked_at: string | null;
  availability_error: string | null;
  created_at: string;
  updated_at: string;
}

/** Учётные данные площадки (раздел «Пользовательские данные» настроек). Пароля здесь нет —
 * API его не отдаёт ни в каком виде, только маску `password_masked`. */
export interface SourceCredential {
  id: string;
  source_id: string;
  source_key: string;
  source_name: string;
  label: string;
  username: string;
  password_masked: string;
  notes: string | null;
  is_active: boolean;
  updated_at: string;
  updated_by: string | null;
}

export interface SourceCredentialInput {
  source_id?: string;
  label?: string;
  username?: string;
  password?: string;
  notes?: string | null;
  is_active?: boolean;
}

export interface SourcePollResult {
  source_key: string;
  found: number;
  created: number;
  updated: number;
  errors: number;
}

// --- Справочник продукции (Этап 4, раздел 5.3 ТЗ) ---

export interface Manufacturer {
  id: string;
  legal_name: string;
  brand_name: string | null;
  website: string | null;
  is_mirtek: boolean;
  created_at: string;
}

export type ProductMounting = "split" | "din" | "panel";

export type SiTypeSource = "auto_search" | "manual" | "import";

export type ReviewStatus = "ok" | "needs_review";
/** Свидетельство об утверждении типа: действует / истекает (≤ 180 дн.) / истекло /
 * тип неактуален в реестре / срок в реестре не указан. */
export type SiApprovalState = "valid" | "expiring" | "expired" | "inactive" | "unknown";

export interface SiType {
  id: string;
  manufacturer_id: string;
  si_code: string;
  notation: string | null;
  type_name: string | null;
  description_type_url: string | null;
  has_description_type_text: boolean;
  // Исполнения, представленные на испытания, из карточки Аршина; редакция «Описания
  // типа», из которой характеристики уже разнесены по моделям; дата, когда ревалидация
  // заметила новую редакцию (замечание заказчика 15.09.2026).
  tested_modifications: string[];
  description_type_version: string | null;
  description_type_extracted_version: string | null;
  description_type_changed_at: string | null;
  source: SiTypeSource;
  verified_by_user: boolean;
  // «Системе не хватило оснований решить самой»: реестр вернул несколько кандидатов или
  // кандидата не того вида измерений. Не путать с `verified_by_user` — там «человек
  // подтвердил корректность».
  review_status: ReviewStatus;
  review_reason: string | null;
  // Считаются сервером при каждом запросе: по ним коды раскладываются на группы.
  is_electricity_meter: boolean;
  approval_state: SiApprovalState;
  /** Дней до окончания срока свидетельства; отрицательное — истекло, null — срок не указан. */
  approval_days_left: number | null;
  valid_to: string | null;
  last_checked_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Product {
  id: string;
  manufacturer_id: string;
  si_type_id: string | null;
  model_name: string;
  // Обозначение модели отдельно от наименования: наименование — как у производителя,
  // код — то, по чему прибор сопоставляется с Госреестром.
  model_code: string | null;
  article: string | null;
  device_type: string | null;
  // Заводское исполнение («Таганрог», «Владивосток»). У одной модели исполнения
  // различаются сроком службы и комплектом документов, поэтому это отдельные записи.
  execution: string | null;
  // Полное условное обозначение исполнения из реестра ФГИС — у записей, заведённых из
  // Аршина, а не с сайта производителя.
  registry_modification: string | null;
  status: string;
  source_url: string | null;
  data_source: string | null;
  // Характеристики с сайта производителя, которым не нашлось поля в Приложении C.
  extra_specifications: Record<string, string>;
  review_status: ReviewStatus;
  review_reason: string | null;
  last_seen_at: string | null;
  // Форм-фактор, выведенный сервером из характеристик и наименования: фазность и
  // способы установки (модель может подходить под несколько). null / [] — не определено.
  phases: 1 | 3 | null;
  mountings: ProductMounting[];
  /** Типы прибора из одиннадцати (файл «Параметры для ПУ»); [] — не определено. */
  meter_kinds: string[];
  /** Запись каталога «серия + корпус» («CE207 R7», «Пульсар 1Т»), раздел 227; null — модель отдельно. */
  family?: string | null;
  /** Соответствует ПП 719 в текущем году (действующая запись ГИСП с проходным баллом года). */
  pp719?: boolean;
  pp719_score?: number | null;
  created_at: string;
  updated_at: string;
}

export interface FamilyValue {
  group_name: string;
  field_name: string;
  value: string;
  count: number;
}

export interface FamilyExecution {
  id: string;
  model_name: string;
  designation: string;
  status: string;
  review_status: string;
  pp719: { record_number: string | null; score: number | null; valid_to: string | null; ok: boolean } | null;
  differences: [string, string][];
}

export interface FamilyOverview {
  key: string;
  executions: FamilyExecution[];
  common: FamilyValue[];
  differing: FamilyValue[];
  si_codes: string[];
  pp719_min_score: number;
}

export type CharacteristicSource =
  | "fgis_description_type"
  | "manufacturer_site"
  | "user_manual"
  | "manual_entry";

export interface Characteristic {
  id: string;
  product_id: string;
  group_name: string;
  field_name: string;
  value: string | null;
  source: CharacteristicSource;
  confidence: number | null;
  verified_by_user: boolean;
  // Значение вычитано моделью ИИ — только у таких «требует проверки» (замечание 13.10.2026).
  ai_extracted: boolean;
  updated_at: string;
  // Значение в едином формате каталога (16.12.2026, `value_format`); `value` — запись источника.
  shown_value?: string | null;
  // Записано «не указано», «нет информации» — значения нет, показывается «—».
  no_data?: boolean;
}

// Параметр файла тендерного отдела «Параметры для ПУ» в карточке модели (28.09.2026).
export interface MeterParameterField {
  group_name: string;
  field_name: string;
  // Подпись в карточке, если имя поля справочника читается странно (П32); пусто — имя поля.
  label: string;
  characteristic: Characteristic | null;
  // Значение по корпусам («W1» → «192×122×57 мм»); пусто — значение одно на модель.
  variants?: { keys: string[]; value: string }[];
  // Значение для корпуса этой модели из перечня серии (12.11.2026).
  shown_value?: string | null;
  // В поле только оговорка «в зависимости от типа корпуса» — ответа нет.
  vague?: boolean;
  // Почему «—», если не из-за корпуса: «в источнике значения нет» («не указано», «нет информации»).
  vague_note?: string | null;
}

export interface MeterParameterFact {
  text: string;
  tone: "ok" | "bad" | "warn" | "muted";
  url: string | null;
}

export interface MeterParameter {
  no: number;
  name: string;
  note: string;
  rule: string;
  filled: boolean;
  fields: MeterParameterField[];
  facts: MeterParameterFact[];
  // Где обычно есть ответ — подсказка у пустого параметра.
  sources: MeterParameterSourceKey[];
}

export type MeterParameterSourceKey = "site" | "fgis" | "manual" | "gisp" | "zak" | "upper_software" | "astra";

// Источник данных модели и что с ним (13.10.2026, `product_sources.py`).
export type DataSourceState = "ok" | "pending" | "blocked" | "missing" | "error" | "running";

export type DataSourceActionKey =
  | "autofill"
  | "extract_fgis"
  | "read_manual"
  | "find_docs"
  | "upload_manual"
  | "poll_registry"
  | "upload_registry";

export interface DataSourceAction {
  key: DataSourceActionKey;
  label: string;
  // Выполняет модель ИИ — кнопка помечается.
  ai: boolean;
}

export interface DataSource {
  key: string;
  label: string;
  state: DataSourceState;
  detail: string;
  url: string | null;
  actions: DataSourceAction[];
  registry: AdmissionRegistryKey | null;
}

// Наведение порядка в характеристиках (админ, без ИИ): предпросмотр и итог.
export interface CatalogRepair {
  applied: boolean;
  values_normalised: number;
  values_removed: number;
  family_values_resolved: number;
  modifications_cleared: number;
  extra_fields_spread: number;
  extra_entries_removed: number;
  products_affected: number;
  manufacturers_to_refresh: string[];
  examples: string[];
}

export interface ExtractionOutcome {
  saved: number;
  skipped_unknown_field: number;
  skipped_protected: number;
  chunks_processed: number;
  chunks_failed: number;
}

export interface ManualExtractionOutcome {
  manual_url: string | null;
  manual_title: string | null;
  extraction: ExtractionOutcome;
  message: string | null;
}

export interface CatalogSite {
  adapter_key: string;
  manufacturer_legal_name: string;
  base_url: string;
  categories: number;
  // Профиль сайта может быть описан, а строки производителя в справочнике не быть.
  manufacturer_id: string | null;
}

// Справочник документов по СИ и руководств с датой актуальности (правка по итогам показа
/** Площадка ПО верхнего уровня (Пирамида, Энфорс, Энергосфера, яЭнергетик, АльфаЦЕНТР,
 * Некта, ЛЭРС — замечание тестировщика 16.09.2026) и состояние её списка поддерживаемого
 * оборудования. По этим спискам проверяется требование «интеграция в ПО верхнего уровня». */
export interface UpperSoftwarePlatform {
  adapter_key: string;
  name: string;
  vendor: string;
  url: string;
  source_id: string | null;
  devices_total: number;
  /** Сколько записей списка отнесено к производителям из справочника. */
  devices_matched: number;
  last_synced_at: string | null;
  availability_status: AvailabilityStatus;
}

export interface UpperSoftwareSyncOutcome {
  adapter_key: string;
  devices_read: number;
  created: number;
  updated: number;
  disappeared: number;
  with_manufacturer: number;
  products_linked: number;
  errors: string[];
}

/** Запись списка как на сайте плюс результат разбора и модели каталога, которые она покрывает. */
export interface UpperSoftwareDevice {
  id: string;
  section: string;
  device_raw: string;
  device_names: string[];
  manufacturer_raw: string | null;
  si_codes: string[];
  is_generic: boolean;
  details: Record<string, unknown>;
  manufacturer_matched_by: "si_code" | "manufacturer_name" | "device_brand" | null;
  products: string[];
}

/** `supported` — модели производителя есть в списке; `not_listed` — список прочитан, их нет;
 * `protocol_only` — в списке нет, но заявлена поддержка любых счётчиков по протоколу СПОДЭС;
 * `not_synced` — список ещё не читали. */
export type PlatformSupportStatus = "supported" | "not_listed" | "protocol_only" | "not_synced";

export interface PlatformSupport {
  key: string;
  name: string;
  vendor: string;
  url: string;
  status: PlatformSupportStatus;
  last_synced_at: string | null;
  devices: UpperSoftwareDevice[];
  note: string | null;
}

export interface ProductSupport extends UpperSoftwareDevice {
  adapter_key: string;
  name: string;
  url: string | null;
}

export interface TenderIntegrationRequirement {
  id: string;
  text: string;
  criticality: string | null;
  platforms: string[];
  generic: boolean;
}

// Интеграции МИРТЕК в ПО верхнего уровня — данные специалиста (05.11.2026).
export type IntegrationVerdict = "yes" | "partial" | "no" | "unknown";
export type IntegrationFieldStatus = "auto" | "confirmed" | "edited" | "manual";

export interface IntegrationField {
  value: string;
  verdict: IntegrationVerdict | null;
  status: IntegrationFieldStatus;
  source: string;
  updated_at: string | null;
  updated_by: string | null;
  document_id?: string | null;
}

export interface IntegrationFunction {
  id: string;
  model: string;
  protocol: string;
  name: string;
  status: "yes" | "partial" | "no";
  comment: string;
  verified: boolean;
  source: string;
  document_id: string | null;
}

export interface IntegrationDraft {
  fields: Record<string, IntegrationField>;
  models: string[];
  functions: IntegrationFunction[];
}

export interface SoftwareIntegration {
  id: string;
  key: string;
  name: string;
  platform_key: string | null;
  platform_name: string | null;
  aliases: string[];
  sort_order: number;
  draft: IntegrationDraft;
  published_at: string | null;
  draft_updated_at: string | null;
  dirty: boolean;
  pending_review: number;
  has_published: boolean;
}

export interface IntegrationPublication {
  id: string;
  published_at: string;
  published_by: string | null;
  comment: string | null;
  changes: { key: string; name: string; fields?: string[]; initial?: boolean; functions_added?: number; functions_removed?: number }[];
}

export interface SoftwareIntegrationsOverview {
  items: SoftwareIntegration[];
  fields: { key: string; label: string; with_verdict: boolean }[];
  publications: IntegrationPublication[];
  platforms: { key: string; name: string }[];
}

export interface IntegrationDocument {
  id: string;
  integration_id: string;
  file_name: string;
  content_type: string | null;
  size: number;
  analysis_status: "none" | "pending" | "done" | "failed";
  analysis_result: {
    summary?: string;
    reading?: { summary: string };
    fields_filled?: string[];
    functions_added?: number;
    conflicts?: { field: string; current: string; from_scan: string }[];
  } | null;
  analysis_error: string | null;
  analyzed_at: string | null;
  created_at: string;
}

export interface ProductIntegration {
  integration_id: string;
  key: string;
  name: string;
  matched_models: string[];
  has_mirtek: string;
  has_mirtek_verdict: IntegrationVerdict | null;
  protocol_mirtek: string;
  protocol_spodes: string;
  software_version: string;
  functions_total: number;
  functions_supported: number;
  published_at: string | null;
}

export interface TenderMirtekIntegration {
  integration_id: string;
  name: string;
  has_mirtek: string;
  has_mirtek_verdict: IntegrationVerdict | null;
  protocol_spodes: string;
  software_version: string;
  published_at: string | null;
}

export interface TenderUpperSoftware {
  requirements: TenderIntegrationRequirement[];
  mirtek_integrations?: TenderMirtekIntegration[];
  named_platforms: string[];
  generic_requirement: boolean;
  platforms: (UpperSoftwarePlatform & { mentioned: boolean })[];
  manufacturers: {
    manufacturer_id: string;
    name: string;
    is_mirtek: boolean;
    support: Record<
      string,
      {
        status: PlatformSupportStatus;
        devices: { device_raw: string; si_codes: string[]; products: string[] }[];
        devices_total: number;
        note: string | null;
      }
    >;
  }[];
}

// 15.09.2026). Сверяется с источниками раз в неделю; об изменениях уходит письмо-отчёт.
export interface CatalogDocument {
  id: string;
  manufacturer_id: string;
  product_id: string | null;
  si_type_id: string | null;
  model_name: string | null;
  execution: string | null;
  si_code: string | null;
  kind: "manual" | "passport" | "description_type" | "certificate" | "declaration";
  kind_title: string;
  source: "manufacturer_site" | "fgis";
  title: string;
  url: string;
  document_date: string | null;
  // Откуда взята дата: сообщил сервер (last_modified), редакция в ФГИС (fgis_version)
  // или день фиксации системой (observed).
  document_date_source: "last_modified" | "fgis_version" | "observed" | null;
  version_label: string | null;
  // Ссылка всё ещё стоит в справочнике продукции; погасшие строки — пропали с сайта.
  is_active: boolean;
  check_status: "ok" | "unavailable" | "forbidden_by_robots" | "not_checked";
  check_error: string | null;
  first_seen_at: string;
  last_checked_at: string | null;
  changed_at: string | null;
  change_count: number;
}

export interface CatalogDocumentsSummary {
  total: number;
  last_checked_at: string | null;
  changed_recently: number;
  unavailable: number;
}

export interface CatalogSyncOutcome {
  products_created: number;
  products_updated: number;
  characteristics_saved: number;
  ai_extracted: number;
  si_types_linked: number;
  marked_for_review: number;
  cards_failed: number;
  errors: string[];
}

export interface LinkSiTypesOutcome {
  linked: number;
  already_linked: number;
  // Не ошибка: код СИ для модели может быть просто ещё не найден автопоиском.
  not_found: number;
  needs_review: number;
  details: string[];
}

export interface ManualIngestOutcome {
  processed: number;
  // Пропуски разделены по причинам: повторный запуск (уже разобрано), отсутствие ссылки на
  // карточке и сознательное соблюдение robots.txt сайта.
  skipped_have_data: number;
  skipped_no_link: number;
  skipped_by_robots: number;
  failed: number;
  characteristics_saved: number;
  messages: string[];
}

export interface CatalogTask {
  id: string;
  adapter_key: string;
  reason: string;
  status: string;
  model_name: string | null;
  message: string | null;
  // У обхода сайта здесь ход: {progress: {done, total, current}} (14.10.2026).
  details?: { progress?: { done: number; total: number; current: string | null } } & Record<string, unknown>;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
}

// Последний сквозной опрос производителя (автозаполнение каталога, 28.09.2026).
export interface CatalogAutofillStatus {
  manufacturer_id: string;
  status: "queued" | "running" | "success" | "needs_review" | "error" | string;
  current_step: string | null;
  failed_steps: string[];
  // Опрос прошёл, а моделей у производителя так и нет.
  empty: boolean;
  // Приборы уже заведены, характеристики из «Описаний типа» и руководств ещё дополняются.
  enriching: boolean;
  message: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface CatalogImportOutcome {
  manufacturers_matched: number;
  si_types_created: number;
  si_types_updated: number;
  products_created: number;
  errors: string[];
}

export interface YandexAiStudioSettings {
  is_configured: boolean;
  api_key_masked: string | null;
  folder_id: string | null;
  updated_at: string | null;
  updated_by: string | null;
}

export interface YandexConnectionTestResult {
  success: boolean;
  message: string;
}

/** Провайдер ИИ-модуля (18.09.2026): YandexGPT, DeepSeek или Qwen (20.10.2026) через RouterAI.
 * Claude и GigaChat убраны 20.10.2026. Выбор — у каждого пользователя свой; без него
 * действует системная модель по умолчанию. */
export type AiProviderKey = "yandex" | "deepseek" | "qwen";

/** Какая модель обслуживает запросы текущего пользователя. `source` — откуда она взялась:
 * личный выбор (`user`) или системная по умолчанию (`default`). */
/** Автоматический разбор закупок через YandexGPT (30.10.2026). */
export interface AiProviderStatus {
  active_provider: AiProviderKey;
  label: string;
  model: string | null;
  is_configured: boolean;
  source: "user" | "default";
  default_provider: AiProviderKey;
  default_label: string;
  configured_providers: AiProviderKey[];
  /** Что выбрал пользователь (или умолчание); если она отключена, `active_provider` — замена. */
  requested_provider?: AiProviderKey | null;
  /** Модели, отключённые администратором намертво (29.09.2026). */
  disabled_providers?: AiProviderKey[];
  disabled_info?: Partial<Record<AiProviderKey, { at: string | null; by: string | null }>>;
}

/** Окно контекста и потолок ответа модели (14.10.2026). `input_budget_chars` — сколько
 * символов текста это даёт на один запрос. */
export interface AiModelLimits {
  provider: AiProviderKey;
  label: string;
  context_tokens: number;
  max_output_tokens: number;
  default_context_tokens: number;
  default_max_output_tokens: number;
  is_default: boolean;
  input_budget_chars: number;
}

/** Итог расхода токенов по группе обращений («Детализация ИИ», 14.10.2026). */
export interface AiUsageTotals {
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cached_tokens: number;
  /** Стоимость — только если её вернул провайдер (RouterAI). */
  cost: number | null;
  failed: number;
  duration_ms: number;
}

export interface AiUsageGroup extends AiUsageTotals {
  key: string;
  label: string;
  max_prompt_tokens?: number;
  avg_prompt_tokens?: number;
  tenders?: number;
  avg_tokens_per_tender?: number | null;
}

export interface AiUsageSummary {
  date_from: string;
  date_to: string;
  provider: string | null;
  chars_per_token_estimate: number;
  totals: AiUsageTotals & { estimated_calls: number; tenders: number };
  by_day: (AiUsageTotals & { day: string })[];
  by_model: (AiUsageTotals & {
    provider: string;
    provider_label: string;
    model: string | null;
    chars_per_token: number | null;
    max_prompt_tokens: number;
  })[];
  by_operation: AiUsageGroup[];
  by_job_kind: AiUsageGroup[];
  by_user: AiUsageGroup[];
  top_tenders: (AiUsageTotals & { tender_id: string; external_id: string | null; title: string })[];
}

/** Расход одного пользователя: `GET /ai-usage/users/{key}` (14.10.2026). */
export interface AiUserUsage {
  key: string;
  totals: AiUsageTotals;
  by_operation: AiUsageGroup[];
  by_job_kind: AiUsageGroup[];
  tenders_total: number;
  tenders: (AiUsageTotals & {
    tender_id: string;
    external_id: string | null;
    title: string;
    exists: boolean;
    last_at: string;
    operations: string[];
  })[];
}

export interface AiUsageCall {
  id: string;
  created_at: string;
  provider: string;
  provider_label: string;
  model: string | null;
  operation: string;
  operation_label: string;
  job_kind_label: string | null;
  tender_id: string | null;
  tender_external_id: string | null;
  user: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  cached_tokens: number;
  tokens_estimated: boolean;
  prompt_chars: number;
  duration_ms: number;
  status: string;
  status_label: string;
  error: string | null;
  cost: number | null;
}

export interface RouterAiSettings {
  is_configured: boolean;
  api_key_masked: string | null;
  deepseek_model: string;
  qwen_model: string;
  base_url: string;
  updated_at: string | null;
  updated_by: string | null;
}

/** Учётная запись rusprofile.ru (18.09.2026). Пароль наружу не отдаётся — только признак,
 * что он задан; логин виден, чтобы было понятно, чей это аккаунт. */
export interface RusprofileSettings {
  is_configured: boolean;
  login: string | null;
  has_password: boolean;
  updated_at: string | null;
  updated_by: string | null;
  last_sync_at: string | null;
  last_sync_status: "ok" | "error" | null;
  last_sync_message: string | null;
}

/** Итог кнопки «Обновить из rusprofile»: что изменилось в разделе «Моя компания». */
export interface RusprofileSyncResult {
  card_id: string;
  source_url: string;
  profile_fields_updated: string[];
  licenses_total: number;
  projects_total: number;
  purchases_fetched: number;
  purchases_total_on_site: number | null;
  participations_created: number;
  participations_updated: number;
  wins: number;
  losses: number;
  /** Часть данных на сайте скрыта (подписка не действует) — «0 проигрышей» не факт. */
  data_hidden: boolean;
  message: string;
}

export type TenderKanbanStatus = "collecting_bids" | "evaluation" | "completed" | "cancelled";

/** Этап внутреннего пайплайна МИРТЕК (раздел 5.6 ТЗ, решение 03.09.2026).
 *
 * Не путать с `TenderKanbanStatus`: тот описывает состояние закупки на площадке
 * («идёт приём заявок»), этот — что с ней сделали мы («заявка подана»). Поля ортогональны:
 * доска Kanban группирует по этапу, статус остался фильтром и бейджем карточки. */
export type TenderStage =
  | "ai_selected"
  | "under_review"
  | "application_submitted"
  | "won"
  | "lost"
  | "rejected";

export const STAGE_LABELS: Record<TenderStage, string> = {
// Этап `ai_selected` показывается как «Новая» (04.09.2026), а не «AI отобрал».
// Прежняя подпись обманывала: это значение по умолчанию, которое получает КАЖДАЯ собранная
// закупка, никакого решения модели за ним нет. Решение модели — отдельная метка «Наша
// тематика» (`tenders.ai_relevant`), и две разные вещи под похожими названиями путали работу.
  ai_selected: "Новая",
  under_review: "На проверке",
  application_submitted: "Заявка подана",
  won: "Выиграли",
  lost: "Проиграли",
  rejected: "Отклонён",
};

/** Порядок колонок доски — последовательность работы, а не алфавит. */
export const STAGE_ORDER: TenderStage[] = [
  "ai_selected",
  "under_review",
  "application_submitted",
  "won",
  "lost",
  "rejected",
];

export interface TenderSourceRef {
  key: string;
  name: string;
}

/** Цена с НДС и без НДС по документации закупки (`price_vat_service`). Суммы — строками. */
export interface PriceVat {
  mode: "included" | "excluded" | "not_applicable";
  price_with_vat?: string;
  price_without_vat?: string;
  vat_rate?: string;
  vat_amount?: string;
  /** Какая из цен досчитана, а не указана в документе. */
  computed?: "with_vat" | "without_vat";
  /** Ставка в документе не названа — досчитано по 22 %. */
  rate_assumed?: boolean;
  doc_price?: string;
  matches_platform_price?: boolean;
  document?: string;
  quote?: string;
}

/** Откуда ИНН заказчика (раздел 147): подсказка у ИНН во вкладке «Основное». */
export interface CustomerInnOrigin {
  source: "platform" | "card" | "rusprofile" | "manual" | "none";
  /** Головная организация, если заказчик — филиал: у филиала своего ИНН нет. */
  parent_name: string | null;
  note: string | null;
  by: string | null;
  at: string | null;
}

export interface Tender {
  id: string;
  external_id: string;
  title: string;
  customer_name: string | null;
  customer_inn: string | null;
  organizer_name: string | null;
  procurement_method: string | null;
  status: TenderKanbanStatus | null;
  price: string | null;
  currency: string;
  application_start: string | null;
  application_end: string | null;
  publish_date: string | null;
  okpd2_code: string | null;
  source_url: string | null;
  source: TenderSourceRef;
  /** Все ресурсы, где нашлась закупка (канал «Все», 08.11.2026): своя площадка первой.
   * В остальных каналах пусто. */
  found_in?: TenderSourceRef[];
  // Поля этапов 5-6: до запуска анализа документации остаются пустыми.
  tender_type: TenderTypeCode | null;
  /** Типы закупаемых приборов учёта (коды `METER_KINDS`); null — не определено. */
  meter_kinds: string[] | null;
  /** НМЦК с НДС и без НДС из документации (12.11.2026, раздел 106): разбор кодом, без ИИ.
   * null — в документах не нашлось. */
  price_vat?: PriceVat | null;
  region_organizer_code: string | null;
  region_delivery_code: string | null;
  federal_district_code: number | null;
  ai_comment: string | null;
  /** Прежний статус релевантности — вычисляемый алиас поверх `stage` (раздел 7 ТЗ).
   * В БД такой колонки больше нет, но во внешнем API поле сохранено. */
  relevance_status: RelevanceStatus;
  stage: TenderStage;
  registry_number: string | null;
  /** Номер лота среди записей процедуры на площадке (10.12.2026); null — запись одна. */
  lot_no?: number | null;
  /** «RAD260047485 (2)» — номер с лотом, как в Excel. */
  display_number?: string | null;
  customer_contact_name: string | null;
  customer_contact_phone: string | null;
  customer_contact_email: string | null;
  assignee_id: string | null;
  assignee_name: string | null;
  /** Кто и когда отметил «Релевантна» / «Неактуально» (06.10.2026). */
  relevance_marked_by_id: string | null;
  relevance_marked_by_name: string | null;
  relevance_marked_at: string | null;
  /** Итоговая AI-оценка по профилю (раздел 5.5.1 ТЗ) — главная метрика списка.
   * `null` — расчёт ещё не выполнялся. */
  ai_score: string | null;
  ai_verdict: VerdictCode | null;
  /** Решение ИИ «смотреть / не смотреть» по трём измерениям (17.09.2026);
   * `null` — не выносилось. */
  ai_decision: boolean | null;
  /** Процент победителя МИРТЕК (этап 6) — деталь уровня матрицы соответствия, а не главная
   * метрика: с 03.09.2026 в списке показывается `ai_score`. */
  win_percentage: string | null;
  requirements_count: number;
  /** В избранном ли у текущего пользователя (замечание тестировщика 16.09.2026). */
  is_bookmarked: boolean;
  /** Теги закупки — общие для команды (замечание 17.09.2026). */
  tags: TenderTag[];
  /** Победитель завершённой закупки (раздел «Завершённые», 01.12.2026); `null` — не известен. */
  winner?: TenderWinner | null;
  /** Решение модели «это правда наша закупка». `null` — не проверяли (не то же, что false). */
  ai_relevant: boolean | null;
  ai_relevance_reason: string | null;
  ai_relevance_confidence: number | null;
  /** Кто работал с закупкой (раздел 197): до трёх последних участников — аватары в списке. */
  participants?: PersonRef[];
  participants_count?: number;
  created_at: string;
  updated_at: string;
}

/** Итог завершённой закупки (`tender_winner_service.serialize`, раздел 148 ARCHITECTURE.md):
 * договор в реестре ЕИС (`contract`) — факт, итоговый протокол (`protocol`) — раньше договора. */
export interface TenderWinner {
  name: string | null;
  inn: string | null;
  price: string | null;
  /** Победитель — одно из наших юрлиц («Моя компания»). */
  is_ours: boolean;
  source: "contract" | "protocol" | null;
  source_label: string | null;
  /** Откуда наименование победителя: у 223-ФЗ договор в открытых данных ЕИС без поставщика —
   * победитель из итогового протокола (раздел 231). */
  winner_source?: "contract" | "protocol" | null;
  winner_source_label?: string | null;
  contract_number: string | null;
  contract_price?: string | null;
  /** «Заключён», «Расторгнут», у 44-ФЗ — этап исполнения. */
  contract_status?: string | null;
  execution_end?: string | null;
  concluded_on: string | null;
  source_url: string | null;
  found_at: string | null;
  checked_at: string | null;
  next_check_at: string | null;
  last_error: string | null;
}

// --- Анализ тендера (Этапы 5-6, разделы 5.4-5.5 ТЗ) ---

export type TenderTypeCode =
  | "supply_only"
  | "complex"
  | "works_only"
  | "reverification"
  | "other";

export type RelevanceStatus = "new" | "confirmed" | "rejected";

export type Criticality = "critical" | "important" | "minor";

export type ComplianceStatusCode = "meets" | "partial" | "not_meets" | "no_data";

export type ComplianceSourceCode =
  | "si_type"
  | "product_catalog"
  | "user_manual_fallback"
  | "ai_semantic"
  | "upper_software"
  | "admission_registry"
  | "astra_catalog"
  | "expert_rule"
  | "tz_reference"
  | "human_review";

export type RequirementKind = "product" | "service" | "participant" | "supply";

/** Позиция закупки — строка спецификации заказчика (23.10.2026). */
export interface TenderPosition {
  id: string;
  position_no: string | null;
  lot_number: string;
  name: string;
  unit: string | null;
  /** Число, если количество указано числом; иначе — только `quantity_text`. */
  quantity: string | number | null;
  quantity_text: string | null;
  document_name: string | null;
  quote: string | null;
}

export interface Requirement {
  id: string;
  tender_id: string;
  text: string;
  normalized_text: string | null;
  criticality: Criticality;
  /** К чему требование: товар (идёт в матрицу), работы/услуги или участник (18.09.2026). */
  kind: RequirementKind;
  category: string | null;
  /** Параметр файла «Параметры для ПУ» (1–39) и его название; null — не отнесено. */
  parameter_no: number | null;
  parameter_name: string | null;
  /** Позиция спецификации в закупке из нескольких позиций; null — общее требование (15.10.2026). */
  position?: string | null;
  verified_by_user: boolean;
  created_at: string;
}

export interface ComplianceEntry {
  id: string;
  requirement_id: string;
  manufacturer_id: string;
  manufacturer_name: string;
  status: ComplianceStatusCode;
  explanation: string | null;
  source: ComplianceSourceCode;
  confidence: string | null;
  needs_human_review: boolean;
  /** Действующие оценки специалистов: согласия и исправление (23.10.2026). */
  reviews: ComplianceReview[];
}

export type ComplianceReviewReason = "fact" | "requirement" | "model" | "other";

/** Оценка вердикта ячейки специалистом. Исправление перекрывает ответ модели и уходит
 *  прецедентом в разбор похожих требований других закупок. */
export interface ComplianceReview {
  id: string;
  requirement_id: string | null;
  manufacturer_id: string;
  user_id: string | null;
  user_name: string | null;
  kind: "agree" | "disagree";
  corrected_status: ComplianceStatusCode | null;
  reason: ComplianceReviewReason | null;
  comment: string | null;
  model_status: ComplianceStatusCode | null;
  model_explanation: string | null;
  created_at: string;
}

export interface WinPercentageRow {
  manufacturer_id: string;
  manufacturer_name: string;
  is_mirtek: boolean;
  percentage: string;
  reason_summary: string | null;
  requirements_total: number;
  requirements_scored: number;
  /** Проходит ли прибор производителя; null — расчёт до 25.09.2026. */
  verdict: WinVerdictCode | null;
  /** ТЗ составлено по модели этого производителя («CE207 … или эквивалент»). */
  tz_reference: boolean;
  calculated_at: string;
}

export type WinVerdictCode = "passes" | "caveats" | "fails" | "unknown";

/** Итог производителя по одной позиции закупки (17.11.2026). */
export interface ComplianceGroupResult {
  manufacturer_id: string;
  percentage: string;
  verdict: WinVerdictCode;
  requirements_total: number;
  requirements_scored: number;
}

/** Позиция закупки в матрице: свои требования и свой итог по каждому производителю.
 *  `key === "general"` — требования ко всем позициям сразу. */
export interface ComplianceGroup {
  key: string;
  label: string;
  position_no: string | null;
  quantity_text: string | null;
  unit: string | null;
  requirement_ids: string[];
  results: ComplianceGroupResult[];
}

export interface ComplianceMatrix {
  requirements: Requirement[];
  entries: ComplianceEntry[];
  win_percentages: WinPercentageRow[];
  /** Разбивка по позициям; пусто, если позиция одна. */
  groups?: ComplianceGroup[];
  /** Решения специалистов по нераспознанным требованиям (вкладка «Требования», раздел 228). */
  triage?: RequirementTriage[];
}

export type TriageDecision = "parameter" | "meets_all" | "not_product";

export interface RequirementTriage {
  id: string;
  requirement_id: string | null;
  decision: TriageDecision;
  parameter_no: number | null;
  kind: RequirementKind | null;
  comment: string | null;
  requirement_text: string;
  user_name: string | null;
  created_at: string;
}

/** Параметр файла «Параметры для ПУ» — для отнесения требования (раздел 228). */
export interface MeterParameterRef {
  no: number;
  name: string;
}

/**
 * Фоновая задача анализа или расчёта соответствия. Анализ и расчёт больше не выполняются
 * в HTTP-запросе: карточка тендера получает задачу сразу и опрашивает её состояние,
 * а итог приходит текстом в `message`.
 */
export interface BackgroundJob {
  id: string;
  kind:
    | "tender_analysis"
    | "tender_evaluation"
    | "ai_profile_score"
    | "tender_full_review"
    | "sources_poll"
    | "ai_feedback";
  /** `cancelled` — остановлена: администратор отключил модель, через которую она шла. */
  status: "queued" | "running" | "success" | "error" | "cancelled";
  tender_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  attempts: number;
  /** У опроса площадок — прогресс («Опрос 3 из 9: …»), по завершении — итог. */
  message: string | null;
  /** Задача без тендера (опрос площадок): входные данные и итог по каждой площадке.
   * У полного разбора — итог каждого шага: `analysis`, `evaluation`, `score`. */
  payload: Record<string, unknown> | null;
  /** Почему задача ждёт: `own` — перед ней разборы того же пользователя, `slot` — сервер
   * занят разборами других; `queue_ahead` — сколько их. */
  queue_reason?: "own" | "slot" | null;
  queue_ahead?: number | null;
  /** Кто запустил (раздел 197): второй человек видит «Разбирает {имя}», а не запускает заново. */
  created_by_id?: string | null;
  created_by_name?: string | null;
}

/** Задача в очереди разборов — «Мои разборы» и страница «Логирование». */
export interface JobQueueItem {
  id: string;
  kind: BackgroundJob["kind"];
  kind_label: string;
  status: BackgroundJob["status"];
  tender_id: string | null;
  tender_title: string | null;
  tender_external_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  message: string | null;
  queue_reason: "own" | "slot" | null;
  queue_ahead: number | null;
}

/** Очередь одного пользователя; `user_id` пустой — задачи расписания. */
export interface UserJobQueue {
  user_id: string | null;
  user_name: string;
  running: JobQueueItem[];
  queued: JobQueueItem[];
}

export interface TenderPage {
  items: Tender[];
  total: number;
  limit: number;
  offset: number;
  /** Сколько тендеров каждого статуса попало в выборку ЦЕЛИКОМ, а не на текущую страницу:
   * подсчёт по `items` всегда давал в сумме ровно размер страницы. Ключ `unclassified` —
   * тендеры без статуса. */
  status_counts: Record<string, number>;
  /** Сколько из `total` уже разобрано — с извлечёнными требованиями. */
  analyzed_total: number;
}

/** Доска Kanban. Колонки набираются на сервере независимо друг от друга, поэтому у доски
 * нет пагинации: `columns` — начало каждой колонки, `counts` — сколько в ней всего по
 * текущим фильтрам. Ключ и там, и там — статус (`unclassified` — тендеры без статуса). */
export interface TenderBoard {
  columns: Record<string, Tender[]>;
  counts: Record<string, number>;
  total: number;
  per_column: number;
}

/** Правка классификации человеком (раздел 5.6 ТЗ). Отправляются только изменённые поля:
 * `null` означает «снять значение», поэтому отсутствие ключа и `null` — разные вещи. */
export interface TenderUpdate {
  tender_type?: string | null;
  region_organizer_code?: string | null;
  region_delivery_code?: string | null;
  federal_district_code?: number | null;
  okpd2_code?: string | null;
  customer_inn?: string | null;
  relevance_status?: RelevanceStatus | null;
  stage?: TenderStage | null;
  assignee_id?: string | null;
}

export type HistoryKind = "field_change" | "comment";

export interface TenderHistoryEntry {
  id: string;
  kind: HistoryKind;
  field_name: string | null;
  field_label: string | null;
  old_value: string | null;
  new_value: string | null;
  comment: string | null;
  user_id: string | null;
  user_name: string | null;
  created_at: string;
}

export interface Region {
  code: string;
  name: string;
  federal_district_code: number;
}

export interface FederalDistrict {
  code: number;
  name: string;
}

export interface TenderStats {
  total: number;
  by_status: Record<string, number>;
}

export type DocumentParseStatus = "pending" | "success" | "error";

export type DocumentClassCode =
  | "tz_description"
  | "ssr"
  | "contract"
  | "notice"
  | "protocol"
  | "other";

/** Ответ на создание ручной заявки (`POST /tenders/manual`): тендер, приложенные файлы и
 * поставленная задача анализа (`null`, если анализ не запрашивали или файлов нет). */
export interface ManualRequestOut {
  tender: Tender;
  documents: TenderDocument[];
  job: BackgroundJob | null;
}

export interface TenderDocument {
  id: string;
  file_name: string;
  file_type: string | null;
  parse_status: DocumentParseStatus;
  parse_error: string | null;
  downloaded_at: string | null;
  has_text: boolean;
  /** Автоклассификация типа документа (раздел 5.6 ТЗ, вкладка «Документы»). */
  document_class: DocumentClassCode | null;
  document_class_label: string | null;
  /** Звёздочка «приоритетный источник для расчёта»: помеченный файл уходит в разбор первым. */
  is_priority_source: boolean;
}

// --- Аналитика (раздел 5.6 ТЗ, дашборд) ---

export interface AnalyticsSummary {
  total: number;
  total_amount: string;
  with_price: number;
  average_amount: string;
  deadline_soon: number;
  analysed: number;
  /** Средняя AI-оценка по профилю (раздел 5.5.1 ТЗ) — главная метрика с 03.09.2026. */
  average_ai_score: string | null;
  average_win_percentage: string | null;
  by_status: Record<string, number>;
  by_relevance: Record<string, number>;
  by_type: Record<string, number>;
}

/** Точка ряда динамики. `month` — первое число месяца (YYYY-MM-DD). */
export interface MonthPoint {
  month: string;
  count: number;
  amount: string;
  average_ai_score: string | null;
  average_win_percentage: string | null;
}

export interface RegionRow {
  code: string | null;
  name: string;
  federal_district: string | null;
  count: number;
  amount: string;
}

export interface CustomerRow {
  name: string;
  count: number;
  amount: string;
}

export interface LabelledPercentage {
  label: string;
  percentage: string | null;
  count: number;
}

export interface WinBreakdown {
  by_region: LabelledPercentage[];
  by_type: LabelledPercentage[];
}

/** Плитка состояния системы. `tone` задаёт цвет, `progress` (0..1) — шкалу заполнения. */
export type WidgetTone = "ok" | "warn" | "danger" | "neutral";

export interface AnalyticsWidget {
  key: string;
  title: string;
  value: string;
  caption: string;
  tone: WidgetTone;
  progress: number | null;
}

export interface AnalyticsOverview {
  summary: AnalyticsSummary;
  monthly: MonthPoint[];
  regions: RegionRow[];
  customers: CustomerRow[];
  win_breakdown: WinBreakdown;
  widgets: AnalyticsWidget[];
}

/** Сводка ИИ по всем разделам. При сбое модели заполнено только `error`. */
export interface AiSummary {
  generated_at: string;
  headline: string | null;
  highlights: string[];
  risks: string[];
  actions: string[];
  error: string | null;
}

export interface RegionResponsible {
  region_code: string;
  region_name: string | null;
  responsible_name: string | null;
  manager_name: string | null;
  updated_at: string;
}

/** Строка журнала операций (раздел 5.9 ТЗ) — раздел «Логирование» в настройках. */
export interface LogEntry {
  id: string;
  timestamp: string;
  level: "INFO" | "WARNING" | "ERROR" | "CRITICAL";
  component: string;
  action: string;
  result: string;
  details: string | null;
  user_name: string | null;
}

export interface LogPage {
  items: LogEntry[];
  total: number;
}

export interface LogFacets {
  components: string[];
  levels: string[];
}

/** Настройки почтового канала уведомлений (раздел 5.8 ТЗ). Пароль наружу не отдаётся. */
export interface NotificationSettings {
  is_enabled: boolean;
  is_configured: boolean;
  smtp_host: string | null;
  smtp_port: number;
  smtp_security: "ssl" | "starttls" | "none";
  smtp_username: string | null;
  has_password: boolean;
  from_address: string | null;
  recipients: string | null;
  admin_recipients: string | null;
  trigger_new_relevant: boolean;
  trigger_high_ai_score: boolean;
  trigger_deadline_soon: boolean;
  trigger_critical_error: boolean;
  trigger_documents_updated: boolean;
  trigger_tender_changed: boolean;
  ai_score_threshold: number;
  deadline_days_threshold: number;
  /** Входящая почта площадок по IMAP (раздел 115): запросы заказчика по нашей заявке. */
  imap_enabled: boolean;
  imap_host: string | null;
  imap_port: number;
  imap_folder: string;
  imap_checked_at: string | null;
  imap_last_error: string | null;
  updated_at: string | null;
  updated_by: string | null;
}

/** Запись журнала уведомлений: что система отправила, кому и с каким исходом. */
export interface NotificationEntry {
  id: string;
  created_at: string;
  trigger: string;
  trigger_title: string;
  status: "sent" | "failed" | "skipped";
  channel: string;
  recipients: string | null;
  subject: string;
  body: string | null;
  /**
   * Оформленное тело — только у писем, написанных администратором в редакторе.
   * HTML очищен на сервере по белому списку тегов (`app/services/email_html.py`),
   * поэтому его можно рендерить как разметку, а не как текст.
   */
  body_html: string | null;
  error: string | null;
  tender_id: string | null;
  /** Автор ручной рассылки; у писем по триггерам пусто — их отправила система. */
  sent_by: string | null;
}

/** Адрес для подсказок в поле получателей: кому система уже писала, когда и сколько раз. */
export interface KnownRecipient {
  address: string;
  name: string | null;
  last_sent_at: string | null;
  sent_count: number;
}

/** Ключ доступа внешней системы к API (раздел 5.10 ТЗ — задел под Bitrix24). */
export interface ApiClient {
  id: string;
  name: string;
  key_prefix: string;
  is_active: boolean;
  created_at: string;
  last_used_at: string | null;
}

/** Ответ на выпуск ключа — единственный раз, когда виден сам ключ. */
export interface ApiClientCreated extends ApiClient {
  key: string;
}

/** Раздел карточки закупки с сайта источника: заголовок и пары «поле — значение». */
export interface TenderCardSection {
  title: string;
  fields: [string, string][];
}

export interface TenderCardTable {
  title: string;
  headers: string[];
  rows: string[][];
}

/**
 * Карточка закупки в том виде, в каком её показывает сайт источника: сведения о заказчике и
 * контактах, предоставление документации, лоты, изменения и разъяснения, протоколы,
 * договоры, журнал событий.
 */
export interface TenderCard {
  sections: TenderCardSection[];
  tables: Record<string, TenderCardTable>;
  tab_urls: Record<string, string>;
  fetched_at: string | null;
  /** «eis» — страница ЕИС, «gosplan» — открытые данные ЕИС через Госплан, «sberbank_ast» — площадка. */
  source?: string | null;
}

// --- AI-оценка по профилю (раздел 5.5.1 ТЗ, решение 03.09.2026) ---

export type VerdictCode = "go" | "go_with_reservations" | "no_go";

export type WeakPointSeverity = "significant" | "moderate" | "minor";

/** Ссылка, из которой сложилось число измерения. Без неё цифру нельзя проверить — раздел
 * 5.5.1 ТЗ требует прослеживаемости каждой цифры до источника. */
export interface EvidenceItem {
  type:
    | "requirement"
    | "tender_document"
    | "company_profile_field"
    | "similar_tender"
    | "tender_field"
    /** Реальный протокол участия МИРТЕК в похожей закупке — основная опора History. */
    | "company_participation";
  ref_id: string;
  note: string | null;
}

export interface WeakPoint {
  severity: WeakPointSeverity;
  severity_label: string;
  text: string;
}

export interface RecommendedStrategy {
  verdict: string;
  price: string;
  first_step: string;
}

/** Оценка целиком. `history_score === null` — «недостаточно данных», а НЕ ноль: измерение
 * исключается из итога, а не штрафует его (раздел 5.5.1 ТЗ). */
export interface ChecklistItem {
  title: string;
  status: "met" | "partial" | "not_met" | "unknown" | "not_applicable" | string;
  status_label: string;
  comment: string;
  /** Вес критерия «Задачи». */
  weight: number | null;
  /** Обязательность требования «Компетенций». */
  mandatory: boolean | null;
}

/** Изменение закупки после разбора ИИ — разбор помечен «Информация неактуальная». */
export interface OutdatedEvent {
  title: string;
  event_type: string;
  detected_at: string;
}

export interface AiProfileScore {
  id: string;
  tender_id: string;
  history_score: string | null;
  history_comment: string | null;
  history_evidence: EvidenceItem[];
  task_score: string | null;
  task_comment: string | null;
  task_evidence: EvidenceItem[];
  competencies_score: string | null;
  competencies_comment: string | null;
  competencies_evidence: EvidenceItem[];
  /** Пункты, из статусов которых код посчитал число (25.09.2026). `null` — оценка старше
   * чек-листов; `[]` у «Компетенций» — требований к участнику нет, измерение не применимо. */
  task_checklist: ChecklistItem[] | null;
  competencies_checklist: ChecklistItem[] | null;
  /** Какая модель посчитала оценку; `null` у оценок до 25.09.2026. */
  ai_provider: string | null;
  ai_provider_label: string | null;
  ai_model: string | null;
  overall_score: string | null;
  summary: string | null;
  verdict: VerdictCode | null;
  verdict_label: string | null;
  /** Решение «смотреть / не смотреть» по трём измерениям; сводка решения — служебная и
   * в API не отдаётся. */
  decision: boolean | null;
  /** Заключение (28.09.2026); `null` у оценок до него — карточка показывает прежние блоки. */
  conclusion: AiConclusion | null;
  weak_points: WeakPoint[];
  recommended_strategy: RecommendedStrategy | null;
  similar_tender_ids: string[];
  /** Записи истории участий, на которых построено измерение History. */
  participation_ids: string[];
  company_profile_snapshot: Record<string, unknown> | null;
  calculated_at: string;
  /** Важные изменения закупки после этого разбора; непусто — разбор неактуален. */
  outdated_events?: OutdatedEvent[];
}

export type ConclusionFit = "fit" | "fit_with_caveats" | "not_fit" | "unknown";
export type ConclusionProductStatus = "fits" | "partial" | "not_fits" | "unchecked";

export interface ConclusionProduct {
  product_id: string;
  model: string;
  status: ConclusionProductStatus;
  status_label: string;
  note: string;
}

export interface ConclusionCompetitor {
  manufacturer_id: string;
  manufacturer: string;
  model: string | null;
  product_id: string | null;
  status: "fits" | "partial" | "not_fits";
  status_label: string;
  matrix_verdict: WinVerdictCode | null;
  matrix_percentage: number | null;
  note: string;
}

export interface ConclusionRisk {
  category: string;
  category_label: string;
  severity: "significant" | "moderate" | "minor";
  text: string;
  mitigation: string;
}

export interface ConclusionMetric {
  key: string;
  label: string;
  value: string;
  hint: string | null;
  tone: "good" | "warn" | "bad" | "neutral";
}

/** Заключение ИИ по закупке: подходим ли мы и каким прибором, кто проходит, стратегия,
 * риски, метрики (28.09.2026). Метрики считает код, остальное — модель, сверенная с каталогом. */
export interface AiConclusion {
  fit: ConclusionFit;
  fit_label: string;
  headline: string;
  rationale: string;
  our_products: ConclusionProduct[];
  competitors: ConclusionCompetitor[];
  matrix_built: boolean;
  /** Требований к товару в ТЗ; нет в заключениях до 28.09.2026. */
  product_requirements?: number;
  feedback_response: string | null;
  /** Возражения специалистов по похожим закупкам, учтённые в этом заключении (23.10.2026). */
  precedents?: ConclusionPrecedent[];
  strategy: { approach: string; price: string; steps: string[] } | null;
  risks: ConclusionRisk[];
  metrics: ConclusionMetric[];
}

export interface ConclusionPrecedent {
  feedback_id: string;
  tender_id: string;
  tender_title: string | null;
  tender_external_id: string | null;
  user_name: string | null;
  text: string | null;
  similarity: number;
}

/** Снимок заключения до или после замечания специалиста. */
export interface ConclusionSnapshot {
  score_id: string;
  verdict: VerdictCode | null;
  overall_score: number | null;
  fit: ConclusionFit | null;
  fit_label: string | null;
  headline: string | null;
  rationale: string | null;
  our_products: ConclusionProduct[];
  competitors: ConclusionCompetitor[];
  strategy: AiConclusion["strategy"];
  risks: ConclusionRisk[];
  ai_model: string | null;
  calculated_at: string | null;
}

export interface AiFeedback {
  id: string;
  tender_id: string;
  tender_title: string | null;
  tender_external_id: string | null;
  source_name: string | null;
  user_id: string | null;
  user_name: string | null;
  kind: "agree" | "disagree";
  text: string | null;
  /** recorded — согласие; pending/processing — на пересмотре; applied — учтено; error. */
  status:
    | "recorded"
    | "pending"
    | "processing"
    | "applied"
    | "error"
    // Ответ менеджера (раздел 197): ждёт проверки, отклонён, заменён ответом администратора.
    | "awaiting_review"
    | "rejected"
    | "replaced";
  error: string | null;
  before: ConclusionSnapshot | null;
  after: ConclusionSnapshot | null;
  ai_response: string | null;
  /** Уходит ли несогласие прецедентом в похожие закупки (23.10.2026). */
  share_as_precedent: boolean;
  created_at: string;
  processed_at: string | null;
  user_has_avatar?: boolean;
  /** Ответ менеджера (раздел 197): ждёт проверки администратора или тендерного специалиста (раздел 203) и модели не передаётся. */
  needs_review?: boolean;
  review_outcome?: "accepted" | "edited" | "rejected" | "replaced" | null;
  reviewed_by_id?: string | null;
  reviewed_by_name?: string | null;
  reviewed_by_has_avatar?: boolean;
  reviewed_at?: string | null;
  review_note?: string | null;
  original_text?: string | null;
}

/** Карточка страницы «Тендеры → Ответы» (раздел 197). */
export interface ManagerAnswer extends AiFeedback {
  tender: {
    id: string;
    title: string;
    number: string | null;
    customer_name: string | null;
    price: string | null;
    currency: string | null;
    application_end: string | null;
    source_name: string | null;
    finished: boolean;
  } | null;
  /** Текущее заключение — если закупку разобрали заново после ответа, оно отличается от `before`. */
  current: ConclusionSnapshot | null;
  conclusion_changed: boolean;
}

export type AnswersView = "awaiting" | "accepted" | "rejected" | "all";

export interface ManagerAnswerPage {
  items: ManagerAnswer[];
  total: number;
  counts: Record<AnswersView, number>;
}

/** Человек в списках «кто работал с закупкой»: аватар берётся по `user_id`, если `has_avatar`. */
export interface PersonRef {
  user_id: string | null;
  name: string | null;
  has_avatar: boolean;
  avatar_updated_at?: string | null;
  role?: UserRole | null;
  last_at?: string;
}

/** Вкладка «Информация» карточки закупки (раздел 197). */
export interface TenderInfo {
  views: {
    count: number;
    viewers: (PersonRef & { count: number; last_viewed_at: string })[];
  };
  participants: (PersonRef & { last_at: string; actions: number })[];
  analyses: {
    id: string;
    calculated_at: string;
    is_current: boolean;
    by: PersonRef | null;
    ai_provider: string | null;
    ai_model: string | null;
    overall_score: string | null;
    verdict: string | null;
    decision: boolean | null;
    fit_label: string | null;
    headline: string | null;
    rationale: string | null;
  }[];
  bitrix: { at: string; by: PersonRef; accepted: boolean; deal_id: number | null; error: string | null }[];
  events: { at: string; by: PersonRef; action: string; label: string; kind: string }[];
}

export interface AiFeedbackCreated {
  feedback: AiFeedback;
  job: BackgroundJob | null;
}

export interface AiFeedbackPage {
  items: AiFeedback[];
  total: number;
}

// --- Профиль компании (раздел 7 ТЗ) ---

export interface CompanyLicense {
  name: string;
  number?: string | null;
  issued_at?: string | null;
  valid_until?: string | null;
  issuer?: string | null;
  /** `rusprofile` — запись завела синхронизация; она же её и обновляет. Без источника — ручная. */
  source?: string | null;
}

export interface CompanyPastProject {
  work_type: string;
  customer?: string | null;
  volume?: string | null;
  year?: number | null;
  description?: string | null;
  source?: string | null;
}

/** Откуда взялось значение поля и подтвердил ли его человек (раздел 7 ТЗ). */
export interface FieldSource {
  source: "auto_search" | "manual" | "rusprofile";
  verified_by_user: boolean;
}

/** Досье компании с rusprofile.ru, каким его отдал сайт (18.09.2026). Поля необязательные:
 * у разных компаний разделы разные, а без подписки часть значений скрыта. */
export interface RusprofileDossier {
  card_id: string;
  source_url: string;
  fetched_at: string;
  status?: string | null;
  short_name?: string | null;
  authorized_capital?: string | null;
  ceo_name?: string | null;
  ceo_position?: string | null;
  ceo_since?: string | null;
  headcount?: number | null;
  headcount_year?: number | null;
  average_salary?: string | null;
  tax_regime?: string | null;
  msp_status?: string | null;
  main_okved_code?: string | null;
  main_okved_name?: string | null;
  okved_count?: number | null;
  tax_authority?: string | null;
  codes?: Record<string, string>;
  phones?: string[];
  emails?: string[];
  website?: string | null;
  finance?: {
    year?: number;
    revenue?: string;
    revenue_change?: string;
    profit?: string;
    profit_change?: string;
    net_assets?: string;
    net_assets_change?: string;
    ratings?: Record<string, string | null>;
  };
  founders?: Array<{ name?: string | null; share?: string | null; inn?: string | null }>;
  purchases_summary?: {
    purchases_count?: number;
    purchases_sum?: string;
    contracts_count?: number;
    contracts_sum?: string;
    won?: number;
    lost?: number;
    top_customers?: Array<{ name: string; purchases?: number | null; sum?: string | null }>;
  };
  purchases?: { fetched: number; total_on_site: number | null; wins: number; losses: number; undecided: number };
  arbitration?: string | null;
  inspections?: string | null;
  enforcement?: string | null;
  licenses_note?: string | null;
  branches?: string | null;
  trademarks?: string | null;
  summary_text?: string | null;
  data_hidden?: boolean;
}

/** Ресурсы компании для сверки квалификационных требований (раздел 115). */
export interface CompanyResources {
  staff: Array<{ role: string; count?: number | null; qualification?: string | null }>;
  facilities: Array<{ kind: string; address?: string | null; area?: string | null }>;
  equipment: Array<{ name: string; count?: number | null; note?: string | null }>;
}

export interface CompanyProfile {
  id: string;
  /** Есть только у основной компании — она же «наш производитель» в справочнике. */
  manufacturer_id: string | null;
  /** Основная компания: с ней AI-оценка сравнивает требования тендера, по её ИНН тянется
   * история участий. Ровно одна на систему. */
  is_primary: boolean;
  legal_name: string | null;
  inn: string | null;
  kpp: string | null;
  ogrn: string | null;
  registration_date: string | null;
  legal_address: string | null;
  field_sources: Record<string, FieldSource>;
  years_of_experience: number | null;
  licenses: CompanyLicense[];
  past_projects: CompanyPastProject[];
  resources?: CompanyResources;
  bank_requisites: Record<string, unknown> | null;
  letterhead_file_path: string | null;
  /** Синхронизация с rusprofile.ru: номер карточки, досье и когда обновлялось. */
  rusprofile_card_id: string | null;
  rusprofile_data: RusprofileDossier | null;
  rusprofile_synced_at: string | null;
  updated_at: string;
  /** Считает бэкенд: правило «чем профиль считается заполненным» живёт в одном месте. */
  is_filled: boolean;
  /** Без ИНН историю участий не синхронизировать — она запрашивается именно по нему. */
  has_inn: boolean;
}

export interface CompanyProfileUpdate {
  legal_name?: string | null;
  inn?: string | null;
  kpp?: string | null;
  ogrn?: string | null;
  registration_date?: string | null;
  legal_address?: string | null;
  field_sources?: Record<string, FieldSource>;
  years_of_experience?: number | null;
  licenses?: CompanyLicense[];
  past_projects?: CompanyPastProject[];
  resources?: CompanyResources;
  bank_requisites?: Record<string, unknown> | null;
}

// --- Вкладки карточки (раздел 5.6 ТЗ) ---

export interface ExtraSection {
  key: string;
  title: string;
  points: string[];
}

export interface TenderExtraSections {
  sections: ExtraSection[];
  generated_at: string | null;
}

/** Данные вкладки «Расчёт». Все поля могут быть пустыми: пока агрегаты по нише не собраны,
 * вкладка честно говорит «анализ ещё не запускался» вместо нулей. */
export interface NicheStatistics {
  okpd2_code: string;
  region_code: string | null;
  sample_size: number | null;
  avg_participants: string | null;
  single_participant_share: string | null;
  median_price_reduction_pct: string | null;
  usual_submission_days: number | null;
  top_winners: Array<{
    manufacturer_name: string;
    wins_count?: number;
    win_share_pct?: number;
    typical_discount_pct?: number;
  }>;
  source: string;
  calculated_at: string;
}

export interface SimilarTender {
  tender_id: string;
  title: string;
  customer_name: string | null;
  price: string | null;
  publish_date: string | null;
  similarity_score: string;
}

// --- История участий (раздел 5.6 «Моя компания», раздел 7 ТЗ) ---

/** Три исхода, а не два: снятие с торгов по формальной причине (`disqualified`) — не то же
 * самое, что проигрыш по существу (`lost`), и лечится не ценой, а оформлением заявки. */
export type ParticipationOutcome = "won" | "lost" | "disqualified" | "unknown";

export interface CompanyParticipation {
  id: string;
  tender_id: string | null;
  external_tender_id: string | null;
  tender_title: string | null;
  customer_name: string | null;
  customer_org_id: string | null;
  our_inn: string | null;
  our_bid: string | null;
  price_drop_pct: string | null;
  competitors_count: number | null;
  outcome: ParticipationOutcome;
  outcome_label: string;
  final_contract_value: string | null;
  executed_at: string | null;
  lessons_learned_md: string | null;
  source: "eis_contracts" | "eis_results" | "rusprofile" | "manual";
  source_label: string;
  last_synced_at: string | null;
  created_at: string;
}

export interface ParticipationSummary {
  total: number;
  won: number;
  lost: number;
  disqualified: number;
  unknown: number;
  /** Доля побед среди участий с ИЗВЕСТНЫМ исходом; null, когда таких нет. */
  win_rate: string | null;
  /** Вся история пришла из источника, который знает только о победах (реестр контрактов
   * ЕИС). Тогда 100% — свойство источника, а не факт о компании, и интерфейс обязан это
   * сказать рядом с цифрой. */
  wins_only_data: boolean;
  last_synced_at: string | null;
}

export interface ParticipationList {
  items: CompanyParticipation[];
  summary: ParticipationSummary;
}

export interface ParticipationWrite {
  tender_id?: string | null;
  external_tender_id?: string | null;
  tender_title?: string | null;
  customer_name?: string | null;
  our_inn?: string | null;
  our_bid?: string | null;
  price_drop_pct?: string | null;
  competitors_count?: number | null;
  outcome: ParticipationOutcome;
  final_contract_value?: string | null;
  executed_at?: string | null;
  lessons_learned_md?: string | null;
}

export interface ParticipationSyncResult {
  fetched: number;
  created: number;
  updated: number;
  matched_tenders: number;
  /** Второй шаг: закупки с поданной заявкой, у которых выяснялся исход. */
  checked_submitted: number;
  /** Проигрыши, выведенные из пайплайна: в открытых реестрах их нет. */
  losses_found: number;
}

/** Кандидат автопоиска. Ничего не сохраняет до подтверждения человеком. */
export interface EgrulCandidate {
  legal_name: string | null;
  inn: string | null;
  /** Есть только у rusprofile: в выдаче ЕГРЮЛ КПП отсутствует. */
  kpp: string | null;
  ogrn: string | null;
  registration_date: string | null;
  legal_address: string | null;
  /** Откуда взят кандидат — показывается рядом, чтобы подтверждали зная источник. */
  source: "egrul" | "rusprofile";
  source_url: string | null;
}

// --- Профиль релевантности (раздел 5.1.1 ТЗ) ---

/** Узел классификатора ОКПД2 (`GET /dictionaries/okpd2`). Дерево раскрывается по уровню. */
export interface OkpdNode {
  /** Код или буква раздела (A–U). */
  code: string;
  name: string;
  parent: string | null;
  is_leaf: boolean;
  has_children: boolean;
  /** Что попадает в фильтр при выборе узла: у раздела-буквы — коды его классов. */
  select_codes: string[];
}

/** Личный профиль релевантности специалиста — фильтр на странице тендеров. */
export interface UserRelevanceProfile {
  id: string;
  name: string;
  description: string | null;
  keywords: string[];
  exclusion_keywords: string[];
  okpd2_codes: string[];
  match_mode: "any" | "all";
  /** Как сочетать слова и коды ОКПД2: `narrow` — нужно и то и другое (кода нет — по словам), `either` — достаточно одного. */
  okpd2_mode: "narrow" | "either";
  /** Площадки, на которые действует профиль (ключи источников); пусто — на все. */
  source_keys: string[];
  /** Общий профиль: выбран по умолчанию у всех, ведёт администратор. */
  is_default: boolean;
  is_active: boolean;
  owner_id: string | null;
  owner_name: string | null;
  can_edit: boolean;
  /** Заполнено в ответе на сохранение; в списке — null. */
  matched_count: number | null;
  updated_at: string;
}

export type UserRelevanceProfileInput = Pick<
  UserRelevanceProfile,
  | "name"
  | "description"
  | "keywords"
  | "exclusion_keywords"
  | "okpd2_codes"
  | "match_mode"
  | "okpd2_mode"
  | "source_keys"
  | "is_default"
  | "is_active"
>;

/** Правила профиля без имени — для предпросмотра «что отберёт». */
export type ProfileRules = Pick<
  UserRelevanceProfile,
  "keywords" | "exclusion_keywords" | "okpd2_codes" | "match_mode" | "okpd2_mode" | "source_keys"
>;

export interface ProfilePreview {
  count: number;
  total: number;
  samples: { id: string; title: string; okpd2_code: string | null; publish_date: string | null }[];
}

/** Фраза сбора: чем система ищет закупки на площадках. */
export interface CollectionTerm {
  id: string;
  phrase: string;
  is_active: boolean;
}

/** Воронка отбора (`GET /tenders/funnel`): число закупок на каждом слое. */
export interface SelectionFunnel {
  collected: number;
  /** Из показанных — появились в системе за последние 24 часа (зелёная стрелка в шапке). */
  new_recent: number;
  after_profiles: number;
  profiles: {
    profile_id: string;
    name: string;
    is_default: boolean;
    sources: string[];
    /** Закупок на площадках, к которым профиль привязан. */
    in_scope: number;
    /** Из них подошли профилю. */
    matched: number;
  }[];
  /** Закупки площадок, к которым не привязан ни один выбранный профиль — не сужались. */
  untouched_by_profiles: number;
  /** Профили выбраны явно: такие закупки скрыты, а не показаны без отбора. */
  untouched_hidden: boolean;
  profiles_mode: "any" | "all";
  ai_enabled: boolean;
  after_ai: number;
  shown: number;
  /** Сколько из прошедших все слои спрятала галочка «Скрывать закрытые» (0 — галочка снята). */
  closed_hidden: number;
}

export interface RelevanceRecalcResult {
  processed: number;
  passed: number;
  rejected: number;
}

export interface AiCheckResult {
  checked: number;
  relevant: number;
  rejected: number;
  failed: number;
  messages: string[];
  pending: number;
}

// --- Обучение справочника по Аршину и поиск документации (замечание заказчика 15.09.2026) ---

export interface ModificationsOutcome {
  si_types_scanned: number;
  modifications_seen: number;
  products_created: number;
  products_linked: number;
  already_known: number;
  created_names: string[];
}

export interface DescriptionIngestOutcome {
  si_types_scanned: number;
  documents_fetched: number;
  documents_read: number;
  products_updated: number;
  modifications_decoded: number;
  characteristics_saved: number;
  skipped_up_to_date: number;
  skipped_no_url: number;
  failed: number;
  messages: string[];
}

export interface DiscoveryOutcome {
  products_checked: number;
  found: number;
  not_found: number;
  skipped_have_link: number;
  queries: number;
  messages: string[];
}

export interface ProductDocumentation {
  manual_url: string | null;
  reasons: string[];
  ingest: ManualIngestOutcome | null;
  message: string;
}

// Характеристика вне Приложения C — кандидат на расширение справочника.
export interface UnknownField {
  field_name: string;
  products: number;
  sample: string;
}

// ---------------------------------------------------------------------------
// Реестры допуска: ПП 719 (ГИСП), ЗАК ПАО «Россети», реестр российского ПО
// (замечание тестировщика 16.09.2026). Записи заводятся вручную в карточке модели;
// состояние по датам считает сервер (`registry_records_service.record_state`).

export type AdmissionRegistryKey = "industrial_products" | "rosseti_attestation" | "software_registry";

export type RegistryRecordState = "active" | "expiring" | "expired" | "absent" | "unknown";

export interface RegistryInfo {
  key: AdmissionRegistryKey;
  label: string;
  official_name: string;
  url: string | null;
  mentioned?: boolean;
}

export interface RegistryRecord {
  id: string;
  product_id: string;
  registry: AdmissionRegistryKey;
  presence: "present" | "absent";
  record_number: string | null;
  issued_at: string | null;
  valid_to: string | null;
  url: string | null;
  note: string | null;
  // Баллы записи ГИСП по ПП 719 (28.10.2026): для закупок годится 113 и выше.
  score: number | null;
  verified_by_user: boolean;
  verified_at: string | null;
  // Запись заведена автоматическим опросом реестра; null — человеком.
  auto_found_at: string | null;
  state: RegistryRecordState;
  summary: string;
  updated_at: string;
}

// Опрос реестра допуска (13.10.2026): скачивание выгрузки сервером или файл от человека.
// Модели той же серии и корпуса с тем же значением поля, что было до ручной правки (10.12.2026).
export interface SimilarModel {
  id: string;
  model_name: string;
  current_value: string | null;
}

export interface SimilarModelsResponse {
  models: SimilarModel[];
  applied: number;
}

export interface RegistryPoll {
  id: string;
  registry: AdmissionRegistryKey;
  // rematch — строки прошлого опроса разложены заново по новым правилам (10.12.2026).
  method: "download" | "upload" | "rematch";
  status: "running" | "ok" | "error";
  message: string | null;
  source_url: string | null;
  file_name: string | null;
  rows_total: number;
  rows_relevant: number;
  products_checked: number;
  products_found: number;
  records_saved: number;
  started_at: string;
  finished_at: string | null;
}

export interface RegistryPollStatus {
  registry: AdmissionRegistryKey;
  label: string;
  url: string | null;
  last_poll: RegistryPoll | null;
  last_successful_poll: RegistryPoll | null;
}

export interface RegistryRecordUpsert {
  presence: "present" | "absent";
  record_number?: string | null;
  issued_at?: string | null;
  valid_to?: string | null;
  url?: string | null;
  note?: string | null;
  verified?: boolean;
}

export interface ProductRegistryRow extends RegistryInfo {
  registry: AdmissionRegistryKey;
  state: RegistryRecordState;
  record: RegistryRecord | null;
  // Реестр сверяется автоматически (ГИСП, перечень Россетей).
  pollable: boolean;
  last_poll: RegistryPoll | null;
  last_successful_poll: RegistryPoll | null;
}

export interface TenderRegistryCheck {
  requirements: {
    id: string;
    text: string;
    criticality: Criticality | null;
    registries: AdmissionRegistryKey[];
  }[];
  mentioned_registries: AdmissionRegistryKey[];
  registries: RegistryInfo[];
  manufacturers: {
    manufacturer_id: string;
    name: string;
    is_mirtek: boolean;
    registries: Record<
      string,
      {
        state: RegistryRecordState;
        products: {
          product_id: string;
          model_name: string;
          state: RegistryRecordState;
          summary: string;
          record_number: string | null;
          valid_to: string | null;
          url: string | null;
        }[];
      }
    >;
    /** Годные записи выписки ГИСП на приборы типа закупки — и без модели в каталоге (раздел 229). */
    gisp_extract: {
      record_number: string | null;
      product_name: string;
      score: number | null;
      valid_to: string | null;
    }[];
  }[];
}

/** Подключение к порталу Bitrix24 (08.10.2026): тендеры уходят сделками в воронку. */
export interface Bitrix24Settings {
  is_configured: boolean;
  webhook_masked: string | null;
  portal: string | null;
  category_id: number;
  stage_id: string;
  push_enabled: boolean;
  updated_at: string | null;
  updated_by: string | null;
  last_check_at: string | null;
  last_check_status: "ok" | "error" | null;
  last_check_message: string | null;
}

/** Итог «Проверить подключение» — только чтение стадий и полей сделки. */
export interface Bitrix24CheckResult {
  success: boolean;
  message: string;
  stages: { id: string; name: string }[];
  stage_found: boolean;
  missing_fields: { key: string; title: string }[];
}

/** Итог отправки сделки (в том числе тестовой) в Bitrix24. */
export interface Bitrix24PushResult {
  deal_id: number;
  created: boolean;
  url: string;
  message: string;
}

/** Обработчик приложения «ИИ анализ и решения» на портале (20.10.2026). Секрет не отдаётся. */
export interface BitrixAiSettings {
  receiver_url: string | null;
  secret_set: boolean;
  secret_hint: string | null;
  push_enabled: boolean;
}

export interface BitrixAiPreview {
  tender_id: string;
  payload: Record<string, unknown> & { sections: Record<string, unknown[]> };
  items_count: number;
  size_bytes: number;
}

/** Отслеживание изменений по закупке и журнал событий Bitrix24 (05.11.2026). */
export interface TenderMonitoringEvent {
  event_id: string;
  event_type: string;
  title: string;
  old_value: string | null;
  new_value: string | null;
  detected_at: string;
  delivery: "pending" | "held" | "sent" | "error" | "duplicate";
  type_agreed: boolean;
  error: string | null;
  sent_at: string | null;
  /** Обнаружено после последнего просмотра журнала этим пользователем — зелёная точка. */
  is_new: boolean;
  /** Может повлиять на разбор ИИ (раздел 100 ARCHITECTURE.md). */
  affects_analysis: boolean;
}

export interface TenderMonitoringState {
  enabled: boolean;
  /** Поставлено системой после разбора или выгрузки в Bitrix24. */
  auto: boolean;
  baseline_at: string | null;
  last_checked_at: string | null;
  checks_count: number;
  last_error: string | null;
  has_deal: boolean;
  events: TenderMonitoringEvent[];
  send_result: { status: string; detail: string | null } | null;
  /** Закупка завершена или отменена — наблюдение остановлено (раздел 143). */
  closed: boolean;
  /** Следующая проверка ручного наблюдения (раз в 6 часов); у автоматического — null. */
  next_check_at: string | null;
}

/** Кнопка «Загрузить в Битрикс» на странице тендера (20.10.2026). */
export interface BitrixTenderState {
  can_upload: boolean;
  reason: string | null;
  deal_id: number | null;
  deal_url: string | null;
  last_request: BitrixAiRequest | null;
}

export interface BitrixAiRequest {
  id: string;
  tender_id: string;
  tender_number: string | null;
  tender_title: string | null;
  request_id: string;
  analysis_id: string;
  deal_id_sent: number;
  full_snapshot: boolean;
  items_count: number;
  http_status: number | null;
  response_body: string | null;
  accepted: boolean;
  duplicate: boolean;
  deal_id: number | null;
  deal_created: boolean | null;
  deal_url: string | null;
  error: string | null;
  attempts: number;
  retryable: boolean;
  sent_at: string | null;
  /** Портал принял пакет, но не все строки (`partial_acceptance`, раздел 231). */
  partial?: boolean;
  items_received?: number | null;
  items_accepted?: number | null;
  rejected_items?: Array<{ section: string; type: string; key: string; title: string; code: string; reason: string }>;
}

/** Строка центра уведомлений в шапке (14.10.2026): `mine` — запуск пользователя,
 *  `system` — общий процесс (плановый опрос, обход сайтов, чужой опрос площадок). */
export interface ActivityItem {
  id: string;
  scope: "mine" | "system";
  kind: string;
  title: string;
  subtitle: string | null;
  status: "queued" | "running" | "success" | "error" | "cancelled";
  progress: number | null;
  message: string | null;
  started_at: string;
  finished_at: string | null;
  link: string | null;
  job_id: string | null;
  owner_name: string | null;
  /** Где процесс сейчас («Тендерплан · история: …»), отдельно от `message` (09.12.2026). */
  detail?: string | null;
  /** «Площадка 1 из 3». */
  step?: string | null;
  /** Счётчики хода: сохранено / новых / обновлено. */
  counters?: { key: string; label: string; value: number }[];
  /** Кто принял решение по ответу менеджера (`kind = "answer_review"`, раздел 197). */
  actor_id?: string | null;
  actor_has_avatar?: boolean;
}

export interface ActivityFeed {
  items: ActivityItem[];
}

// ── «Аналитика → Рынок ПУ»: поверки ФГИС «Аршин» (раздел 79 ARCHITECTURE.md) ───────────────

export interface MarketShareRow {
  key: string | number | null;
  name?: string;
  count: number;
  share: number;
}

export interface MarketOverview {
  period: { start: string; end: string; label: string };
  total: number;
  /** Поверки неразмеченных написаний — итог без них неполон. */
  unmapped: number;
  /**
   * Поверено на дату последнего пакета — период вместе с неполным кварталом (раздел 212). null — период не обрезан
   * границей полного квартала (прошлый год, отдельные кварталы или месяцы).
   */
  to_date: { total: number; date: string; since: string } | null;
  manufacturers: MarketShareRow[];
  designs: MarketShareRow[];
  phases: MarketShareRow[];
  interfaces: MarketShareRow[];
  /** Поверки по статусам ПП 890 при остальных фильтрах (09.11.2026). */
  smart_counts: { yes: number; no: number; nodata: number };
}

export interface MarketYearRow {
  name: string;
  manufacturer_id?: number | null;
  years: Record<string, number>;
  total: number;
  designs?: { design: string; years: Record<string, number>; total: number }[];
  companies?: { name: string; manufacturer_id?: number | null; years: Record<string, number>; total: number }[];
}

export interface MarketByYear {
  label: string;
  years: number[];
  rows: MarketYearRow[];
  totals: Record<string, number>;
  total: number;
}

export interface MarketLocalizationRow {
  manufacturer_id: number | null;
  name: string;
  quarters: Record<string, number>;
  total: number;
  scores: { score: number; requirement_year: number | null; quarters: Record<string, number>; total: number }[];
}

export interface MarketLocalization {
  quarters: string[];
  rows: MarketLocalizationRow[];
  totals: Record<string, number>;
  total: number;
  /** Поверки модификаций без даты внесения в РПП — не учтены (11.11.2026). */
  undated: number;
  requirement: number | null;
  requirement_years: number[];
}

export interface MarketStatus {
  last_package: { package_id: string; kind: string; finished_at: string; message: string | null } | null;
  pending_package: { package_id: string; kind: string; status: string; checkpoint: string | null; started_at: string; message: string | null } | null;
  edge: string | null;
  edge_label: string | null;
  loaded_month: string | null;
  new_types: number;
  unmapped_variants: number;
  /** Предложения автозаполнения, ждущие решения (раздел 161). */
  proposals_pending: number;
  /** Написаний с интерфейсом на согласовании (раздел 122). */
  interface_review: number;
  /** Одинаковых обозначений с разными значениями в отчёте (раздел 166). */
  twins?: number;
  /** Характеристик модификаций, предложенных ИИ и ожидающих проверки. */
  attribute_review: number;
  attribute_unresolved: number;
  thresholds: { year: number; min_score: number }[];
  can_edit: boolean;
}

export interface MarketDrillType {
  id: number;
  mit_number: string;
  notation: string | null;
  title: string | null;
  count: number;
}

export interface MarketDrillModification {
  id: number | null;
  name: string;
  phase: string | null;
  design: string | null;
  interface: string | null;
  count: number;
}

export interface MarketDrillVariant {
  id: number;
  raw: string;
  mapped_by: string | null;
  count: number;
}

export interface MarketSample {
  global_id: number;
  org: string | null;
  mi_number: string | null;
  verification_date: string;
  applicable: boolean;
  annulled: boolean;
  /** Карточка поверки во ФГИС «Аршин». */
  url?: string;
  /** Написание модификации — в примерах по исполнению. */
  raw?: string;
}

/** Позиция детализации показателя: написание (или исполнение в локализации). */
export interface MarketExplainPosition {
  key: string;
  variant_id: number | null;
  modification_id: number | null;
  /** Источник ПП 890 у самого написания: manual — решение аналитика, rule — правило по обозначению. */
  variant_smart_source: string | null;
  /** Интерфейс самого написания (раздел 122): источник manual/rule, примечание, согласование. */
  variant_interface?: {
    source: string | null;
    note: string | null;
    review: string | null;
    suggested: string | null;
    modification: string | null;
  };
  type_id: number;
  mit_number: string;
  notation: string | null;
  type_title: string | null;
  modification: string | null;
  raw: string | null;
  mapped_by: string | null;
  manufacturer: string;
  phase: string;
  design: string;
  interface: string;
  counted: number;
  excluded: number;
  basis: string;
  exclusions: { reason: string; count: number }[];
  smart: { key: "yes" | "no" | "nodata"; status: string; reason: string };
  rpp: { in_rpp: boolean | null; score: number | null; requirement_year: number | null; included_at: string | null; record_number: string | null };
  rules: string[];
  /** Расшифровка написания по справочнику кодов типа: «код — значение» построчно (раздел 144). */
  decoding?: string;
  documents: { label: string; url?: string }[];
}

export interface MarketExplain {
  title: string;
  period: string;
  value: number;
  excluded: number;
  reasons: { reason: string; included: boolean; count: number }[];
  positions: MarketExplainPosition[];
  tolerance_pct: number;
  late_publication: string;
}

export interface MarketUnmappedItem {
  id: number;
  raw: string;
  type_id: number;
  mit_number: string;
  notation: string | null;
  manufacturer: string | null;
  count: number;
  last_month: string | null;
  orgs: string[];
  mi_numbers: string[];
}

/** Написание с интерфейсом на согласовании (раздел 122). */
/** Значение поля в отчёте у написания: что, откуда (раздел 166). */
export interface MarketTwinValue {
  value: string | boolean | null;
  source: string | null;
  label: string;
}

export type MarketTwinField = "interface" | "design" | "phase" | "smart_890";

/** Группа одинаковых обозначений с разными значениями в отчёте (раздел 166). */
export interface MarketTwinGroup {
  key: string;
  type_id: number;
  mit_number: string;
  notation: string | null;
  manufacturer: string | null;
  in_report: boolean;
  count: number;
  at_stake: number;
  fields: MarketTwinField[];
  field_titles: string[];
  majority: Partial<Record<MarketTwinField, { value: string | boolean | null; label: string }>>;
  majority_modification: { id: number | null; name: string | null };
  variants: {
    id: number;
    raw: string;
    count: number;
    modification_id: number | null;
    modification: string | null;
    values: Record<MarketTwinField, MarketTwinValue>;
  }[];
}

export interface MarketInterfaceReviewItem {
  id: number;
  raw: string;
  type_id: number;
  mit_number: string;
  notation: string | null;
  manufacturer: string | null;
  in_report: boolean;
  modification_id: number | null;
  modification: string | null;
  modification_interface: string | null;
  suggested: string | null;
  review: string;
  note: string | null;
  count: number;
}

export interface MarketType {
  id: number;
  mit_number: string;
  title: string | null;
  notation: string | null;
  manufacturer_id: number | null;
  manufacturer: string | null;
  cert_valid_to: string | null;
  mpi_years: number | null;
  in_report: boolean;
  review_status: "new" | "included" | "excluded";
  code_notes: string | null;
  /** Таблица кодов интерфейсов: «RF2400/1 = ZigBee», «G/n = ? GSM» (раздел 122). */
  interface_codes: string | null;
  /** «Расшифровка кодов» проверена аналитиком: интерфейс по коду главнее модификации (раздел 158). */
  codes_confirmed: boolean;
  code_entries: number;
  interface_review: number;
  attribute_review: number;
  attribute_unresolved: number;
  has_description: boolean;
  description_type_url: string | null;
  description_type_mirror_url: string | null;
  description_type_version: string | null;
  description_type_fetched_at: string | null;
  created_at: string;
  modifications: number;
  unmapped: number;
  count: number;
}

export interface MarketAttributeMetadata {
  source: "script" | "ai" | "manual" | "import";
  status: "confirmed" | "pending" | "unresolved";
  confidence: string | null;
  reason: string | null;
  evidence: { code: string | null; page: string | null; quote: string }[];
  updated_at: string;
}

export interface MarketModification {
  id: number;
  type_id: number;
  name: string;
  phase: string | null;
  design: string;
  interface: string | null;
  mpi_years: number | null;
  comment: string | null;
  manufacturer_override_id: number | null;
  in_rpp: boolean;
  score: number | null;
  rpp_included_at: string | null;
  rpp_record_number: string | null;
  localization_source: string | null;
  smart_890: boolean | null;
  smart_890_source: string | null;
  smart_890_note: string | null;
  variants: number;
  count: number;
  attributes: Record<string, MarketAttributeMetadata>;
}

export interface MarketCodeEntry {
  id: number;
  type_id: number;
  code: string;
  meaning: string;
  created_at?: string;
  updated_at?: string;
}

/** Что сделала правка «Расшифровки кодов» (раздел 191): где код найден, что изменилось и почему остальное нет. */
export interface MarketCodeEffect {
  code: string | null;
  found: number;
  changed: number;
  kept: { reason: string; count: number; example: string }[];
  warning: string | null;
}

/**
 * Строка «Производители и приборы» — одно обозначение из Аршина (03.12.2026, раздел 153).
 * Характеристики — как в отчёте: у написания, иначе у модификации (`*_by_variant` — откуда).
 * Строка без написания (`variant_id === null`) — модификация, которой в поверках нет.
 */
/** Окно правки ПП 890 / интерфейса (07.12.2026): кого изменит правка и что победит. */
export interface MarketEditScopeVariant {
  id: number;
  raw: string;
  modification_id: number | null;
  value: boolean | string | null;
  /** 'v' — значение задано у обозначения (по коду или решением), 'm' — пришло от модификации */
  pick: "v" | "m";
  own_value: boolean | string | null;
  own_source: string | null;
  own_note: string | null;
  review?: string | null;
  suggested?: string | null;
  count: number;
  follows?: boolean;
}

export interface MarketEditScope {
  field: "smart_890" | "interface";
  variant: MarketEditScopeVariant;
  modification: {
    id: number;
    name: string;
    value: boolean | string | null;
    source: string | null;
    note: string | null;
    manual: boolean;
  } | null;
  siblings: MarketEditScopeVariant[];
  /** Другие написания того же обозначения (пробелы, регистр, кириллица/латиница): решение у строки достаётся и им. */
  twins: MarketEditScopeTwin[];
}

export interface MarketEditScopeTwin {
  id: number;
  raw: string;
  own_value: boolean | string | null;
  own_source: string | null;
  count: number;
  /** получит ли написание решение этой строки (нет — у него своё другое ручное решение) */
  follows: boolean;
}

/** Проверка «Расшифровки кодов»: понят ли код и как читаются обозначения типа (07.12.2026). */
export interface MarketCodePreview {
  type_id: number;
  entries: { id: number; code: string; roles: string[]; ignored: boolean }[];
  samples: {
    raw: string;
    count: number | null;
    groups: { text: string; codes: string[] }[];
    interface: string | null;
    interface_review: string | null;
    interface_suggested: string | null;
    interface_note: string | null;
    design: string | null;
    design_note: string | null;
    phase: string | null;
  }[];
  /** Справочник отмечен проверенным: код главнее модификации. */
  confirmed: boolean;
  /** Проверен таблицей кодов аналитика (МИРТЕК, НАРТИС) — отметкой не снимается. */
  confirmed_by_table: boolean;
  /** Обозначения, где код расходится с модификацией: без отметки — «На согласовании». */
  conflicts: {
    variants: number;
    verifications: number;
    /** Все расходящиеся обозначения (до 2000), самые частые сверху; `id` — для выбора в окне подтверждения. */
    examples: { id: number; raw: string; count: number; code: string; modification: string | null }[];
    /** Код дал тот же интерфейс, что у модификации (раздел 219). */
    agreed?: { variants: number; verifications: number };
    /** Интерфейс по коду не определяется — остаётся из модификации. */
    undecided?: { variants: number; verifications: number };
  };
}

export interface MarketDeviceRow {
  key: string;
  variant_id: number | null;
  raw: string | null;
  excluded_reason: string | null;
  count: number;
  type_id: number;
  mit_number: string;
  notation: string | null;
  type_title: string | null;
  manufacturer: string | null;
  in_report: boolean;
  review_status: "new" | "included" | "excluded";
  modification: (Omit<MarketModification, "variants" | "count"> & { variants?: number; count?: number }) | null;
  phase: string | null;
  design: string | null;
  interface: string | null;
  smart_890: boolean | null;
  phase_by_variant: boolean;
  phase_note: string | null;
  design_by_variant: boolean;
  design_note: string | null;
  interface_by_variant: boolean;
  interface_source: string | null;
  interface_note: string | null;
  interface_suggested: string | null;
  interface_review: string | null;
  smart_by_variant: boolean;
  variant_smart_source: string | null;
  variant_smart_note: string | null;
}

export interface MarketManufacturer {
  id: number;
  name: string;
  synonyms: string[];
  types: number;
  modifications: number;
  attribute_review: number;
  attribute_unresolved: number;
}

export interface MarketCatalogJob {
  key: string;
  label: string;
  state: "running" | "done" | "error";
  result: Record<string, unknown> | null;
  error: string | null;
  started_at?: string;
  updated_at?: string;
  finished_at?: string;
  /** `step`/`steps` — пачки написаний текущего типа, `notation` — его обозначение (08.12.2026). */
  /** Запуск предпросмотра (раздел 161): его предложения видны в карточке, пока задача идёт (08.12.2026). */
  run_id?: number | null;
  progress?: {
    current: number;
    total: number | null;
    mit_number: string | null;
    notation?: string | null;
    failed: number;
    step?: number | null;
    steps?: number | null;
  };
}

export interface MarketGroup {
  id: number;
  name: string;
  members: { manufacturer_id: number; name: string | null; year_from: number | null; year_to: number | null }[];
}

// --- Обновление из интерфейса (09.11.2026, раздел 91 ARCHITECTURE.md) ---

export interface SystemCommit {
  sha: string;
  short: string;
  date: string;
  subject: string;
  author?: string;
}

export type SystemUpdateRunState = "idle" | "queued" | "running" | "success" | "failed" | "interrupted";

export interface SystemUpdateRun {
  state: SystemUpdateRunState;
  /** updated — поставлена новая версия, uptodate — ставить было нечего, error — сбой. */
  result: "updated" | "uptodate" | "error" | null;
  code: number | null;
  started_at: string | null;
  finished_at: string | null;
  requested_by: string | null;
  from_version: SystemCommit | null;
  to_version: SystemCommit | null;
  queued_at: string | null;
  queued_stale: boolean;
  log: string;
}

export interface SystemUpdateStatus {
  mode: "server" | "local" | "unavailable";
  is_git: boolean;
  branch: string;
  remote_url: string | null;
  current: SystemCommit | null;
  can_check: boolean;
  can_install: boolean;
  unavailable_reason: string | null;
  auto_update: boolean;
  run: SystemUpdateRun;
  history: string[];
}

export interface SystemUpdateRelease {
  date: string;
  title: string;
  items: { kind: "new" | "improved" | "fixed"; text: string }[];
}

export interface SystemUpdateCheck {
  state: "up_to_date" | "available" | "ahead" | "diverged" | "error";
  checked_at: string;
  console: string;
  branch: string;
  message?: string;
  current?: SystemCommit | null;
  remote?: SystemCommit;
  commits?: SystemCommit[];
  commit_count?: number | null;
  files_changed?: number;
  shortstat?: string;
  migrations?: string[];
  dependencies?: { python: boolean; npm: boolean; scripts: boolean };
  releases?: SystemUpdateRelease[];
}

/** Лёгкое состояние обновления для шапки и меню (GET /system/update/pulse, 01.12.2026). */
export interface SystemUpdatePulse {
  state: SystemUpdateRunState;
  started_at: string | null;
  queued_at: string | null;
  finished_at: string | null;
  result: SystemUpdateRun["result"];
  /** Только администратору: на GitHub есть новая версия. У остальных — null. */
  update_available: boolean | null;
  remote: SystemCommit | null;
}


// ── Предпросмотр исправлений автозаполнения (раздел 161) ─────────────────────────────────────

export interface MarketProposalItem {
  id: number;
  kind: "mod_new" | "mod_field" | "mapping" | "variant_field";
  field: string | null;
  label: string;
  field_label: string;
  old: string | null;
  new: string | null;
  change: "fill" | "change";
  old_source: string | null;
  /** Почему автоматика так решила (08.12.2026): объяснение модели, правила по коду или шаблона. */
  why: string | null;
  /** Кто решил: `ai` — модель, `script`/`rule` — правило по коду, `auto` — шаблон названия,
   *  `consequence` — следствие новой привязки написания. */
  why_by: string | null;
  why_confidence: string | null;
  evidence: { code?: string | null; page?: string | null; quote?: string | null }[];
  confidence: string | null;
  weight: number;
  status: string;
  fields?: { field: string; label: string; value: string | null; why: string | null }[];
  /** Тип правки для окна (09.12.2026, раздел 174): «Перенос написания», «Новая модификация», «Исправление характеристики»… */
  type_label: string;
  /** Перенос написания: какие характеристики сменятся вместе с записью (пусто — те же). */
  diff?: { field: string; label: string; old: string | null; new: string | null }[];
  /** Старая запись — полное обозначение или запись ИИ ради канала: уборка её удалит. */
  old_junk?: boolean;
}

export interface MarketProposalGroup {
  key: string;
  label: string;
  is_new: boolean;
  weight: number;
  items: MarketProposalItem[];
}

export interface MarketProposalType {
  type_id: number;
  mit_number: string;
  notation: string | null;
  manufacturer: string | null;
  count: number;
  weight: number;
  groups: MarketProposalGroup[];
}

export interface MarketProposalListing {
  types: MarketProposalType[];
  total: number;
  fills: number;
  changes: number;
}

export interface MarketProposalRun {
  id: number;
  label: string;
  kind: string;
  created_at: string;
  finished_at: string | null;
  state: string;
  pending: number;
  weight: number;
}

export interface MarketProposalDecision {
  accepted: number;
  agreed: number;
  superseded: number;
  rejected: number;
  skipped: number;
  /** Удалено полных обозначений, от которых ушли все написания (уборка, раздел 172). */
  dropped?: number;
}

// ── Активность пользователя (10.12.2026, раздел 181 ARCHITECTURE.md) ─────────────────────

export interface UserActionItem {
  id: number;
  created_at: string;
  action: string;
  label: string;
  kind: string;
  kind_label: string;
  tender_id: string | null;
  tender_title: string | null;
  details: string | null;
}

export interface UserActionsPage {
  total: number;
  items: UserActionItem[];
}

export interface UserWorkArea {
  key: string;
  label: string;
  available: boolean;
  total: number;
  month: number;
  last_at: string | null;
}

export interface UserStats {
  last_seen_at: string | null;
  contributions: {
    days: { date: string; count: number }[];
    year_total: number;
    month_total: number;
    prev_month_total: number;
  };
  /** 0 — понедельник. */
  busiest_weekday: { weekday: number; count: number } | null;
  longest_streak: number;
  active_days: number;
  ai: {
    month_calls: number;
    month_tokens: number;
    prev_month_calls: number;
    prev_month_tokens: number;
    total_calls: number;
    areas: { label: string; calls: number; tokens: number }[];
  };
  work: UserWorkArea[];
}

export interface ActivityHeatmap {
  days: number;
  /** 7 строк (пн…вс) × 24 часа, по Москве. */
  cells: number[][];
  total: number;
  previous_total: number;
  active_users: number;
}

