import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  Building2,
  Clock,
  Database,
  Download,
  FilePlus2,
  ListFilter,
  Lock,
  RefreshCw,
  Star,
  X,
} from "lucide-react";

import { ApiError, api, downloadFile } from "../api/client";
import { NAV_ITEMS } from "../components/nav/navConfig";
import type {
  BackgroundJob,
  ManualRequestOut,
  Region,
  Source,
  Tender,
  TenderBoard,
  TenderPage,
  TenderFeed,
  TenderTag,
  SelectionFunnel,
  UserRelevanceProfile,
} from "../api/types";
import {
  CATALOG_SOURCE_TYPES,
  MANUAL_SOURCE_TYPE,
  STAGE_LABELS,
  STAGE_ORDER,
  isExternalFeedSource,
  parseTenderFeed,
} from "../api/types";
import { AppShell } from "../components/AppShell";
import { ConfidenceBar } from "../components/ConfidenceBar";
import { DecisionMark } from "../components/DecisionMark";
import { RelevanceMark } from "../components/RelevanceMark";
import { WinnerMark } from "../components/WinnerMark";
import { NewRequestModal } from "../components/NewRequestModal";
import { OkpdPickerModal } from "../components/OkpdTreePicker";
import { SelectionCounter } from "../components/SelectionFunnelBar";
import { PageHeaderPortal } from "../components/nav/PageHeaderSlot";
import { Breadcrumbs } from "../components/board/Breadcrumbs";
import type { BreadcrumbItem } from "../components/board/Breadcrumbs";
import { Button } from "../components/board/Button";
import { toast } from "../components/board/Feedback";
import { Select } from "../components/board/Field";
import { RowMenu } from "../components/board/Menu";
import { SearchField } from "../components/board/SearchField";
import { Pagination } from "../components/board/Table";
import { Skeleton } from "../components/board/Skeleton";
import { TenderFiltersDrawer } from "../components/tenders/TenderFiltersDrawer";
import {
  DEFAULT_FILTERS,
  FEED_OPTIONS,
  MARKED_LIST_LABELS,
  countActiveFilters,
  parseMarkedList,
} from "../components/tenders/filtersModel";
import type { TendersFilters } from "../components/tenders/filtersModel";
import { SelectionGuideModal } from "../components/SelectionGuide";
import { RelevanceProfilesModal } from "../components/RelevanceProfilesModal";
import { TenderDetailModal } from "../components/TenderDetailModal";
import { TagChip, TagRow } from "../components/tags/TagChip";
import { TenderSplitView } from "../components/tender-views/TenderSplitView";
import { TenderTableView } from "../components/tender-views/TenderTableView";
import { useAuth } from "../context/useAuth";
import { MANAGER_LOCK_HINT, isManager } from "../utils/access";
import { loadTendersView } from "../utils/tendersView";
import type { TenderViewKey } from "../utils/tendersView";
import { foundInLabel } from "../components/FoundInSources";
import type {
  SortDirection,
  SortKey,
} from "../components/tender-views/TenderTableView";
import {
  daysLeft,
  formatPrice,
  percentValue,
  scoreBadgeClass,
} from "../utils/format";

const SELECTED_SOURCES_STORAGE_KEY = "oraclet_selected_source_keys";
// `_v2` (08.11.2026): по умолчанию открываются «Все» — новый ключ, чтобы у всех, у кого
// сохранились «Стандартные ресурсы», страница один раз открылась на «Всех»; дальше
// выбор снова запоминается.
const FEED_STORAGE_KEY = "oraclet_tender_feed_v2";
// Закупка, открытая справа в двухпанельном режиме. sessionStorage, а не адрес: параметры
// адреса здесь снимаются эффектами разделов («Избранное», канал), и выбор слетал бы вместе
// с ними. Нужна только для F5 в той же вкладке браузера (замечание 13.10.2026).
const SELECTED_TENDER_STORAGE_KEY = "oraclet_selected_tender_id";

function loadSelectedTenderId(): string | null {
  try {
    return sessionStorage.getItem(SELECTED_TENDER_STORAGE_KEY);
  } catch {
    return null;
  }
}

function saveSelectedTenderId(id: string | null): void {
  try {
    if (id) sessionStorage.setItem(SELECTED_TENDER_STORAGE_KEY, id);
    else sessionStorage.removeItem(SELECTED_TENDER_STORAGE_KEY);
  } catch {
    // не запомнили — после F5 откроется первая закупка выдачи
  }
}


function loadFeed(): TenderFeed {
  try {
    return parseTenderFeed(localStorage.getItem(FEED_STORAGE_KEY)) ?? "all";
  } catch {
    return "all";
  }
}

function saveFeed(feed: TenderFeed): void {
  try {
    localStorage.setItem(FEED_STORAGE_KEY, feed);
  } catch {
    // не сохранили — канал всё равно переключился
  }
}

// Выбор профилей отбора помнится, пока человек сам его не снимет, но не вечно: через
// неделю без заходов страница снова открывается на общих профилях. Срок продлевается при
// каждом сохранении. «Общие по умолчанию» (null) не хранится — это отсутствие выбора.
const PROFILE_SELECTION_KEY = "oraclet_relevance_profile_selection";
const PROFILE_SELECTION_TTL_MS = 7 * 24 * 60 * 60 * 1000;

function loadProfileSelection(): Partial<TendersFilters> {
  try {
    const raw = localStorage.getItem(PROFILE_SELECTION_KEY);
    if (!raw) return {};
    const saved = JSON.parse(raw) as { ids?: unknown; mode?: unknown; at?: unknown };
    if (
      !Array.isArray(saved.ids) ||
      typeof saved.at !== "number" ||
      Date.now() - saved.at > PROFILE_SELECTION_TTL_MS
    ) {
      localStorage.removeItem(PROFILE_SELECTION_KEY);
      return {};
    }
    const ids = saved.ids.filter((id): id is string => typeof id === "string");
    // Пустой выбор («Без профилей») не восстанавливается (01.12.2026): он остаётся после
    // «Искать во всех закупках», и страница неделю открывалась без отбора — тысячи чужих
    // закупок, а человек не понимал, что поменялось.
    if (ids.length === 0) {
      localStorage.removeItem(PROFILE_SELECTION_KEY);
      return {};
    }
    return {
      relevanceProfileIds: ids,
      relevanceProfileMode: saved.mode === "all" ? "all" : "any",
    };
  } catch {
    return {};
  }
}

function saveProfileSelection(ids: string[] | null, mode: "any" | "all"): void {
  try {
    // «Без профилей» ([]) не хранится — см. `loadProfileSelection`.
    if (ids === null || ids.length === 0) localStorage.removeItem(PROFILE_SELECTION_KEY);
    else localStorage.setItem(PROFILE_SELECTION_KEY, JSON.stringify({ ids, mode, at: Date.now() }));
  } catch {
    // не сохранили — выбор действует до перезагрузки
  }
}

/** Колонки Kanban — этапы внутреннего пайплайна (раздел 5.6 ТЗ, решение 03.09.2026).
 *
 * Раньше доска группировала по `status` — состоянию закупки на площадке. Это отвечало на
 * вопрос «что происходит у заказчика», а не «что происходит у нас»: доска тендерного отдела
 * должна показывать, по каким закупкам заявка уже подана, а какие ждут проверки. `status`
 * при этом никуда не делся — он остался фильтром и бейджем карточки. */
const COLUMN_ACCENTS: Record<string, string> = {
  ai_selected: "bg-indigo-400",
  under_review: "bg-amber-400",
  application_submitted: "bg-sky-400",
  won: "bg-emerald-400",
  lost: "bg-zinc-500",
  rejected: "bg-red-400",
  unclassified: "bg-zinc-700",
};

const COLUMNS: { stage: string; label: string; accent: string }[] = STAGE_ORDER.map(
  (stage) => ({
    stage,
    label: STAGE_LABELS[stage],
    accent: COLUMN_ACCENTS[stage],
  }),
);

function loadSelectedSourceKeys(): string[] | null {
  try {
    const raw = localStorage.getItem(SELECTED_SOURCES_STORAGE_KEY);
    return raw ? (JSON.parse(raw) as string[]) : null;
  } catch {
    return null;
  }
}

function saveSelectedSourceKeys(keys: string[]): void {
  try {
    localStorage.setItem(SELECTED_SOURCES_STORAGE_KEY, JSON.stringify(keys));
  } catch {
    // приватный режим браузера и т.п. — просто не сохраняем, не критично
  }
}

