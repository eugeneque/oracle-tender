import { Ban, CheckCircle2, Trophy } from "lucide-react";

import type { TenderFeed } from "../../api/types";
import { STAGE_LABELS, STAGE_ORDER } from "../../api/types";
import { METER_KINDS } from "../../utils/meterKinds";

/**
 * Модель фильтров «Тендеров»: состав, значения по умолчанию и подписи (вынесено из pages/Tenders.tsx
 * 09.12.2026, когда фильтры переехали в боковую панель `TenderFiltersDrawer`). Страница строит по ним
 * запрос, панель — свои разделы; одно место, чтобы подписи и умолчания не разошлись.
 */

/** Канал сбора (28.09.2026): «Стандартные ресурсы» — площадки из «Настройки → Источники
 * тендеров», остальные — закупки, собранные через API внешнего сервиса (Госплан, с 30.09 —
 * Тендерплан). Каналы не смешиваются, и выбор запоминается: кто сравнивает
 * каналы, возвращается к тому же. «Все» (08.11.2026) — все каналы в одной куче: закупка,
 * найденная и ЕИС, и Госпланом, показывается одной карточкой с меткой обоих ресурсов. */
export const FEED_OPTIONS: { value: TenderFeed; label: string; hint: string }[] = [
  {
    value: "all",
    label: "Все",
    hint: "Закупки со всех площадок и сервисов, без повторов; на карточке — где нашлась",
  },
  {
    value: "standard",
    label: "Стандартные ресурсы",
    hint: "Закупки с площадок из «Настройки → Источники тендеров»",
  },
  { value: "gosplan", label: "Госплан", hint: "Закупки, собранные через API Госплана" },
  { value: "tenderplan", label: "Тендерплан", hint: "Закупки, собранные через API Тендерплана" },
];

export interface TendersFilters {
  /** Канал сбора — переключатель «Стандартные ресурсы | Госплан» в шапке страницы. */
  feed: TenderFeed;
  search: string;
  /** Организация-заказчик: все закупки одного заказчика (17.11.2026). */
  customer: string;
  sourceKeys: string[];
  publishFrom: string;
  publishTo: string;
  deadlineFrom: string;
  deadlineTo: string;
  priceMin: string;
  priceMax: string;
  hideExpired: boolean;
  /** Скрывать то, что модель признала чужим. Отдельно от профилей с 05.10.2026: раньше это
   * пряталось за галочкой «Только прошедшие профиль», и было не понять, кто скрыл закупку. */
  hideAiRejected: boolean;
  onlyAiSelected: boolean;
  // Фильтры по результатам ИИ-анализа (Этапы 5-6, раздел 5.6 ТЗ). Пока анализ по тендеру не
  // выполнен, эти поля у него пустые — и он честно не попадает в такую выборку.
  regionCodes: string[];
  tenderTypes: string[];
  meterKinds: string[];
  statuses: string[];
  relevanceStatuses: string[];
  stages: string[];
  /** Префиксы ОКПД2, выбранные деревом классификатора; закупка проходит по любому из них. */
  okpd2: string[];
  /** Личный профиль релевантности (раздел «Профили»); пусто — без профиля. */
  /** Выбранные профили отбора; `null` — общие профили по умолчанию, `[]` — без профилей. */
  relevanceProfileIds: string[] | null;
  /** Как сочетаются несколько профилей на одной площадке: любой из них или все. */
  relevanceProfileMode: "any" | "all";
  winPercentMin: string;
  winPercentMax: string;
  aiScoreMin: string;
  aiScoreMax: string;
  /** Раздел «Избранное» (замечание тестировщика 16.09.2026): только отложенные текущим
   * пользователем закупки — и вне фильтров по умолчанию (срок подачи, профиль), иначе
   * отложенная закупка исчезала бы из раздела, как только у неё истекал срок. */
  favouritesOnly: boolean;
  /** Раздел «Минутки» (04.10.2026): срок подачи заявок истекает в день размещения. В отличие
   * от «Избранного» остальные фильтры действуют: минутка интересна, пока на неё ещё можно
   * успеть подать заявку. */
  minutesOnly: boolean;
  /** Разделы «Релевантные» и «Неактуальные» (06.10.2026): закупки, которые специалист уже
   * отметил в карточке, — общие для всех. Как «Избранное», вне профилей, проверки моделью и
   * скрытия просроченных: иначе у каждого был бы свой список, а смысл раздела в том, что
   * коллеги видят одно и то же. */
  markedList: MarkedList | null;
  // «Завершённые» (01.12.2026) — тоже `markedList`, но это состояние закупки, а не отметка
  // человека: профили и модель действуют, снимается только скрытие просроченных.
  /** Только разобранные закупки (14.10.2026): ИИ-разбор уже извлёк требования. Обычный
   * фильтр поверх текущей выборки — профили, срок подачи и раздел продолжают действовать. */
  analyzedOnly: boolean;
  /** Теги (замечание 17.09.2026): закупка проходит, если у неё есть хотя бы один из них. */
  tagIds: string[];
}

export type MarkedList = "relevant" | "rejected" | "finished";

export const MARKED_LISTS: MarkedList[] = ["relevant", "rejected", "finished"];