function TenderCard({
  tender,
  onOpen,
}: {
  tender: Tender;
  onOpen: (tender: Tender) => void;
}) {
  const left = daysLeft(tender.application_end);
  const price = formatPrice(tender.price, tender.currency);

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onOpen(tender)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") onOpen(tender);
      }}
      className="cursor-pointer rounded-xl border border-white/[0.08] bg-white/[0.04] p-4 transition-colors hover:border-white/[0.15]"
      title="Открыть карточку тендера"
    >
      <div className="mb-2.5 flex items-center gap-1.5">
        <DecisionMark decision={tender.ai_decision} size="sm" />
        <span className="rounded-md bg-white/5 px-2 py-0.5 text-xs text-zinc-400">
          {foundInLabel(tender)}
        </span>
        <span
          className={`rounded-md border px-1.5 py-0.5 text-[11px] font-medium ${scoreBadgeClass(
            percentValue(tender.ai_score),
          )}`}
          title="AI-оценка по профилю"
        >
          {percentValue(tender.ai_score) === null ? "AI —" : `AI ${percentValue(tender.ai_score)}%`}
        </span>
        {tender.okpd2_code && (
          <span className="rounded-md bg-indigo-500/10 px-2 py-0.5 text-xs text-indigo-400">
            {tender.okpd2_code}
          </span>
        )}
      </div>

      <h3 className="mb-2.5 text-sm font-medium leading-snug text-zinc-100">
        {tender.is_bookmarked && (
          <Star size={12} fill="currentColor" className="mr-1 inline -translate-y-px text-amber-400" aria-label="В избранном" />
        )}
        {tender.title}
      </h3>

      {tender.relevance_status !== "new" && (
        <div className="mb-2.5 flex">
          <RelevanceMark tender={tender} />
        </div>
      )}

      {tender.winner?.name && (
        <div className="mb-2.5 flex">
          <WinnerMark tender={tender} />
        </div>
      )}

      {tender.tags.length > 0 && (
        <div className="mb-2.5">
          <TagRow tags={tender.tags} max={3} />
        </div>
      )}

      <div className="mb-3 flex flex-wrap items-center gap-3 text-xs text-zinc-500">
        {tender.customer_name && (
          <span className="flex min-w-0 items-center gap-1">
            <Building2 size={12} className="shrink-0" />
            <span className="truncate">{tender.customer_name}</span>
          </span>
        )}
        {left !== null && (
          <span
            className={`flex shrink-0 items-center gap-1 ${left <= 5 ? "text-red-400" : ""}`}
          >
            <Clock size={12} />
            {left >= 0 ? `${left} дн.` : "срок истёк"}
          </span>
        )}
      </div>

      <div className="mb-3">
        {/* Процент соответствия характеристик — деталь под главной метрикой: он отвечает на
            вопрос «подходит ли прибор», а решение об участии принимается по AI-оценке
            (раздел 5.5 ТЗ). Пока расчёт не выполнялся, ConfidenceBar покажет «нет данных». */}
        <ConfidenceBar percent={percentValue(tender.win_percentage)} />
      </div>

      {price && (
        <div className="text-sm font-semibold text-zinc-200">{price}</div>
      )}
    </div>
  );
}

function ResourcesModal({
  sources,
  initialSelected,
  onCancel,
  onSave,
}: {
  sources: Source[];
  initialSelected: Set<string>;
  onCancel: () => void;
  onSave: (keys: string[]) => void;
}) {
  const [selected, setSelected] = useState<Set<string>>(
    new Set(initialSelected),
  );

  const toggle = (key: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/60 px-4">
      <div className="w-full max-w-lg rounded-xl border border-white/10 bg-zinc-900 shadow-xl">
        <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-4">
          <h2 className="text-sm font-semibold text-white">
            Источники для синхронизации
          </h2>
          <button
            onClick={onCancel}
            className="text-zinc-500 hover:text-zinc-200"
          >
            <X size={18} />
          </button>
        </div>

        <div className="max-h-[60vh] overflow-y-auto px-5 py-3">
          {sources.map((source) => {
            const disabled = source.adapter_status !== "implemented";
            return (
              <label
                key={source.id}
                className={`flex items-center gap-3 border-b border-white/[0.05] py-2.5 last:border-b-0 ${
                  disabled ? "cursor-not-allowed opacity-40" : "cursor-pointer"
                }`}
                title={
                  disabled
                    ? "Адаптер для этого источника ещё не реализован"
                    : undefined
                }
              >
                <input
                  type="checkbox"
                  checked={selected.has(source.key)}
                  disabled={disabled}
                  onChange={() => toggle(source.key)}
                  className="h-4 w-4 rounded border-white/20 bg-white/5 accent-indigo-500"
                />
                <span className="text-sm text-zinc-200">{source.name}</span>
              </label>
            );
          })}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-white/[0.08] px-5 py-4">
          <button
            onClick={onCancel}
            className="rounded-lg border border-white/10 px-3.5 py-2 text-sm text-zinc-300 hover:bg-white/5"
          >
            Отмена
          </button>
          <button
            onClick={() => onSave(Array.from(selected))}
            className="rounded-lg bg-gradient-to-r from-indigo-500 to-indigo-400 px-3.5 py-2 text-sm font-medium text-snow hover:opacity-90"
          >
            Сохранить
          </button>
        </div>
      </div>
    </div>
  );
}

const PAGE_SIZE = 50;

// Сколько карточек грузим в одну колонку Kanban. Доска набирается не страницей списка, а
// по этому числу на КАЖДУЮ колонку — см. комментарий у `loadBoard`.
const BOARD_COLUMN_SIZE = 20;

/**
 * Фильтры раздела 5.6 ТЗ в query-параметры — единственное место, где они перечислены.
 *
 * Список, доска и выгрузка в Excel обязаны отбирать один и тот же набор тендеров. Раньше
 * каждый собирал параметры сам, тремя почти одинаковыми копиями: добавленный фильтр легко
 * попадал в одну и не попадал в остальные, а расхождение вылезало уже у пользователя —
 * «в таблице вижу, в отчёте нет».
 */
function buildFilterParams(filters: TendersFilters): URLSearchParams {
  const params = new URLSearchParams();
  params.set("feed", filters.feed);
  if (filters.search.trim()) params.set("search", filters.search.trim());
  if (filters.customer.trim()) params.set("customer", filters.customer.trim());
  for (const key of filters.sourceKeys) params.append("source", key);
  if (filters.publishFrom) params.set("publish_date_from", filters.publishFrom);
  if (filters.publishTo) params.set("publish_date_to", filters.publishTo);
  if (filters.deadlineFrom) params.set("deadline_from", filters.deadlineFrom);
  if (filters.deadlineTo) params.set("deadline_to", filters.deadlineTo);
  if (filters.priceMin) params.set("price_min", filters.priceMin);
  if (filters.priceMax) params.set("price_max", filters.priceMax);
  if (filters.favouritesOnly) params.set("bookmarked", "true");
  if (filters.minutesOnly) params.set("same_day", "true");
  if (filters.markedList) params.set("marked", filters.markedList);
  if (filters.analyzedOnly) params.set("analyzed", "true");
  // Разделы «Избранное», «Релевантные», «Неактуальные» — вне личных профилей, проверки
  // моделью и срока подачи: отмеченная закупка не должна пропадать из общего списка.
  // «Завершённые» — не отметка, а состояние закупки: профили и модель действуют (иначе в
  // разделе тысячи чужих закупок), а скрытие просроченных выключено — иначе раздел пуст.
  const finishedSection = filters.markedList === "finished";
  const sharedSection = filters.favouritesOnly || (filters.markedList !== null && !finishedSection);
  for (const id of filters.tagIds) params.append("tag", id);
  if (filters.hideExpired && !sharedSection && !finishedSection) params.set("hide_expired", "true");
  // «Избранное» — вне профилей и проверки моделью: отложенная вручную закупка не должна
  // исчезать из раздела, потому что не подошла под отбор.
  if (filters.hideAiRejected && !sharedSection) params.set("hide_ai_rejected", "true");
  if (filters.onlyAiSelected) params.set("only_ai_selected", "true");
  for (const code of filters.regionCodes) params.append("region", code);
  for (const value of filters.tenderTypes) params.append("tender_type", value);
  for (const value of filters.meterKinds) params.append("meter_kind", value);
  for (const value of filters.statuses) params.append("tender_status", value);
  for (const value of filters.relevanceStatuses)
    params.append("relevance_status", value);
  for (const value of filters.stages) params.append("stage", value);
  for (const code of filters.okpd2) params.append("okpd2", code);
  if (!sharedSection) {
    if (filters.relevanceProfileIds === null) params.set("relevance_profile_default", "true");
    else for (const id of filters.relevanceProfileIds) params.append("relevance_profile", id);
  }
  // Режим сочетания — только для явного выбора: общие профили по умолчанию всегда «любой»
  // (иначе «все», оставшееся от выбора личных профилей, требовало совпасть со всеми общими).
  const profileCount = filters.relevanceProfileIds === null ? 0 : filters.relevanceProfileIds.length;
  if (!sharedSection && profileCount > 1)
    params.set("relevance_profile_mode", filters.relevanceProfileMode);
  if (filters.winPercentMin)
    params.set("win_percentage_min", filters.winPercentMin);
  if (filters.winPercentMax)
    params.set("win_percentage_max", filters.winPercentMax);
  if (filters.aiScoreMin) params.set("ai_score_min", filters.aiScoreMin);
  if (filters.aiScoreMax) params.set("ai_score_max", filters.aiScoreMax);
  return params;
}

function buildTendersQuery(
  filters: TendersFilters,
  sort: { key: SortKey; direction: SortDirection },
  offset: number,
): string {
  const params = buildFilterParams(filters);
  params.set("limit", String(PAGE_SIZE));
  params.set("offset", String(offset));
  params.set("sort_by", sort.key);
  params.set("sort_dir", sort.direction);
  return params.toString();
}

/**
 * Параметры доски Kanban: те же фильтры и та же сортировка, что в списке, но вместо
 * пагинации — размер одной колонки. Общий с выгрузкой сборщик фильтров: разойдись они,
 * пользователь увидел бы на доске не тот набор тендеров, что в таблице.
 */
function buildBoardQuery(
  filters: TendersFilters,
  sort: { key: SortKey; direction: SortDirection },
): string {
  const params = new URLSearchParams(buildFilterParams(filters));
  params.set("per_column", String(BOARD_COLUMN_SIZE));
  params.set("sort_by", sort.key);
  params.set("sort_dir", sort.direction);
  return params.toString();
}

/**
 * Параметры выгрузки в Excel: те же фильтры, что и в списке, но без пагинации и сортировки.
 *
 * Отдельная функция, а не `buildTendersQuery` с вырезанными полями: выгрузка обязана
 * отдавать ВСЕ отобранные строки, а не текущую страницу из пятидесяти, — и случайно
 * унаследованный `offset` превратил бы отчёт в обрезок выдачи.
 */
function buildExportQuery(
  filters: TendersFilters,
  sort: { key: SortKey; direction: SortDirection },
): string {
  // Порядок строк — как в списке (08.12.2026): файл открывают рядом с экраном и сверяют.
  const params = buildFilterParams(filters);
  params.set("sort_by", sort.key);
  params.set("sort_dir", sort.direction);
  return params.toString();
}

// Три вида, а не пять (решение 04.09.2026: «Список» и «Таймплан» убраны как лишние).
// «Список» дублировал левую колонку двухпанельного режима, только без карточки справа, а
// «Таймплан» показывал те же сроки, что видно в таблице. Лишний выбор в переключателе
// стоит внимания на каждом заходе и ничего не даёт взамен.

type ViewKey = TenderViewKey;