export const MARKED_LIST_LABELS: Record<MarkedList, string> = {
  relevant: "Релевантные",
  rejected: "Неактуальные",
  finished: "Завершённые",
};
export const MARKED_LIST_HINTS: Record<MarkedList, string> = {
  relevant: "Закупки, которые специалисты отметили «Релевантна», — общий список для всех.",
  rejected: "Закупки, которые специалисты отметили «Неактуально», — общий список для всех.",
  finished:
    "Закончившиеся закупки и их победители: договор в реестре ЕИС или итоговый протокол. " +
    "Профили отбора действуют, срок подачи — нет.",
};
export const MARKED_LIST_ICONS: Record<MarkedList, typeof CheckCircle2> = {
  relevant: CheckCircle2,
  rejected: Ban,
  finished: Trophy,
};
export const MARKED_LIST_ACTIVE_CLASSES: Record<MarkedList, string> = {
  relevant: "border-emerald-400/40 bg-emerald-500/10 text-emerald-300",
  rejected: "border-zinc-400/40 bg-zinc-500/10 text-zinc-300",
  finished: "border-amber-400/40 bg-amber-500/10 text-amber-300",
};

export function parseMarkedList(value: string | null): MarkedList | null {
  return MARKED_LISTS.find((item) => item === value) ?? null;
}

// По умолчанию скрываем тендеры с истёкшим сроком подачи: собранные тендеры — это broad-поиск
// по ключевым словам, не только активные закупки, поэтому без этого фильтра список на 90%+
// состоит из уже завершённых/исторических записей и создаёт впечатление, что "все просрочены".
export const DEFAULT_FILTERS: TendersFilters = {
  feed: "all",
  search: "",
  customer: "",
  sourceKeys: [],
  publishFrom: "",
  publishTo: "",
  deadlineFrom: "",
  deadlineTo: "",
  priceMin: "",
  priceMax: "",
  hideExpired: true,
  hideAiRejected: true,
  onlyAiSelected: false,
  favouritesOnly: false,
  minutesOnly: false,
  markedList: null,
  analyzedOnly: false,
  tagIds: [],
  regionCodes: [],
  tenderTypes: [],
  meterKinds: [],
  statuses: [],
  relevanceStatuses: [],
  stages: [],
  okpd2: [],
  relevanceProfileIds: null,
  relevanceProfileMode: "any",
  winPercentMin: "",
  winPercentMax: "",
  aiScoreMin: "",
  aiScoreMax: "",
};

export const TENDER_TYPE_OPTIONS = [
  { value: "supply_only", label: "Поставка ИПУ" },
  { value: "complex", label: "Комплекс" },
  { value: "works_only", label: "Работы" },
  { value: "reverification", label: "Переповерка" },
  { value: "other", label: "Прочее" },
];

// Типы приборов (файл «Параметры для ПУ»). Определяются по наименованию при сборе и по
// требованиям после «Разобрать закупку»; закупка без определённого типа в выборку не
// попадает, как и при других фильтрах по незаполненным полям.
export const METER_KIND_OPTIONS = METER_KINDS.map((kind) => ({
  value: kind.value,
  label: kind.short,
  title: kind.label,
}));

export const STATUS_OPTIONS = [
  { value: "collecting_bids", label: "Сбор заявок" },
  { value: "evaluation", label: "Оценка" },
  { value: "completed", label: "Завершено" },
  { value: "cancelled", label: "Отменено" },
];

export const STAGE_OPTIONS = STAGE_ORDER.map((stage) => ({
  value: stage,
  label: STAGE_LABELS[stage],
}));

export const RELEVANCE_OPTIONS = [
  { value: "new", label: "Не проверен" },
  { value: "confirmed", label: "Релевантный" },
  { value: "rejected", label: "Неактуальный" },
];

/** Сколько фильтров отличаются от значений по умолчанию (без учёта строки поиска). */
export function countActiveFilters(filters: TendersFilters): number {
  let count = 0;
  const simpleKeys: Array<keyof TendersFilters> = [
    "customer",
    "priceMin",
    "priceMax",
    "deadlineFrom",
    "deadlineTo",
    "publishFrom",
    "publishTo",
    "aiScoreMin",
    "aiScoreMax",
    "winPercentMin",
    "winPercentMax",
  ];
  for (const key of simpleKeys) {
    const value = filters[key];
    if (typeof value === "string" && value.trim() !== "") count += 1;
  }
  const listKeys: Array<keyof TendersFilters> = [
    "sourceKeys",
    "tenderTypes",
    "meterKinds",
    "statuses",
    "stages",
    "relevanceStatuses",
    "regionCodes",
    "okpd2",
  ];
  for (const key of listKeys) {
    const value = filters[key];
    if (Array.isArray(value) && value.length > 0) count += 1;
  }
  // Галочки считаем, только когда они отличаются от умолчания: включённые по умолчанию
  // «скрывать закрытые» и «только релевантные» не должны выглядеть как ручная настройка.
  if (!filters.hideExpired) count += 1;
  if (!filters.hideAiRejected) count += 1;
  if (filters.onlyAiSelected) count += 1;
  if (filters.favouritesOnly) count += 1;
  if (filters.minutesOnly) count += 1;
  if (filters.markedList) count += 1;
  if (filters.analyzedOnly) count += 1;
  if (filters.tagIds.length > 0) count += 1;
  if (filters.relevanceProfileIds !== null) count += 1;
  return count;
}