export function TendersPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  // Менеджер (раздел 197): новую заявку и сбор с площадок запускает тендерный специалист.
  const readOnly = isManager(useAuth().user);
  const [activeView] = useState<ViewKey>(loadTendersView);
  // Справочник тегов — для чипов в фильтрах. Перечитывается при открытии панели фильтров:
  // тег, заведённый в карточке минуту назад, должен быть виден без перезагрузки.
  const [tags, setTags] = useState<TenderTag[]>([]);
  const [tenders, setTenders] = useState<Tender[]>([]);
  const [sources, setSources] = useState<Source[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  // Синхронизация — фоновая задача сервера (баг 17.09.2026: «бесконечная синхронизация»).
  // Раньше запрос держался открытым на весь опрос — 20–25 минут на девять площадок — и
  // любой перезапуск сервера или таймаут прокси оставлял оверлей крутиться вечно. Теперь
  // здесь лежит состояние задачи, страница опрашивает его раз в две секунды, а при входе
  // подхватывает опрос, запущенный до перезагрузки вкладки.
  const [syncJob, setSyncJob] = useState<BackgroundJob | null>(null);
  const isSyncing = syncJob?.status === "queued" || syncJob?.status === "running";
  const [isExporting, setIsExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isResourcesOpen, setIsResourcesOpen] = useState(false);
  const [isNewRequestOpen, setIsNewRequestOpen] = useState(false);
  // Личные профили релевантности: список для выпадающего выбора и окно управления.
  const [relevanceProfiles, setRelevanceProfiles] = useState<UserRelevanceProfile[]>([]);
  const [isProfilesOpen, setIsProfilesOpen] = useState(false);
  const [isGuideOpen, setIsGuideOpen] = useState(false);
  // Воронка отбора для текущих фильтров — строка над списком и числа в гайде.
  const [funnel, setFunnel] = useState<SelectionFunnel | null>(null);
  // Свёрнуто по умолчанию: базовые поля видны и так, а редкие фильтры отодвигали список
  // тендеров за сгиб экрана.
  const [isFiltersOpen, setIsFiltersOpen] = useState(false);
  // Классификатор ОКПД2 открывается из панели фильтров, но не поверх неё: панель на время
  // выбора закрывается и возвращается после.
  const [isOkpdOpen, setIsOkpdOpen] = useState(false);
  const [selectedSourceKeys, setSelectedSourceKeys] = useState<string[] | null>(
    null,
  );
  const [filters, setFilters] = useState<TendersFilters>(() => ({
    ...DEFAULT_FILTERS,
    feed: parseTenderFeed(searchParams.get("feed")) ?? loadFeed(),
    ...loadProfileSelection(),
  }));
  // Выбор профилей переживает уход со страницы и F5 (замечание 19.11.2026).
  useEffect(() => {
    saveProfileSelection(filters.relevanceProfileIds, filters.relevanceProfileMode);
  }, [filters.relevanceProfileIds, filters.relevanceProfileMode]);
  const feed = filters.feed;
  // Ссылка «Все →» из меню учётной записи ведёт сразу в раздел «Избранное». Эффектом, а не
  // начальным состоянием: со страницы тендеров та же ссылка не перемонтирует компонент, и
  // параметр должен сработать и тогда. Он тут же снимается с адреса, чтобы не залипал в
  // закладках и при обновлении страницы не возвращал раздел насильно.
  useEffect(() => {
    if (!searchParams.has("favourites")) return;
    setOffset(0);
    setFilters((prev) => ({ ...prev, favouritesOnly: true, minutesOnly: false, markedList: null }));
    setSearchParams({}, { replace: true });
  }, [searchParams, setSearchParams]);
  // Быстрый переход (⌘K) из боковой панели: «Искать «…» в закупках» ведёт на
  // `/tenders?search=…`. Параметр одноразовый, как `favourites`: текст уходит в поиск списка,
  // а адрес очищается.
  useEffect(() => {
    const requested = searchParams.get("search");
    if (requested === null) return;
    setOffset(0);
    setFilters((prev) => ({ ...prev, search: requested }));
    setSearchParams({}, { replace: true });
  }, [searchParams, setSearchParams]);
  // Раздел «Минутки» живёт в адресе (`?minutes=1`), в отличие от «Избранного»: у него свой
  // пункт меню, и тот должен подсвечиваться, пока раздел открыт. Поэтому адрес — источник
  // правды: переход по пункту меню включает раздел, переход на «Тендеры» без параметра —
  // выключает, а кнопки на странице меняют адрес через `updateFilters`.
  const minutesInUrl = searchParams.has("minutes");
  useEffect(() => {
    if (filters.minutesOnly === minutesInUrl) return;
    setOffset(0);
    setFilters((prev) => ({
      ...prev,
      minutesOnly: minutesInUrl,
      favouritesOnly: minutesInUrl ? false : prev.favouritesOnly,
    }));
  }, [minutesInUrl, filters.minutesOnly]);
  // «Релевантные» / «Неактуальные» — так же через адрес (`?marked=relevant|rejected`): у
  // разделов свои пункты меню.
  const markedInUrl = parseMarkedList(searchParams.get("marked"));
  useEffect(() => {
    if (filters.markedList === markedInUrl) return;
    setOffset(0);
    setFilters((prev) => ({
      ...prev,
      markedList: markedInUrl,
      favouritesOnly: markedInUrl ? false : prev.favouritesOnly,
      minutesOnly: markedInUrl ? false : prev.minutesOnly,
    }));
  }, [markedInUrl, filters.markedList]);
  // Ссылка «Тендеры Госплана» (Тендерплана) из настроек (`?feed=gosplan`): канал
  // уже выбран начальным состоянием, параметр только запоминается и снимается с адреса.
  useEffect(() => {
    const requested = parseTenderFeed(searchParams.get("feed"));
    if (requested === null) return;
    setOffset(0);
    setFilters((prev) => ({ ...prev, feed: requested, sourceKeys: [] }));
    saveFeed(requested);
    setSearchParams({}, { replace: true });
  }, [searchParams, setSearchParams]);
  /** Сколько фильтров сейчас сужают выдачу — цифра на кнопке «Фильтры».
   *
   * Нужна именно потому, что панель свёрнута: спрятанный фильтр иначе становится невидимой
   * причиной пустого списка, и человек ищет ошибку в данных, а не в своих настройках. Поиск
   * не считается — он на виду в той же строке. */
  const activeFilterCount = countActiveFilters(filters);
  // Справочник тегов перечитывается при открытии панели: тег, заведённый в карточке минуту
  // назад, должен быть виден без перезагрузки.
  const openFilters = () => {
    setIsFiltersOpen(true);
    void api.get<TenderTag[]>("/tags").then(setTags).catch(() => undefined);
  };
  // Путь в шапке: «Тендеры» или «Тендеры › Избранное». Нажатие на «Тендеры» выходит из раздела.
  const sectionLabel = filters.favouritesOnly
    ? "Избранное"
    : filters.minutesOnly
      ? "Минутки"
      : filters.markedList
        ? MARKED_LIST_LABELS[filters.markedList]
        : null;
  const crumbs: BreadcrumbItem[] = [
    {
      id: "tenders",
      label: "Тендеры",
      // Значок — тот же, что у «Тендеров» в меню (KanbanSquare), берётся из навигации, а не задаётся здесь.
      icon: NAV_ITEMS.find((item) => item.to === "/tenders")?.icon,
      onPress: () => updateFilters({ favouritesOnly: false, minutesOnly: false, markedList: null }),
    },
    ...(sectionLabel ? [{ id: "section", label: sectionLabel }] : []),
  ];
  const [openTender, setOpenTender] = useState<Tender | null>(null);
  // Выбранная закупка двухпанельного режима — отдельно от `openTender`: там карточка
  // открывается модалкой поверх списка, здесь живёт в правой панели постоянно.
  const [selectedTender, setSelectedTender] = useState<Tender | null>(null);
  const [regions, setRegions] = useState<Region[]>([]);
  // Сколько закупок собрано всего — знаменатель для строки «показано N из M»: список по
  // умолчанию отфильтрован (открытые, прошедшие профиль), и без знаменателя это не видно.
  const [total, setTotal] = useState(0);
  // Сколько из `total` уже разобрано — отдельным числом рядом с общим (14.10.2026).
  // `null` — не знаем (доска его не считает), тогда чип раздела показывается без числа.
  const [analyzedTotal, setAnalyzedTotal] = useState<number | null>(null);
  const [board, setBoard] = useState<TenderBoard | null>(null);
  const [offset, setOffset] = useState(0);
  const [sort, setSort] = useState<{ key: SortKey; direction: SortDirection }>({
    key: "publish_date",
    direction: "desc",
  });

  // Номер последнего запроса списка, доски и воронки (01.12.2026): ответ на устаревший запрос
  // отбрасывается. Без этого медленный ответ по профилям приходил после быстрого «без
  // профилей» (или наоборот) и затирал его — в списке оказывалась выдача не тех фильтров,
  // что выбраны: «моментами нормальные, моментами 7 тысяч левых».
  const listRequestSeq = useRef(0);
  const funnelRequestSeq = useRef(0);

  const loadTenders = useCallback(
    async (
      activeFilters: TendersFilters,
      activeSort: { key: SortKey; direction: SortDirection },
      activeOffset: number,
    ) => {
      const seq = ++listRequestSeq.current;
      try {
        const query = buildTendersQuery(
          activeFilters,
          activeSort,
          activeOffset,
        );
        const page = await api.get<TenderPage>(`/tenders?${query}`);
        if (seq !== listRequestSeq.current) return;
        setTenders(page.items);
        setTotal(page.total);
        setAnalyzedTotal(page.analyzed_total);
        setError(null);
      } catch (err) {
        if (seq !== listRequestSeq.current) return;
        setError(
          err instanceof ApiError
            ? err.message
            : "Не удалось загрузить тендеры",
        );
      }
    },
    [],
  );

  /**
   * Загрузка доски Kanban — отдельным запросом, а не из страницы списка.
   *
   * Страница отдаёт сквозной срез в 50 записей по одной сортировке, и колонки доставались
   * ей как придётся: при сортировке по сроку подачи по возрастанию первые полсотни — это
   * закупки 2010-2015 годов со статусом «Завершено», и доска показывала одну заполненную
   * колонку из пяти. Снятие галочки «скрывать закрытые» при этом ОПУСТОШАЛО «Сбор заявок»
   * вместо того, чтобы что-то добавить. Сервер набирает каждую колонку своей выборкой.
   */
  const loadBoard = useCallback(
    async (
      activeFilters: TendersFilters,
      activeSort: { key: SortKey; direction: SortDirection },
    ) => {
      const seq = ++listRequestSeq.current;
      try {
        const query = buildBoardQuery(activeFilters, activeSort);
        const nextBoard = await api.get<TenderBoard>(`/tenders/board?${query}`);
        if (seq !== listRequestSeq.current) return;
        setBoard(nextBoard);
        setError(null);
      } catch (err) {
        if (seq !== listRequestSeq.current) return;
        setError(
          err instanceof ApiError ? err.message : "Не удалось загрузить доску",
        );
      }
    },
    [],
  );

  useEffect(() => {
    // Только площадки закупок: `/sources` отдаёт вместе с ними источники справочника
    // продукции (ФГИС, сайты производителей), а фильтр «Площадки» и модалка «Ресурсы»
    // описывают, откуда берутся тендеры. Опрос их и так пропускает (`poll_sources`), но в
    // списке они выглядели как площадки, по которым можно фильтровать закупки.
    void api
      .get<Source[]>("/sources")
      .then((all) => setSources(all.filter((s) => !CATALOG_SOURCE_TYPES.includes(s.type))));
    void api.get<Region[]>("/dictionaries/regions").then(setRegions);
    void api.get<TenderTag[]>("/tags").then(setTags).catch(() => setTags([]));
    void api
      .get<UserRelevanceProfile[]>("/relevance/profiles")
      .then((list) => {
        setRelevanceProfiles(list);
        // Запомненный выбор мог указывать на профиль, удалённый с тех пор: снимаем его,
        // иначе список ответил бы «профиль не найден».
        setFilters((prev) =>
          prev.relevanceProfileIds === null
            ? prev
            : { ...prev, relevanceProfileIds: prev.relevanceProfileIds.filter((id) => list.some((item) => item.id === id)) },
        );
      })
      .catch(() => setRelevanceProfiles([]));
  }, []);

  /** Перечитывает профили после правки в окне управления. Профиль, которого больше нет
   * (удалён здесь или другим сотрудником), из фильтра снимается — иначе список отвечал бы
   * ошибкой «профиль не найден». */
  const reloadRelevanceProfiles = useCallback(async () => {
    try {
      const list = await api.get<UserRelevanceProfile[]>("/relevance/profiles");
      setRelevanceProfiles(list);
      setFilters((prev) => ({
        ...prev,
        relevanceProfileIds:
          prev.relevanceProfileIds === null
            ? null
            : prev.relevanceProfileIds.filter((id) => list.some((item) => item.id === id)),
      }));
    } catch {
      // оставляем прежний список: выбор профиля не должен ломать страницу
    }
  }, []);

  // Воронка отбора — по текущему каналу и фильтрам: «собрано» у Госплана своё, и общий
  // знаменатель выдавал бы «12 из 17 800» там, где в канале три сотни закупок.
  const loadFunnel = useCallback((activeFilters: TendersFilters) => {
    const seq = ++funnelRequestSeq.current;
    return api
      .get<SelectionFunnel>(`/tenders/funnel?${buildFilterParams(activeFilters).toString()}`)
      .then((nextFunnel) => {
        if (seq === funnelRequestSeq.current) setFunnel(nextFunnel);
      })
      .catch(() => {
        if (seq === funnelRequestSeq.current) setFunnel(null);
      });
  }, []);

  // Площадки стандартного канала: Госплан и Тендерплан — отдельные каналы со своей
  // кнопкой сбора, в фильтре «Площадки» и в «Площадках для синхронизации» им не место.
  const standardSources = sources.filter((s) => !isExternalFeedSource(s.type));
  // Общие профили по умолчанию — то, что выбрано, пока человек не трогал меню «Профиль».
  const defaultProfileIds = relevanceProfiles
    .filter((item) => item.is_default && item.is_active)
    .map((item) => item.id);
  const selectedProfileIds = filters.relevanceProfileIds ?? defaultProfileIds;
  // Личный профиль, выбранный поверх общих по умолчанию, их заменяет. Иначе он дописывался
  // к общим, и при «любой» выдача оставалась их объединением — профиль ничего не сужал, и
  // казалось, что фильтр не работает. Общие можно вернуть галочками явно.
  const applyProfileSelection = (ids: string[]) => {
    const personal = ids.filter((id) => !defaultProfileIds.includes(id));
    updateFilters({
      relevanceProfileIds:
        filters.relevanceProfileIds === null && personal.length > 0 ? personal : ids,
    });
  };
  const profilesLabel =
    filters.relevanceProfileIds === null
      ? "Общие профили"
      : selectedProfileIds.length === 0
        ? "Без профилей"
        : selectedProfileIds.length === 1
          ? relevanceProfiles.find((item) => item.id === selectedProfileIds[0])?.name ?? "Профиль"
          : `Профили (${selectedProfileIds.length})`;
  const feedLabel = FEED_OPTIONS.find((option) => option.value === feed)?.label ?? "";

  const changeFeed = (next: TenderFeed) => {
    if (next === feed) return;
    saveFeed(next);
    setOffset(0);
    setSelectedTender(null);
    setFilters((prev) => ({ ...prev, feed: next, sourceKeys: [] }));
  };

  // Перезагрузка при любом изменении фильтров, сортировки или страницы, с небольшим
  // дебаунсом — чтобы ввод в поле поиска не бил по API на каждое нажатие клавиши.
  // Kanban ходит за доской, остальные виды — за страницей списка: у доски своя выборка на
  // каждую колонку, и грузить ради неё страницу списка незачем.
  useEffect(() => {
    setIsLoading(true);
    const timer = setTimeout(() => {
      const request =
        activeView === "kanban"
          ? loadBoard(filters, sort)
          : loadTenders(filters, sort, offset);
      void request.finally(() => setIsLoading(false));
    }, 300);
    return () => clearTimeout(timer);
  }, [filters, sort, offset, activeView, loadTenders, loadBoard]);

  // Воронка — отдельным запросом и с тем же дебаунсом: её считают несколько подсчётов по
  // базе, и ждать её списку незачем.
  useEffect(() => {
    if (filters.favouritesOnly) return;
    const timer = setTimeout(() => void loadFunnel(filters), 350);
    return () => clearTimeout(timer);
  }, [filters, loadFunnel]);

  // Смена фильтров или сортировки возвращает на первую страницу: иначе после сужения
  // выборки пользователь оказывается на пустой пятой странице и решает, что ничего не нашлось.
  const updateFilters = (patch: Partial<TendersFilters>) => {
    setOffset(0);
    const minutesChanged = patch.minutesOnly !== undefined && patch.minutesOnly !== minutesInUrl;
    const markedChanged = patch.markedList !== undefined && patch.markedList !== markedInUrl;
    if (minutesChanged || markedChanged) {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (minutesChanged) {
            if (patch.minutesOnly) next.set("minutes", "1");
            else next.delete("minutes");
          }
          if (markedChanged) {
            if (patch.markedList) next.set("marked", patch.markedList);
            else next.delete("marked");
          }
          return next;
        },
        { replace: true },
      );
    }
    setFilters((prev) => ({ ...prev, ...patch }));
  };

  const changeSort = (key: SortKey, direction: SortDirection) => {
    setOffset(0);
    setSort({ key, direction });
  };

  // «Завершённые» открываются по дате итогов, свежие сверху (01.12.2026): по дате размещения
  // вчерашние итоги терялись среди закупок, размещённых месяцы назад. Вне раздела сортировка
  // по итогам смысла не имеет — возвращается обычная. Только на переходе в раздел и из него:
  // выбор человека внутри раздела не перебивается.
  const finishedSection = filters.markedList === "finished";
  const wasFinishedSection = useRef(finishedSection);
  useEffect(() => {
    if (wasFinishedSection.current === finishedSection) return;
    wasFinishedSection.current = finishedSection;
    setOffset(0);
    if (finishedSection) setSort({ key: "result_date", direction: "desc" });
    else setSort((prev) => (prev.key === "result_date" ? { key: "publish_date", direction: "desc" } : prev));
  }, [finishedSection]);

  /** Правка в карточке (релевантность, классификация) должна быть видна в списке сразу —
   * без перезапроса всей страницы. */
  const replaceTender = useCallback((updated: Tender) => {
    setTenders((prev) =>
      prev.map((item) => (item.id === updated.id ? updated : item)),
    );
    // В карточке могли завести новый тег — справочник для фильтров должен его знать.
    setTags((prev) => {
      const known = new Set(prev.map((tag) => tag.id));
      const fresh = updated.tags.filter((tag) => !known.has(tag.id));
      return fresh.length === 0 ? prev : [...prev, ...fresh].sort((a, b) => a.name.localeCompare(b.name, "ru"));
    });
    setOpenTender((current) =>
      current && current.id === updated.id ? updated : current,
    );
    setSelectedTender((current) =>
      current && current.id === updated.id ? updated : current,
    );
  }, []);

  // В двухпанельном режиме правая панель не должна встречать пустотой: как только выдача
  // загрузилась, показываем первую закупку. Выбор пользователя при этом не сбрасывается —
  // только если выбранная закупка выпала из текущей выборки.
  useEffect(() => {
    if (activeView !== "split") return;
    if (tenders.length === 0) {
      setSelectedTender(null);
      return;
    }
    setSelectedTender((current) => {
      if (current && tenders.some((item) => item.id === current.id)) return current;
      // После F5 — та же закупка, что была открыта, если она есть в выдаче.
      const remembered = current === null ? loadSelectedTenderId() : null;
      return tenders.find((item) => item.id === remembered) ?? tenders[0];
    });
  }, [activeView, tenders]);

  useEffect(() => {
    if (activeView === "split" && selectedTender) saveSelectedTenderId(selectedTender.id);
  }, [activeView, selectedTender]);

  useEffect(() => {
    if (sources.length === 0) return;
    const saved = loadSelectedSourceKeys();
    if (saved) {
      setSelectedSourceKeys(saved.filter((key) => !isExternalFeedSource(key)));
      return;
    }
    const defaultKeys = sources
      .filter((s) => s.adapter_status === "implemented" && !isExternalFeedSource(s.type))
      .map((s) => s.key);
    setSelectedSourceKeys(defaultKeys);
    saveSelectedSourceKeys(defaultKeys);
  }, [sources]);

  // Колонки приходят с сервера уже разложенными по этапам — группировать нечего.
  const boardColumns = board?.columns ?? {};
  const boardCounts = board?.counts ?? {};
  // Число закупок в строке состояния: у доски нет страницы списка и `total` не приходит —
  // считаем по счётчикам колонок, иначе на Kanban стояло бы «0 закупок».
  const shownTotal =
    activeView === "kanban"
      ? Object.values(boardCounts).reduce((sum, count) => sum + count, 0)
      : total;

  const syncSources = async (keys: string[]) => {
    if (keys.length === 0) return;
    setError(null);
    try {
      setSyncJob(await api.post<BackgroundJob>("/sources/poll", { source_keys: keys }));
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Не удалось запустить синхронизацию",
      );
    }
  };

  // При входе на страницу — подхватить идущий опрос (запущен до перезагрузки вкладки или
  // другим пользователем). Завершённый в прошлом не показываем: его итог уже видели.
  useEffect(() => {
    void api
      .get<BackgroundJob | null>("/sources/poll/current")
      .then((job) => {
        if (job && (job.status === "queued" || job.status === "running")) setSyncJob(job);
      })
      .catch(() => undefined);
  }, []);

  // Опрос состояния задачи, пока она идёт. Площадки сохраняются порциями по 100 записей
  // (правка 17.09.2026), и после каждой порции список перечитывается тихо — без «Загрузка…»
  // и без сброса выбранной закупки, — но не чаще раза в десять секунд: на большой выдаче
  // порции идут каждые пару секунд. По завершении — итог и последнее перечитывание.
  useEffect(() => {
    if (!isSyncing) return;
    let lastMessage = syncJob?.message ?? null;
    let lastRefreshAt = 0;
    const timer = setInterval(() => {
      void api
        .get<BackgroundJob | null>("/sources/poll/current")
        .then((job) => {
          if (!job) return;
          setSyncJob(job);
          const progressed = job.message !== lastMessage;
          lastMessage = job.message;
          if (
            progressed &&
            job.status === "running" &&
            Date.now() - lastRefreshAt > 10_000
          ) {
            lastRefreshAt = Date.now();
            void (activeView === "kanban"
              ? loadBoard(filters, sort)
              : loadTenders(filters, sort, offset));
          }
          if (job.status === "success") {
            // Итог с ошибками (нет токена, площадка не ответила) — красной плашкой с причиной:
            // зелёное «ошибок 1» читалось как успех (08.12.2026).
            // Ошибку ставим после перечитывания списка: удачная загрузка списка сбрасывает
            // плашку ошибки, и причина пропадала, не успев показаться.
            const message = job.message ?? "Синхронизация завершена";
            const failed = /ошибок \d/.test(message);
            if (!failed) toast(message);
            void (activeView === "kanban"
              ? loadBoard(filters, sort)
              : loadTenders(filters, sort, offset)
            ).finally(() => {
              if (failed) setError(message);
            });
            void loadFunnel(filters);
          } else if (job.status === "error") {
            setError(`Синхронизация прервана: ${job.message ?? "неизвестная ошибка"}`);
          }
        })
        .catch(() => undefined);
    }, 2_000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `syncJob.message` нужен только как стартовое значение
  }, [isSyncing, activeView, filters, sort, offset, loadBoard, loadTenders, loadFunnel, feed]);

  /** Выгрузка в Excel (раздел 5.7 ТЗ) — по текущим фильтрам списка, а не по всей базе:
   * пользователь только что отобрал нужное, и отчёт должен повторять именно этот срез. */
  const exportXlsx = async () => {
    setIsExporting(true);
    try {
      const query = buildExportQuery(filters, sort);
      const { fileName, rows } = await downloadFile(
        `/export/tenders.xlsx${query ? `?${query}` : ""}`,
        "sova-tenders.xlsx",
      );
      // Итог — всплывающим сообщением (Toast BoardUI, 09.12.2026): зелёная плашка над списком
      // сдвигала его и висела, пока её не закроют.
      toast(
        rows === null
          ? `Файл ${fileName} выгружен`
          : `Выгружено ${new Intl.NumberFormat("ru-RU").format(rows)} строк — файл ${fileName}`,
      );
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Не удалось сформировать выгрузку", "error");
    } finally {
      setIsExporting(false);
    }
  };

  /** Заявка создана: закрываем форму, перечитываем список (она должна появиться в нём и на
   * доске) и сразу открываем карточку — там виден ход анализа и извлечённые требования. */
  const handleRequestCreated = (result: ManualRequestOut) => {
    setIsNewRequestOpen(false);
    toast(
      result.job
        ? `Заявка ${result.tender.external_id} создана, ИИ-анализ документов запущен`
        : `Заявка ${result.tender.external_id} создана`,
    );
    void (activeView === "kanban"
      ? loadBoard(filters, sort)
      : loadTenders(filters, sort, offset));
    if (activeView === "split") setSelectedTender(result.tender);
    else setOpenTender(result.tender);
  };

  const handleSaveResources = (keys: string[]) => {
    setSelectedSourceKeys(keys);
    saveSelectedSourceKeys(keys);
    setIsResourcesOpen(false);
    void syncSources(keys);
  };

  return (
    <AppShell>
      {/* Колонка на всю высоту: шапка, фильтры и переключатель видов зафиксированы, а
          прокручивается только содержимое. Раньше скроллилась вся страница, и в
          двухпанельном режиме приходилось сначала пролистать её, и только потом — карточку
          закупки. `min-h-0` обязателен: без него flex-потомок не сжимается и внутренний
          скролл не включается. */}
      <div className="flex h-full flex-col px-6 pb-4 pt-4">
        {/* Строка заголовка — в шапке приложения (09.12.2026, упрощение «Тендеров»): раньше в
            шапке стоял поиск, а заголовок, число закупок и действия занимали под ней ещё строку.
            Теперь шапка — это и есть заголовок страницы: путь («Тендеры › Избранное»), сколько
            закупок в списке, сколько новых за сутки (зелёным) и сколько скрыто отбором
            (красным), действия; справа от них остаются только Wiki и уведомления. Страница
            поднялась на строку. */}
        <PageHeaderPortal>
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <Breadcrumbs items={crumbs} size="lg" className="shrink-0" />
            <SelectionCounter
              funnel={funnel}
              isLoading={isLoading}
              feedLabel={feedLabel}
              profilesLabel={profilesLabel}
              favouritesOnly={filters.favouritesOnly}
              favouritesTotal={shownTotal}
              onExitFavourites={() => updateFilters({ favouritesOnly: false })}
              onClearProfiles={() => updateFilters({ relevanceProfileIds: [] })}
              onDisableAi={() => updateFilters({ hideAiRejected: false })}
              onShowClosed={() => updateFilters({ hideExpired: false })}
              onResetFilters={() =>
                updateFilters({
                  ...DEFAULT_FILTERS,
                  feed,
                  hideExpired: false,
                  relevanceProfileIds: filters.relevanceProfileIds,
                  relevanceProfileMode: filters.relevanceProfileMode,
                  hideAiRejected: filters.hideAiRejected,
                  minutesOnly: filters.minutesOnly,
                  markedList: filters.markedList,
                })
              }
              onOpenGuide={() => setIsGuideOpen(true)}
              onEditProfiles={() => setIsProfilesOpen(true)}
              onOpenFilters={openFilters}
            />

            {/* «Новая заявка» и «Экспорт в Excel» — на виду, а не в меню «⋯» (09.12.2026): ими
                пользуются каждый день. В «⋯» остался только выбор площадок для синхронизации. */}
            <div className="ml-auto flex shrink-0 items-center gap-2">
              <Button
                size="sm"
                icon={readOnly ? Lock : FilePlus2}
                aria-label="Новая заявка"
                disabled={readOnly}
                onClick={() => setIsNewRequestOpen(true)}
                title={
                  readOnly
                    ? `Новую заявку заводит тендерный специалист. ${MANAGER_LOCK_HINT}`
                    : "Новая заявка: завести закупку, которую заказчик прислал напрямую, и приложить документы"
                }
              >
                <span className="header-label">Новая заявка</span>
              </Button>
              <Button size="sm" icon={Download} aria-label="Экспорт в Excel" busy={isExporting} onClick={() => void exportXlsx()} title="Экспорт в Excel: все закупки по текущим фильтрам, в порядке списка">
                <span className="header-label">{isExporting ? "Формирую…" : "Экспорт в Excel"}</span>
              </Button>
              {!readOnly && (feed === "standard" || feed === "all") && (
                <RowMenu
                  alwaysVisible
                  label="Ещё действия"
                  items={[{ id: "resources", label: "Площадки для синхронизации", icon: Database, onAction: () => setIsResourcesOpen(true) }]}
                />
              )}
              {!readOnly && (
              <Button
                size="sm"
                variant="primary"
                icon={RefreshCw}
                busy={isSyncing}
                onClick={() =>
                  // Имя внешнего канала — это и ключ его источника.
                  // В «Всех» — выбранные площадки стандартного канала: внешние сервисы
                  // собираются своей кнопкой в своём канале (запросы к их API платные/лимитные).
                  feed !== "standard" && feed !== "all"
                    ? void syncSources([feed])
                    : selectedSourceKeys && void syncSources(selectedSourceKeys)
                }
                disabled={(feed === "standard" || feed === "all") && (!selectedSourceKeys || selectedSourceKeys.length === 0)}
                title={
                  feed !== "standard" && feed !== "all"
                    ? `Собрать новые закупки через API: ${feedLabel}`
                    : !selectedSourceKeys || selectedSourceKeys.length === 0
                      ? "Сначала выберите площадки в меню «⋯»"
                      : "Собрать новые закупки с выбранных площадок"
                }
              >
                {isSyncing ? "Синхронизация…" : "Синхронизировать"}
              </Button>
              )}
            </div>
          </div>
        </PageHeaderPortal>

        {/* Над списком — поиск, сортировка и одна кнопка «Фильтры» (09.12.2026). Ресурсы,
            профили, «Только разобранные» и остальные фильтры — в боковой панели
            (`TenderFiltersDrawer`): четыре кнопки в ряд и раскрывающаяся над списком панель
            отодвигали сам список. Цифра на кнопке — сколько фильтров сужают выдачу: спрятанный
            фильтр иначе становится невидимой причиной пустого списка. */}
        <div className="mb-3 flex shrink-0 items-center gap-2">
          <SearchField
            label="Поиск по закупкам"
            value={filters.search}
            onChange={(search) => updateFilters({ search })}
            placeholder="Название, заказчик, ИНН, номер, организатор, регион, ОКПД2…"
            className="min-w-0 flex-1"
          />
          <SortSelect sort={sort} onChange={changeSort} finished={filters.markedList === "finished"} />
          <button
            type="button"
            onClick={openFilters}
            aria-haspopup="dialog"
            className={`inline-flex h-9 shrink-0 items-center gap-1.5 rounded-[10px] border px-3 text-sm font-medium transition-colors ${
              activeFilterCount > 0
                ? "border-indigo-400/40 bg-indigo-500/10 text-indigo-200 hover:bg-indigo-500/15"
                : "border-white/10 bg-white/[0.04] text-zinc-200 hover:bg-white/[0.08]"
            }`}
          >
            <ListFilter size={16} aria-hidden />
            Фильтры
            {activeFilterCount > 0 && (
              <span className="rounded-md bg-indigo-500/25 px-1.5 text-xs leading-5 tabular-nums text-indigo-100">{activeFilterCount}</span>
            )}
          </button>
        </div>

        {/* Выбранные теги — на виду и снимаются крестиком: иначе их видно только в панели. */}
        {filters.tagIds.length > 0 && (
          <div className="-mt-1 mb-3 flex shrink-0 flex-wrap items-center gap-1.5">
            {filters.tagIds.map((id) => {
              const tag = tags.find((item) => item.id === id);
              if (!tag) return null;
              return (
                <TagChip
                  key={id}
                  tag={tag}
                  onClick={() => updateFilters({ tagIds: filters.tagIds.filter((item) => item !== id) })}
                  title={`${tag.name} — снять фильтр`}
                />
              );
            })}
          </div>
        )}

        {error && (
          <div className="mb-2 flex shrink-0 items-start gap-2 rounded-lg border border-red-500/20 bg-red-500/10 px-3 py-2 text-sm text-red-400">
            <span className="min-w-0 flex-1">{error}</span>
            <button onClick={() => setError(null)} title="Скрыть" className="shrink-0 opacity-70 hover:opacity-100">
              <X size={14} />
            </button>
          </div>
        )}

        <TenderFiltersDrawer
          isOpen={isFiltersOpen}
          onOpenChange={setIsFiltersOpen}
          filters={filters}
          onChange={updateFilters}
          onReset={() => updateFilters({ ...DEFAULT_FILTERS, feed })}
          onFeedChange={changeFeed}
          profiles={relevanceProfiles}
          selectedProfileIds={selectedProfileIds}
          isDefaultProfileSelection={filters.relevanceProfileIds === null}
          onProfilesChange={applyProfileSelection}
          onProfilesReset={() => updateFilters({ relevanceProfileIds: null })}
          onManageProfiles={() => {
            // Окно управления не может стоять поверх панели (react-aria держит в ней фокус).
            setIsFiltersOpen(false);
            setIsProfilesOpen(true);
          }}
          sources={feed === "standard" ? standardSources : feed === "all" ? sources : []}
          sourceNames={Object.fromEntries(sources.map((source) => [source.key, source.name]))}
          regions={regions}
          tags={tags}
          onPickOkpd={() => {
            setIsFiltersOpen(false);
            setIsOkpdOpen(true);
          }}
          analyzedTotal={activeView === "kanban" ? null : analyzedTotal}
          closedHidden={funnel?.closed_hidden ?? null}
          shown={isLoading ? null : shownTotal}
        />

        {/* Ход синхронизации — в центре уведомлений шапки (09.12.2026): полоса над списком
            дублировала его и съедала строку списка; кнопка «Синхронизация…» крутится, список
            перечитывается после каждой порции. */}

        <div className="relative flex min-h-0 flex-1 flex-col">
          <div className="flex min-h-0 flex-1 flex-col">
            {/* Загрузка — заглушками Skeleton BoardUI в форме выбранного вида (10.12.2026): у таблицы
                остаётся шапка, у двух панелей — открытая карточка справа (раньше «Загрузка…» снимало
                всю страницу, и карточка грузилась заново при каждом переходе по страницам). */}
            {isLoading && activeView === "kanban" ? (
              <div aria-busy className="flex min-h-0 flex-1 items-start gap-4 overflow-hidden">
                {COLUMNS.map((column, index) => (
                  <div key={column.stage} className="min-w-[260px] flex-1 basis-0 rounded-2xl border border-white/[0.06] bg-white/[0.02] p-3">
                    <div className="mb-3 flex items-center gap-2 px-1">
                      <span className={`h-3.5 w-1 rounded-full ${column.accent}`} />
                      <h2 className="text-sm font-semibold text-zinc-200">{column.label}</h2>
                      <Skeleton shape="text" className="h-3 w-5" />
                    </div>
                    <div className="flex flex-col gap-3">
                      {Array.from({ length: 3 - (index % 2) }, (_, card) => (
                        <div key={card} aria-hidden className="flex flex-col gap-2.5 rounded-xl border border-white/[0.08] bg-white/[0.04] p-4">
                          <Skeleton shape="text" className="h-4 w-24" />
                          <Skeleton shape="text" className="h-3 w-full" />
                          <Skeleton shape="text" className="h-3 w-3/4" />
                          <Skeleton shape="text" className="mt-1 h-2.5 w-1/2" />
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            ) : isLoading && activeView === "table" ? (
              <div className="min-h-0 flex-1 overflow-auto">
                <TenderTableView
                  tenders={[]}
                  loading
                  onOpen={setOpenTender}
                  sortKey={sort.key}
                  direction={sort.direction}
                  onSortChange={changeSort}
                />
              </div>
            ) : activeView === "kanban" ? (
              // Колонки — строкой с прокруткой вбок (10.12.2026): в сетке на 5 столбцов шесть колонок
              // с min-w 260 px не помещались и наезжали друг на друга, шестая уезжала на вторую строку.
              <div className="flex min-h-0 flex-1 items-start gap-4 overflow-auto pb-1">
                {COLUMNS.map((column) => {
                  const items = boardColumns[column.stage] ?? [];
                  const count = boardCounts[column.stage] ?? 0;
                  return (
                    <div
                      key={column.stage}
                      className="min-w-[260px] flex-1 basis-0 rounded-2xl border border-white/[0.06] bg-white/[0.02] p-3"
                    >
                      <div className="mb-3 flex items-center gap-2 px-1">
                        <span
                          className={`h-3.5 w-1 rounded-full ${column.accent}`}
                        />
                        <h2 className="text-sm font-semibold text-zinc-200">
                          {column.label}
                        </h2>
                        <span className="text-xs text-zinc-600">{count}</span>
                      </div>
                      <div className="flex flex-col gap-3">
                        {items.map((tender) => (
                          <TenderCard
                            key={tender.id}
                            tender={tender}
                            onOpen={setOpenTender}
                          />
                        ))}
                        {items.length === 0 && (
                          <div className="rounded-xl border border-dashed border-white/10 p-4 text-center text-xs text-zinc-600">
                            Нет тендеров
                          </div>
                        )}
                        {/* Колонка показывает начало выборки. Прятать остаток молча нельзя:
                          именно немая обрезка и создавала впечатление пропавших тендеров. */}
                        {count > items.length && (
                          <div className="rounded-xl border border-dashed border-white/10 p-3 text-center text-xs text-zinc-500">
                            Ещё {count - items.length} — сузьте фильтры или
                            откройте вид «Таблица»
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : !isLoading && tenders.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-white/10 p-8 text-center text-sm text-zinc-600">
                Нет тендеров по текущим фильтрам
                {/* Профиль привязан к площадкам не этого канала (созвон 29.10.2026: личный
                    профиль на Тендерплан в «Стандартных ресурсах»). Пустой список без
                    объяснения читается как «фильтр сломан». */}
                {funnel && funnel.profiles.length > 0 && funnel.profiles.every((item) => item.in_scope === 0) && (
                  <div className="mx-auto mt-3 max-w-md text-xs leading-relaxed text-zinc-500">
                    {funnel.profiles.length === 1 ? "Выбранный профиль не действует" : "Выбранные профили не действуют"}{" "}
                    на площадках этого канала:{" "}
                    {funnel.profiles
                      .map((item) => `«${item.name}» — ${item.sources.join(", ") || "все площадки"}`)
                      .join("; ")}
                    . Переключите «Ресурсы» или поменяйте площадки профиля.
                    <div className="mt-2">
                      <button
                        type="button"
                        onClick={() => setIsProfilesOpen(true)}
                        className="rounded-full border border-white/10 px-3 py-1.5 text-xs text-zinc-300 hover:bg-white/5"
                      >
                        Управлять профилями
                      </button>
                    </div>
                  </div>
                )}
                {/* Поиск по заказчику или номеру (замечание 22.10.2026): закупка могла быть
                    скрыта профилями, сроком подачи или моделью — искать по всей базе. */}
                {filters.search.trim() && (
                  <div className="mt-3">
                    <button
                      type="button"
                      onClick={() =>
                        updateFilters({
                          ...DEFAULT_FILTERS,
                          feed,
                          search: filters.search,
                          hideExpired: false,
                          hideAiRejected: false,
                          relevanceProfileIds: [],
                        })
                      }
                      className="rounded-full border border-white/10 px-3 py-1.5 text-xs text-zinc-300 hover:bg-white/5"
                    >
                      Искать «{filters.search.trim()}» во всех закупках
                    </button>
                  </div>
                )}
              </div>
            ) : activeView === "split" ? (
              <TenderSplitView
                loading={isLoading}
                tenders={tenders}
                selected={selectedTender}
                onSelect={setSelectedTender}
                onChanged={replaceTender}
                footer={
                  <div className="shrink-0 px-2">
                    <Pagination
                      page={Math.floor(offset / PAGE_SIZE)}
                      pageSize={PAGE_SIZE}
                      total={total}
                      onPage={(page) => setOffset(page * PAGE_SIZE)}
                    />
                  </div>
                }
              />
            ) : (
              <div className="min-h-0 flex-1 overflow-auto">
                <TenderTableView
                  tenders={tenders}
                  onOpen={setOpenTender}
                  sortKey={sort.key}
                  direction={sort.direction}
                  onSortChange={changeSort}
                />
              </div>
            )}

            {/* У доски нет страниц: каждая колонка приходит своей выборкой. */}
            {/* Пагинация не участвует в растяжении: `shrink-0`, иначе при коротком списке
                она уезжала бы к нижнему краю окна, оторвавшись от содержимого. */}
            {!isLoading && activeView === "table" && total > 0 && (
              <div className="shrink-0 px-2">
                <Pagination
                  page={Math.floor(offset / PAGE_SIZE)}
                  pageSize={PAGE_SIZE}
                  total={total}
                  onPage={(page) => setOffset(page * PAGE_SIZE)}
                />
              </div>
            )}
          </div>
        </div>
      </div>

      {isOkpdOpen && (
        <OkpdPickerModal
          value={filters.okpd2}
          onApply={(codes) => {
            updateFilters({ okpd2: codes });
            setIsOkpdOpen(false);
            setIsFiltersOpen(true);
          }}
          onCancel={() => {
            setIsOkpdOpen(false);
            setIsFiltersOpen(true);
          }}
        />
      )}

      {isNewRequestOpen && (
        <NewRequestModal
          onCancel={() => setIsNewRequestOpen(false)}
          onCreated={handleRequestCreated}
        />
      )}

      {isGuideOpen && (
        <SelectionGuideModal
          funnel={funnel}
          onClose={() => setIsGuideOpen(false)}
          onOpenProfiles={() => setIsProfilesOpen(true)}
          onOpenFilters={() => setIsFiltersOpen(true)}
        />
      )}

      {isProfilesOpen && (
        <RelevanceProfilesModal
          profiles={relevanceProfiles}
          sources={sources}
          activeIds={selectedProfileIds}
          onApply={applyProfileSelection}
          onChanged={() => void reloadRelevanceProfiles()}
          onClose={() => setIsProfilesOpen(false)}
        />
      )}

      {isResourcesOpen && (
        <ResourcesModal
          // Источник ручных заявок — не площадка: синхронизировать по нему нечего, а в
          // фильтре «Площадки» он остаётся, чтобы можно было показать одни заявки.
          sources={standardSources.filter((s) => s.type !== MANUAL_SOURCE_TYPE)}
          initialSelected={new Set(selectedSourceKeys ?? [])}
          onCancel={() => setIsResourcesOpen(false)}
          onSave={handleSaveResources}
        />
      )}

      {openTender && (
        <TenderDetailModal
          tender={openTender}
          onClose={() => setOpenTender(null)}
          onChanged={replaceTender}
        />
      )}
    </AppShell>
  );
}

/** Сортировка списка (с 05.10.2026 — выпадающий выбор вместо двух кнопок): порядок строк, а
 *  не сужение выдачи, поэтому живёт рядом с фильтрами и действует во всех видах. По
 *  умолчанию — по дате размещения, свежие сверху. Сортировка по другим столбцам включается
 *  щелчком по заголовку таблицы и в меню показана как «своя». */
const SORT_OPTIONS: { key: SortKey; direction: SortDirection; label: string; short: string }[] = [
  { key: "publish_date", direction: "desc", label: "По дате размещения — сначала новые", short: "Сначала новые" },
  { key: "publish_date", direction: "asc", label: "По дате размещения — сначала старые", short: "Сначала старые" },
  { key: "application_end", direction: "asc", label: "По окончанию подачи — сначала ближайшие", short: "Срок подачи — ближайшие" },
  { key: "application_end", direction: "desc", label: "По окончанию подачи — сначала дальние", short: "Срок подачи — дальние" },
];
/** «Завершённые» (01.12.2026): по дате итога — договора, итогового протокола или окончания
 *  подачи; закупки с известным победителем — первыми. Раздел включает эту сортировку сам. */
const RESULT_SORT_OPTIONS: { key: SortKey; direction: SortDirection; label: string; short: string }[] = [
  { key: "result_date", direction: "desc", label: "По дате итогов — сначала свежие", short: "Итоги — свежие" },
  { key: "result_date", direction: "asc", label: "По дате итогов — сначала давние", short: "Итоги — давние" },
];

function SortSelect({
  sort,
  onChange,
  finished = false,
}: {
  sort: { key: SortKey; direction: SortDirection };
  onChange: (key: SortKey, direction: SortDirection) => void;
  /** Раздел «Завершённые» — в списке добавляется сортировка по дате итогов. */
  finished?: boolean;
}) {
  const options = finished ? [...RESULT_SORT_OPTIONS, ...SORT_OPTIONS] : SORT_OPTIONS;
  const current = options.find((option) => option.key === sort.key && option.direction === sort.direction);
  // Select BoardUI строчного вида (10.12.2026): «Сортировка Сначала новые ⌄» — в строке суть, полные
  // формулировки — в списке. Сортировка щелчком по заголовку таблицы в списке не значится — тогда «своя».
  return (
    <Select
      ariaLabel="Порядок закупок в списке"
      inlineLabel="Сортировка"
      className="shrink-0"
      placeholder="своя"
      value={current ? `${current.key}:${current.direction}` : null}
      onChange={(id) => {
        const [key, direction] = id.split(":") as [SortKey, SortDirection];
        onChange(key, direction);
      }}
      options={options.map((option) => ({ id: `${option.key}:${option.direction}`, label: option.label, short: option.short }))}
    />
  );
}
