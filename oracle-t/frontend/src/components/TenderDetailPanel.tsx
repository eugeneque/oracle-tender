import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Ban,
  BadgeCheck,
  ChevronDown,
  Copy,
  Download,
  FileText,
  History,
  Loader2,
  Lock,
  Maximize2,
  MessageSquare,
  MoreHorizontal,
  Sparkles,
  Star,
  Tag as TagIcon,
  Trophy,
  Upload,
  X,
} from "lucide-react";
import type { ComponentProps } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Counter } from "@/components/base/badges/counter";
import { Button, ButtonLink, buttonStyles } from "@/components/base/buttons/button";
import { cx } from "@/utils/cx";
import {
  Dropdown,
  DropdownDivider,
  DropdownItem,
  DropdownPopover,
  DropdownTrigger,
} from "@/components/base/dropdown/dropdown";
import { Tab, TabList, Tabs } from "@/components/base/tabs/tabs";

import { ApiError, api, downloadFile, postForm } from "../api/client";
import type {
  AiFeedback,
  AiFeedbackCreated,
  AiProfileScore,
  BackgroundJob,
  CompanyProfile,
  ComplianceMatrix,
  NicheStatistics,
  Requirement,
  TenderPosition,
  TenderCard,
  TenderExtraSections,
  Tender,
  TenderDocument,
  TenderHistoryEntry,
  TenderInfo,
  TenderMonitoringState,
  TenderStage,
  TenderUpdate,
} from "../api/types";
import { STAGE_LABELS, STAGE_ORDER } from "../api/types";
import { foundInLabel } from "./FoundInSources";
import { DecisionMark } from "./DecisionMark";
import { BusyIcon } from "./board/BusyIcon";
import { Select } from "./board/Field";
import { Tip } from "./board/Tip";
import { TenderAiScorePanel } from "./tender-detail/TenderAiScorePanel";
import { TenderApplicationTab } from "./tender-detail/TenderApplicationTab";
import { TenderCalculationTab } from "./tender-detail/TenderCalculationTab";
import { TenderCardTab } from "./tender-detail/TenderCardTab";
import { TenderCommentsDrawer } from "./tender-detail/TenderCommentsDrawer";
import { TenderComplianceTab } from "./tender-detail/TenderComplianceTab";
import { TenderUpperSoftwareBlock } from "./tender-detail/TenderUpperSoftwareBlock";
import { TenderRegistryBlock } from "./tender-detail/TenderRegistryBlock";
import { TenderExtraTab } from "./tender-detail/TenderExtraTab";
import { TenderHistoryTab } from "./tender-detail/TenderHistoryTab";
import { TenderInfoTab } from "./tender-detail/TenderInfoTab";
import { useAuth } from "../context/useAuth";
import { ANSWERS_CHANGED } from "../hooks/useAwaitingAnswers";
import { MANAGER_LOCK_HINT, isManager, isTenderAdmin } from "../utils/access";
import { TenderEventsJournal, newEventsDot } from "./tender-detail/TenderEventsJournal";
import { TenderGuaranteesRegistry } from "./tender-detail/TenderGuaranteesRegistry";
import { TenderOverviewTab, WinnerBlock } from "./tender-detail/TenderOverviewTab";
import { PositionsSummary, TenderRequirementsTab } from "./tender-detail/TenderRequirementsTab";
import { TenderUnresolvedTab } from "./tender-detail/TenderUnresolvedTab";
import { unresolvedRequirements } from "./tender-detail/unresolved";
import { TagChip } from "./tags/TagChip";
import { BitrixUploadButton } from "./tender-detail/BitrixUploadButton";
import { ShareTenderButton } from "./tender-detail/ShareTenderButton";
import { shareTender } from "../utils/share";
import { TagPicker } from "./tags/TagPicker";
import { Mira, moodFromProgress } from "./mira/Mira";
import { StepProgress, parseStep } from "./ui/StepProgress";
import { queueText } from "../utils/jobQueue";
import {
  formatPrice,
  percentValue,
  stageHint,
} from "../utils/format";
import { SkeletonBlocks, SkeletonList } from "./board/Skeleton";

/** Закупка закончилась (раздел «Завершённые», 01.12.2026): площадка пишет «Завершено» или
 * победитель уже известен. Такая карточка открывается журналом событий, а разбор в ней только
 * для чтения — сервер повторный разбор тоже не примет (409). */
function isFinishedTender(tender: Tender): boolean {
  return tender.status === "completed" || !!tender.winner?.name || !!tender.winner?.contract_number;
}

const FINISHED_LOCK = "Закупка завершена — повторный разбор недоступен, прошлый показан для справки.";

type TabKey =
  | "overview"
  | "extra"
  | "documents"
  | "calculation"
  | "compliance"
  | "application"
  | "card"
  | "requirements"
  | "unresolved"
  | "lots"
  | "changes"
  | "protocols"
  | "contracts"
  | "events"
  | "history"
  | "info";

// Как часто перечитывать документы, пока часть файлов ещё скачивается (раздел 198).
const DOCS_POLL_MS = 4000;
// Просмотр засчитывается, когда карточка открыта 20 секунд (раздел 197): пролистывание списка
// стрелками открывает карточки на мгновение, и такой счётчик ничего бы не значил.
const VIEW_AFTER_MS = 20_000;

// Как часто карточка спрашивает сервер о состоянии запущенной фоновой задачи.
const JOB_POLL_MS = 2_000;

// «review» — полный разбор одной задачей: анализ документов → матрица соответствия →
// AI-оценка (18.09.2026). Отдельные «analyze»/«evaluate» с кнопок сняты: второй зависел от
// первого, а третий без первого считал вслепую, и человек должен был знать порядок.
// «ai-feedback» — пересмотр заключения по замечанию специалиста (28.09.2026): запускается не
// кнопкой-эндпоинтом, а ответом «Не согласен», но опрашивается так же.
type JobKindKey = "review" | "analyze" | "evaluate" | "ai-score" | "ai-feedback";

/** Вид фоновой задачи → кнопка карточки, которая её запускает. */
const JOB_KIND_KEYS: Partial<Record<BackgroundJob["kind"], JobKindKey>> = {
  tender_full_review: "review",
  tender_analysis: "analyze",
  tender_evaluation: "evaluate",
  ai_profile_score: "ai-score",
  ai_feedback: "ai-feedback",
};

/** Задачи, ход которых показывает блок Миры на «Основном» (там же кнопка «Отменить»). */
const MIRA_ACTIONS = new Set<JobKindKey>(["review", "ai-score", "ai-feedback"]);

/** Ход задачи для строки в карточке. Ожидающая задача хода не пишет — вместо безымянного
 *  «модель разбирает закупку» полчаса (29.09.2026) говорим, сколько задач перед ней. */
function jobProgressText(job: BackgroundJob): string | null {
  if (job.status === "queued") return queueText(job.queue_reason, job.queue_ahead) ?? job.message;
  return job.message;
}

/** Начало сообщения задачи, отменённой пользователем (`jobs.CANCELLED_BY_USER`). */
const CANCELLED_BY_USER = "Разбор отменён пользователем";

/** Что делает «Разобрать закупку» — подсказка на кнопке и в пустых состояниях вкладок. */
const REVIEW_HINT =
  "Анализ документов, матрица соответствия и AI-оценка по профилю одной задачей";

/** Закрашенная звёздочка для `leadingIcon` кнопки BoardUI: та принимает компонент, а не элемент. */
function StarFilled(props: ComponentProps<typeof Star>) {
  return <Star {...props} fill="currentColor" />;
}

/**
 * Действие шапки карточки — квадратная кнопка BoardUI (ghost, 32 px) с подсказкой их `Tooltip` вместо
 * `title` (16.12.2026, раздел 207). Подпись подсказки — она же имя кнопки для чтения с экрана.
 */
function HeaderAction({
  label,
  icon,
  onClick,
  pressed,
  className,
}: {
  label: string;
  icon: ComponentProps<typeof Button>["leadingIcon"];
  onClick?: () => void;
  pressed?: boolean;
  className?: string;
}) {
  return (
    <Tip label={label}>
      <Button
        variant="secondary"
        size="small"
        iconOnly
        leadingIcon={icon}
        aria-label={label}
        aria-pressed={pressed}
        onClick={onClick}
        className={className}
      />
    </Tip>
  );
}

function DocumentRow({
  document,
  onDownload,
  isDownloading,
  onTogglePriority,
}: {
  document: TenderDocument;
  onDownload: () => void;
  isDownloading: boolean;
  /** Нет — только просмотр (менеджер, раздел 197). */
  onTogglePriority?: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-3 rounded-lg border border-white/[0.08] bg-white/[0.02] px-3 py-2">
      <div className="flex min-w-0 items-center gap-2">
        {/* Звёздочка — не украшение: помеченный файл уходит в разбор первым и не попадает
            под обрезку по длине контекста (раздел 5.6 ТЗ). */}
        <Tip
          label={
            !onTogglePriority
              ? `${document.is_priority_source ? "Приоритетный источник разбора" : "Обычный источник"}. ${MANAGER_LOCK_HINT}`
              : document.is_priority_source
                ? "Снять отметку приоритетного источника"
                : "Считать в первую очередь по этому файлу"
          }
        >
          {/* Менеджеру — та же звёздочка без действия (aria-disabled, не disabled: подсказка с причиной видна). */}
          <Button
            variant="secondary"
            size="xs"
            iconOnly
            leadingIcon={document.is_priority_source ? StarFilled : Star}
            aria-label="Приоритетный источник разбора"
            aria-pressed={document.is_priority_source}
            aria-disabled={!onTogglePriority}
            onClick={onTogglePriority}
            className={document.is_priority_source ? "text-amber-400" : "text-zinc-500"}
          />
        </Tip>
        <FileText size={15} className="shrink-0 text-zinc-500" />
        <span className="truncate text-sm text-zinc-200" title={document.file_name}>
          {document.file_name}
        </span>
        {document.document_class_label && (
          <Chip variant="caption" color="neutral" className="shrink-0">
            {document.document_class_label}
          </Chip>
        )}
        {document.parse_status === "error" && (
          <span title={document.parse_error ?? "Не удалось разобрать документ"}>
            <AlertTriangle size={13} className="shrink-0 text-amber-400" />
          </span>
        )}
        {/* Файл качает другой запрос (вторая вкладка, коллега, разбор) — раздел 198: карточка
            не ждёт его, а показывает и перечитывает список, пока файл не готов. */}
        {document.parse_status === "pending" && !document.has_text && (
          <span className="flex shrink-0 items-center gap-1 text-[11px] text-zinc-500">
            <Loader2 size={12} className="animate-spin" />
            Скачивается…
          </span>
        )}
      </div>
      <Button
        variant="secondary"
        size="small"
        leadingIcon={isDownloading ? BusyIcon : Download}
        disabled={isDownloading || document.parse_status === "pending"}
        onClick={onDownload}
      >
        {isDownloading ? "Скачивание…" : "Скачать"}
      </Button>
    </div>
  );
}

/**
 * Карточка тендера (раздел 5.6 ТЗ) — содержимое без обёртки.
 *
 * Отдельно от модального окна, потому что с 03.09.2026 та же карточка показывается в двух
 * местах: в модалке (из Kanban/таблицы/таймплана) и в правой панели двухпанельного режима.
 * Дублировать её логику в двух компонентах значило бы получить две расходящиеся карточки —
 * с разным набором вкладок и разным поведением кнопок.
 *
 * Данные вкладок грузятся лениво, по первому открытию: матрица на полсотни требований ×
 * тринадцать производителей — сотни строк, тянуть их ради взгляда на сроки незачем.
 */
export function TenderDetailPanel({
  tender: initialTender,
  onClose,
  onChanged,
  expandable = true,
}: {
  tender: Tender;
  onClose?: () => void;
  onChanged?: (tender: Tender) => void;
  /** Кнопка «Развернуть» — переход на отдельную страницу закупки (`/tenders/:id`,
   * замечание 17.09.2026). На самой этой странице кнопка не нужна. */
  expandable?: boolean;
}) {
  const [tender, setTender] = useState<Tender>(initialTender);
  const { user } = useAuth();
  // Менеджер (раздел 197): этапы, отметки «Релевантна/Неактуальна», правка закупки, файлы,
  // наблюдение и матрица — только просмотр; разбор ИИ, ответ (на проверку), теги и Bitrix24 — можно.
  const readOnly = isManager(user);
  const [info, setInfo] = useState<TenderInfo | null>(null);
  // Кто запустил идущий разбор, если не я: «Разбирает {имя}».
  const [jobOwner, setJobOwner] = useState<string | null>(null);
  // Завершённая закупка открывается журналом событий: что с ней происходило — главное, когда
  // решать уже нечего (01.12.2026).
  const [activeTab, setActiveTab] = useState<TabKey>(
    isFinishedTender(initialTender) ? "events" : "overview",
  );
  const [isTagPickerOpen, setIsTagPickerOpen] = useState(false);
  // Меню BoardUI (Dropdown) открыто снаружи: строка меню сама его не закрывает (раздел 207).
  const [isActionsOpen, setIsActionsOpen] = useState(false);
  const [isMoreOpen, setIsMoreOpen] = useState(false);
  // Изменения закупки под наблюдением (12.11.2026, раздел 100 ARCHITECTURE.md): журнал и
  // зелёная точка у вкладки «Журнал событий», пока пользователь его не открыл.
  const [monitoring, setMonitoring] = useState<TenderMonitoringState | null>(null);
  const [eventsSeen, setEventsSeen] = useState(false);

  const [documents, setDocuments] = useState<TenderDocument[] | null>(null);
  const [docsError, setDocsError] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const uploadInputRef = useRef<HTMLInputElement>(null);

  const [requirements, setRequirements] = useState<Requirement[] | null>(null);
  // `null` — ещё не загружены. Грузятся при открытии закупки, а не только с вкладкой
  // «Требования»: количество приборов показывается и на «Основном» (24.10.2026).
  const [positions, setPositions] = useState<TenderPosition[] | null>(null);
  // Последний запуск анализа документов. Нужен пустой вкладке «Требования»: без него она
  // советует нажать «Анализ документов» и тогда, когда он только что отработал и честно не
  // нашёл ни одного требования. `undefined` — ещё не спрашивали, `null` — не запускался.
  const [analysisJob, setAnalysisJob] = useState<BackgroundJob | null | undefined>(undefined);
  const [matrix, setMatrix] = useState<ComplianceMatrix | null>(null);
  // Счётчик вкладки «Требования» до загрузки матрицы (раздел 228); с матрицей — по ней.
  const [unresolvedCount, setUnresolvedCount] = useState<number | null>(null);
  const [history, setHistory] = useState<TenderHistoryEntry[] | null>(null);

  const [runningAction, setRunningAction] = useState<JobKindKey | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  // Ход полного разбора («Шаг 2 из 3: расчёт соответствия…») — сервер пишет его в
  // `message` идущей задачи, карточка показывает вместо безымянного индикатора.
  const [jobProgress, setJobProgress] = useState<string | null>(null);
  const [isCancellingJob, setIsCancellingJob] = useState(false);

  // Отмена разбора из карточки (29.09.2026): ожидающий не начнётся, идущий остановится на
  // ближайшем запросе к модели. Итог подхватит обычный опрос задачи — как у любой другой.
  const cancelRunningJob = async () => {
    if (!jobId) return;
    setIsCancellingJob(true);
    try {
      await api.post(`/jobs/${jobId}/cancel`);
    } catch (err) {
      // 409 — задача успела закончиться сама; опрос покажет её итог.
      if (!(err instanceof ApiError && err.status === 409)) {
        setError(err instanceof ApiError ? err.message : "Не удалось отменить разбор");
      }
    } finally {
      setIsCancellingJob(false);
    }
  };

  const [card, setCard] = useState<TenderCard | null>(null);
  const [isCardLoading, setIsCardLoading] = useState(true);
  const [isCardRefreshing, setIsCardRefreshing] = useState(false);

  // AI-оценка по профилю (раздел 5.5.1 ТЗ) — грузится сразу вместе с карточкой: это шапка,
  // а не вкладка, и человек смотрит на неё первым делом. Расчёт — только по кнопке
  // (решение 30.09.2026): автозапуск при открытии, введённый 17.09, тратил модель на каждую
  // просмотренную закупку. Открытие карточки лишь подтягивает с площадки документы и
  // карточку закупки — без обращений к ИИ.
  const [score, setScore] = useState<AiProfileScore | null>(null);
  const [scoreError, setScoreError] = useState<string | null>(null);

  // Ответы специалистов на заключение ИИ (28.09.2026): нужны и самому заключению (кто уже
  // согласился, не упал ли пересмотр), и блоку «Комментарии» за иконкой в шапке.
  const [feedback, setFeedback] = useState<AiFeedback[] | null>(null);
  const [isCommentsOpen, setIsCommentsOpen] = useState(false);

  const [extra, setExtra] = useState<TenderExtraSections | null>(null);
  const [isExtraLoading, setIsExtraLoading] = useState(false);
  const [isExtraRunning, setIsExtraRunning] = useState(false);
  const [extraError, setExtraError] = useState<string | null>(null);

  const [niche, setNiche] = useState<NicheStatistics | null>(null);
  const [isNicheLoading, setIsNicheLoading] = useState(false);
  const [profile, setProfile] = useState<CompanyProfile | null>(null);

  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const applyTender = useCallback(
    (updated: Tender) => {
      // Ответы действий карточки не знают канала, и `found_in` в них пуст — метку ресурсов
      // канала «Все» сохраняем от выдачи, иначе после «Релевантна» она пропадала бы.
      const merged = updated.found_in?.length ? updated : { ...updated, found_in: initialTender.found_in };
      setTender(merged);
      onChanged?.(merged);
    },
    [onChanged, initialTender.found_in],
  );

  // Свежая версия той же закупки (родитель перечитал её после правки или разбора) — только
  // подменяет шапку. Сбрасывать ради неё документы и оценку нельзя: см. эффект ниже.
  useEffect(() => {
    setTender(initialTender);
  }, [initialTender]);

  // Смена тендера в двухпанельном режиме — это тот же компонент с другими данными:
  // без сброса состояния правая панель показывала бы документы и оценку предыдущей закупки.
  // Сброс — по смене id, а не объекта (баг 13.10.2026: «после обновления страницы слетают
  // документы и разбор ИИ»). `loadCard` перечитывает закупку и через `onChanged` отдаёт её
  // списку, список возвращает сюда новый объект с тем же id — и прежний эффект обнулял
  // документы, оценку и карточку, а их загрузчики, завязанные на `tender.id`, повторно не
  // срабатывали. При F5 карточка из базы приходит быстро и стирала уже загруженное.
  // Вкладка, с которой открывается закупка, — через ref: эффект сброса завязан только на id.
  const openingTab = useRef<TabKey>("overview");
  openingTab.current = isFinishedTender(initialTender) ? "events" : "overview";
  useEffect(() => {
    setActiveTab(openingTab.current);
    setDocuments(null);
    setRequirements(null);
    setAnalysisJob(undefined);
    setMatrix(null);
    setHistory(null);
    setInfo(null);
    setJobOwner(null);
    setCard(null);
    setScore(null);
    setFeedback(null);
    setIsCommentsOpen(false);
    setExtra(null);
    setNiche(null);
    setError(null);
    setActionMessage(null);
    setMonitoring(null);
    setEventsSeen(false);
  }, [initialTender.id]);

  useEffect(() => {
    let cancelled = false;
    api
      .get<TenderMonitoringState>(`/tenders/${initialTender.id}/monitoring`)
      .then((state) => {
        if (!cancelled) setMonitoring(state);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [initialTender.id]);

  const hasNewEvents = !eventsSeen && (monitoring?.events.some((event) => event.is_new) ?? false);

  // Открыл журнал — события просмотрены. Точки в самом журнале остаются до следующего захода:
  // иначе не понять, что именно было новым. Список тендеров гасит точку по событию окна.
  useEffect(() => {
    if (activeTab !== "events" || !hasNewEvents) return;
    setEventsSeen(true);
    api
      .post(`/tenders/${initialTender.id}/monitoring/seen`, {})
      .then(() =>
        window.dispatchEvent(new CustomEvent("tender-events-seen", { detail: initialTender.id })),
      )
      .catch(() => undefined);
  }, [activeTab, hasNewEvents, initialTender.id]);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setDocsError(null);
    const load = () =>
      api
        .get<TenderDocument[]>(`/tenders/${tender.id}/documents`)
        .then((docs) => {
          if (cancelled) return;
          setDocsError(null);
          setDocuments(docs);
          // Файлы ещё скачиваются (раздел 198) — перечитать, пока не будут готовы.
          if (docs.some((doc) => doc.parse_status === "pending")) timer = setTimeout(load, DOCS_POLL_MS);
        })
        .catch((err) => {
          if (cancelled) return;
          setDocsError(err instanceof ApiError ? err.message : "Не удалось загрузить документы");
          // 503 — перечень файлов сейчас запрашивает другой запрос: спросить ещё раз самим.
          if (err instanceof ApiError && err.status === 503) timer = setTimeout(load, DOCS_POLL_MS);
        });
    void load();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [tender.id]);

  const loadCard = useCallback(
    async (refresh = false) => {
      if (refresh) setIsCardRefreshing(true);
      else setIsCardLoading(true);
      try {
        const data = await api.get<TenderCard>(
          `/tenders/${tender.id}/card${refresh ? "?refresh=true" : ""}`,
        );
        setCard(data);
        if (refresh || data.sections.length > 0) {
          const updated = await api.get<Tender>(`/tenders/${tender.id}`);
          applyTender(updated);
        }
      } catch {
        setCard(null);
      } finally {
        setIsCardLoading(false);
        setIsCardRefreshing(false);
      }
    },
    [tender.id, applyTender],
  );

  useEffect(() => {
    void loadCard();
  }, [loadCard]);

  useEffect(() => {
    setPositions(null);
    let cancelled = false;
    api
      .get<TenderPosition[]>(`/tenders/${tender.id}/positions`)
      .catch(() => [] as TenderPosition[])
      .then((loaded) => {
        if (!cancelled) setPositions(loaded);
      });
    return () => {
      cancelled = true;
    };
  }, [tender.id]);

  const loadRequirements = useCallback(async () => {
    // Позиции закупки извлекаются тем же анализом — грузятся вместе с требованиями; без них
    // вкладка просто не покажет таблицу позиций.
    const [loaded, loadedPositions] = await Promise.all([
      api.get<Requirement[]>(`/tenders/${tender.id}/requirements`),
      api.get<TenderPosition[]>(`/tenders/${tender.id}/positions`).catch(() => [] as TenderPosition[]),
    ]);
    setRequirements(loaded);
    setPositions(loadedPositions);
  }, [tender.id]);

  const loadAnalysisJob = useCallback(async () => {
    // Анализ выполняется и отдельной задачей, и первым шагом полного разбора — нужен
    // последний из них, каким бы он ни был.
    const jobs = await api.get<BackgroundJob[]>(
      `/jobs?tender_id=${tender.id}&kind=tender_analysis,tender_full_review&limit=1`,
    );
    setAnalysisJob(jobs[0] ?? null);
  }, [tender.id]);

  const loadFeedback = useCallback(async () => {
    try {
      setFeedback(await api.get<AiFeedback[]>(`/tenders/${tender.id}/ai-score/feedback`));
    } catch {
      setFeedback([]);
    }
  }, [tender.id]);

  useEffect(() => {
    void loadFeedback();
  }, [loadFeedback]);

  const loadMatrix = useCallback(async () => {
    setMatrix(await api.get<ComplianceMatrix>(`/tenders/${tender.id}/compliance`));
  }, [tender.id]);

  const loadUnresolvedCount = useCallback(async () => {
    try {
      const { count } = await api.get<{ count: number }>(`/tenders/${tender.id}/requirements/unresolved-count`);
      setUnresolvedCount(count);
    } catch {
      setUnresolvedCount(null);
    }
  }, [tender.id]);

  useEffect(() => {
    void loadUnresolvedCount();
  }, [loadUnresolvedCount]);

  const loadHistory = useCallback(async () => {
    setHistory(await api.get<TenderHistoryEntry[]>(`/tenders/${tender.id}/history`));
  }, [tender.id]);

  const loadInfo = useCallback(async () => {
    try {
      setInfo(await api.get<TenderInfo>(`/tenders/${tender.id}/info`));
    } catch {
      setInfo({ views: { count: 0, viewers: [] }, participants: [], analyses: [], bitrix: [], events: [] });
    }
  }, [tender.id]);

  // Просмотр — после 20 секунд в открытой карточке (раздел 197). Смена закупки или закрытие
  // раньше — не просмотр. Открытая «Информация» получает свежий счётчик.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void api
        .post<{ count: number; counted: boolean }>(`/tenders/${tender.id}/views`)
        .then((result) => {
          if (result.counted) setInfo((current) => (current ? null : current));
        })
        .catch(() => undefined);
    }, VIEW_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, [tender.id]);

  const loadExtra = useCallback(async () => {
    setIsExtraLoading(true);
    try {
      setExtra(await api.get<TenderExtraSections>(`/tenders/${tender.id}/extra-sections`));
    } finally {
      setIsExtraLoading(false);
    }
  }, [tender.id]);

  const loadNiche = useCallback(async () => {
    setIsNicheLoading(true);
    try {
      setNiche(await api.get<NicheStatistics | null>(`/tenders/${tender.id}/niche-statistics`));
    } finally {
      setIsNicheLoading(false);
    }
  }, [tender.id]);

  useEffect(() => {
    if (activeTab === "requirements" && requirements === null) void loadRequirements();
    if (activeTab === "requirements" && analysisJob === undefined) void loadAnalysisJob();
    if ((activeTab === "compliance" || activeTab === "unresolved") && matrix === null) void loadMatrix();
    // Требования нужны и на вкладке «Конкуренция»: по их количеству она объясняет, почему
    // матрица пуста — «нечего сопоставлять» или «расчёт ещё не запускали».
    if (activeTab === "compliance" && requirements === null) void loadRequirements();
    if (activeTab === "history" && history === null) void loadHistory();
    if (activeTab === "info" && info === null) void loadInfo();
    if (activeTab === "extra" && extra === null) void loadExtra();
    if (activeTab === "calculation" && niche === null) void loadNiche();
  }, [
    activeTab,
    requirements,
    analysisJob,
    loadAnalysisJob,
    matrix,
    history,
    info,
    extra,
    niche,
    loadRequirements,
    loadMatrix,
    loadHistory,
    loadInfo,
    loadExtra,
    loadNiche,
  ]);

  const runExtraSections = async () => {
    setIsExtraRunning(true);
    setExtraError(null);
    try {
      setExtra(await api.post<TenderExtraSections>(`/tenders/${tender.id}/extra-sections`));
    } catch (err) {
      setExtraError(
        err instanceof ApiError ? err.message : "Не удалось извлечь условия закупки",
      );
    } finally {
      setIsExtraRunning(false);
    }
  };

  const handleDownload = async (document: TenderDocument) => {
    setDownloadingId(document.id);
    setError(null);
    try {
      await downloadFile(
        `/tenders/${tender.id}/documents/${document.id}/download`,
        document.file_name,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось скачать файл");
    } finally {
      setDownloadingId(null);
    }
  };

  /** Файл, присланный заказчиком письмом, — к любой закупке, не только к заявке: уточнённое
   * ТЗ по собранному тендеру тоже должно попасть в анализ. */
  const uploadDocuments = async (files: FileList) => {
    if (files.length === 0) return;
    setIsUploading(true);
    setError(null);
    try {
      const form = new FormData();
      for (const file of Array.from(files)) form.append("files", file, file.name);
      const added = await postForm<TenderDocument[]>(
        `/tenders/${tender.id}/documents/upload`,
        form,
      );
      setDocuments((prev) => [...(prev ?? []), ...added]);
      setActionMessage(
        `Добавлено файлов: ${added.length} — запустите «Разобрать закупку», чтобы учесть их`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось загрузить файлы");
    } finally {
      setIsUploading(false);
    }
  };

  const togglePriority = async (document: TenderDocument) => {
    setError(null);
    try {
      const updated = await api.patch<TenderDocument>(
        `/tenders/${tender.id}/documents/${document.id}`,
        { is_priority_source: !document.is_priority_source },
      );
      setDocuments((prev) =>
        prev ? prev.map((item) => (item.id === updated.id ? updated : item)) : prev,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось изменить отметку документа");
    }
  };

  /**
   * Запуск фоновой операции. Ответ приходит сразу, а карточка опрашивает состояние задачи:
   * синхронно эти операции держали бы HTTP-запрос открытым десятки секунд, и закрытая
   * вкладка выглядела бы как «ничего не произошло».
   */
  const finished = isFinishedTender(tender);
  const startJob = useCallback(
    async (kind: JobKindKey) => {
      if (finished) {
        setError(FINISHED_LOCK);
        return;
      }
      setRunningAction(kind);
      setError(null);
      setScoreError(null);
      setActionMessage(null);
      try {
        const job = await api.post<BackgroundJob>(`/tenders/${tender.id}/${kind}`);
        // По закупке уже идёт разбор другого вида (оценка входит в полный разбор) — сервер
        // вернул его, и индикатор должен говорить о нём, а не о нажатой кнопке.
        setRunningAction(JOB_KIND_KEYS[job.kind] ?? kind);
        setJobProgress(jobProgressText(job));
        setJobId(job.id);
        // Разбор уже шёл по чужому запуску — сервер вернул ту же задачу (раздел 197).
        setJobOwner(job.created_by_id && job.created_by_id !== user?.id ? (job.created_by_name ?? "коллега") : null);
      } catch (err) {
        const message = err instanceof ApiError ? err.message : "Не удалось запустить операцию";
        // Незаполненный профиль компании — причина отказа именно расчёта оценки, и текст
        // должен стоять рядом с ней, а не в общей строке ошибок карточки.
        if (kind === "ai-score") setScoreError(message);
        else setError(message);
        setRunningAction(null);
      }
    },
    [tender.id, finished, user?.id],
  );

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      let data: AiProfileScore | null;
      let active: BackgroundJob[];
      try {
        [data, active] = await Promise.all([
          api.get<AiProfileScore | null>(`/tenders/${tender.id}/ai-score`),
          api.get<BackgroundJob[]>(`/jobs?tender_id=${tender.id}&active_only=true&limit=1`),
        ]);
      } catch {
        // Отсутствие оценки — обычное состояние; ошибку показываем только при расчёте.
        return;
      }
      if (cancelled) return;
      setScore(data);

      // Разбор идёт минуту-две, и за это время человек успевает переключиться на другую
      // закупку: карточка пересоздаётся, опрос задачи умирает вместе с прежней (жалоба
      // 25.09.2026 — оценка 63% есть, а в шапке «не считалась» и в списке нет галочки).
      // Вернувшись, продолжаем следить за той же задачей, а не запускаем вторую.
      const running = active[0];
      const runningKind = running ? JOB_KIND_KEYS[running.kind] : undefined;
      if (running && runningKind) {
        setRunningAction(runningKind);
        setJobId(running.id);
        setJobProgress(jobProgressText(running));
        setJobOwner(
          running.created_by_id && running.created_by_id !== user?.id ? (running.created_by_name ?? "коллега") : null,
        );
        return;
      }

      // Оценки нет — ждём кнопки «Разобрать закупку» (см. комментарий к `score`).
      if (data === null) return;

      // Тендер пришёл из списка, загруженного до конца разбора: шапка и знак решения
      // отстали бы от панели оценки. Перечитываем — и список получит свежую строку.
      if (
        percentValue(tender.ai_score) !== percentValue(data.overall_score) ||
        tender.ai_decision !== data.decision
      ) {
        const updated = await api.get<Tender>(`/tenders/${tender.id}`);
        if (!cancelled) applyTender(updated);
      }
    })();
    void api
      .get<CompanyProfile | null>("/company-profile")
      .then((data) => {
        if (!cancelled) setProfile(data);
      })
      .catch(() => setProfile(null));
    return () => {
      cancelled = true;
    };
    // ai_score и ai_decision намеренно не в зависимостях: они меняются после разбора, а
    // сверять шапку нужно один раз — при открытии.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tender.id]);

  useEffect(() => {
    if (!jobId || runningAction === null) return;
    let cancelled = false;

    const finish = async (job: BackgroundJob) => {
      setRunningAction(null);
      setJobId(null);
      setJobProgress(null);
      setJobOwner(null);
      setInfo(null); // новая версия разбора — во вкладке «Информация»
      if (job.status === "cancelled" && job.message?.startsWith(CANCELLED_BY_USER)) {
        // Отменил сам пользователь (здесь или в «Моих разборах») — это не ошибка.
        setActionMessage(job.message);
        return;
      }
      if (job.status === "error" || job.status === "cancelled") {
        // Сбой расчёта оценки показывается в её блоке, рядом с кнопкой, которой его
        // запустили, а не в общей строке ошибок карточки над вкладками.
        if (job.kind === "ai_profile_score" || job.kind === "ai_feedback") {
          setScoreError(job.message ?? "Расчёт не удался");
          if (job.kind === "ai_feedback") await loadFeedback();
        } else setError(job.message ?? "Операция завершилась ошибкой");
        return;
      }
      // Отчёт задачи («требований сохранено: 84; повторов убрано: 40; … validation error …») — служебный: в карточке
      // его не показываем (замечание 16.12.2026, раздел 208). Итог виден сам — оценка, требования, матрица; отчёт —
      // в «Логировании» и «Моих разборах».
      applyTender(await api.get<Tender>(`/tenders/${tender.id}`));
      if (job.kind === "tender_full_review" || job.kind === "tender_analysis") {
        // Анализ сам скачивает документацию с площадки — без перечитывания вкладка
        // «Документы» до перезагрузки страницы показывала бы «Документов нет».
        setDocuments(await api.get<TenderDocument[]>(`/tenders/${tender.id}/documents`));
      }
      if (job.kind === "tender_full_review") {
        // Обновляется всё, что разбор мог изменить; вкладка не переключается — итог
        // (оценка и знак решения) виден на «Основном», где человек и находится.
        setAnalysisJob(job);
        setRequirements(null);
        setMatrix(null);
        setScore(await api.get<AiProfileScore | null>(`/tenders/${tender.id}/ai-score`));
        await loadExtra();
        if (activeTab === "requirements" || activeTab === "compliance") await loadRequirements();
        if (activeTab === "compliance" || activeTab === "unresolved") await loadMatrix();
        void loadUnresolvedCount();
      } else if (job.kind === "tender_analysis") {
        // Анализ сразу достраивает матрицу — прежняя в памяти карточки устарела.
        setMatrix(null);
        await loadRequirements();
        setAnalysisJob(job);
        setActiveTab("compliance");
      } else if (job.kind === "tender_evaluation") {
        await loadMatrix();
        void loadUnresolvedCount();
        setActiveTab("compliance");
      } else if (job.kind === "ai_feedback") {
        // Пересмотр по замечанию: новое заключение и ответ модели — в ленте «Комментарии».
        setActionMessage(null);
        await reloadPrepared();
        setScore(await api.get<AiProfileScore | null>(`/tenders/${tender.id}/ai-score`));
        await loadFeedback();
      } else {
        await reloadPrepared();
        setScore(await api.get<AiProfileScore | null>(`/tenders/${tender.id}/ai-score`));
        await loadExtra();
        await loadFeedback();
      }
    };

    // Пересчёт оценки сам достраивает анализ и матрицу, если их не было (28.09.2026), —
    // вкладки «Требования» и «Соответствие» перечитываются, а не показывают прежнее.
    const reloadPrepared = async () => {
      setRequirements(null);
      setMatrix(null);
      if (activeTab === "requirements" || activeTab === "compliance") await loadRequirements();
      if (activeTab === "compliance" || activeTab === "unresolved") await loadMatrix();
    };

    const interval = setInterval(async () => {
      try {
        const jobs = await api.get<BackgroundJob[]>(`/jobs?tender_id=${tender.id}&limit=5`);
        const job = jobs.find((item) => item.id === jobId);
        if (cancelled || !job) return;
        if (job.status === "queued" || job.status === "running") {
          setJobProgress(jobProgressText(job));
          return;
        }
        clearInterval(interval);
        await finish(job);
      } catch {
        // Разрыв связи не должен гасить индикатор: следующая попытка через две секунды.
      }
    }, JOB_POLL_MS);

    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [
    jobId,
    runningAction,
    tender.id,
    loadUnresolvedCount,
    activeTab,
    applyTender,
    loadRequirements,
    loadMatrix,
    loadExtra,
    loadFeedback,
  ]);

  const saveChanges = async (changes: TenderUpdate) => {
    setError(null);
    try {
      applyTender(await api.patch<Tender>(`/tenders/${tender.id}`, changes));
      if (history !== null) await loadHistory();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось сохранить изменения");
    }
  };

  // Свой адрес, а не общая правка карточки: иначе в ленте действий и PDF-отчёте по сотруднику
  // отметка выглядела «Правкой закупки» (вопрос коллеги, 14.12.2026).
  const setRelevance = async (status: "confirmed" | "rejected") => {
    setError(null);
    try {
      applyTender(await api.patch<Tender>(`/tenders/${tender.id}/relevance`, { relevance_status: status }));
      if (history !== null) await loadHistory();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось сохранить изменения");
    }
  };

  // Избранное (замечание тестировщика 16.09.2026): отложить закупку, чтобы вернуться к ней
  // позже. Личное — у каждого пользователя своё; раздел «Избранное» на странице тендеров
  // показывает отложенное вне фильтров по умолчанию.
  const toggleBookmark = async () => {
    setError(null);
    try {
      applyTender(
        tender.is_bookmarked
          ? await api.delete<Tender>(`/tenders/${tender.id}/bookmark`)
          : await api.put<Tender>(`/tenders/${tender.id}/bookmark`, {}),
      );
      if (history !== null) await loadHistory();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось изменить избранное");
    }
  };

  // Теги (замечание 17.09.2026): общие для команды метки. Отправляется полный набор —
  // сервер сам считает разницу и пишет её в историю.
  const setTags = async (tagIds: string[]) => {
    setError(null);
    try {
      applyTender(await api.put<Tender>(`/tenders/${tender.id}/tags`, { tag_ids: tagIds }));
      if (history !== null) await loadHistory();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось изменить теги");
    }
  };

  const changeStage = async (stage: TenderStage) => {
    setError(null);
    try {
      applyTender(await api.patch<Tender>(`/tenders/${tender.id}/stage`, { stage }));
      if (history !== null) await loadHistory();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось сменить этап");
    }
  };

  /** Согласие с заключением ИИ — просто запись в «Комментариях». */
  const agreeWithScore = async () => {
    setScoreError(null);
    try {
      await api.post<AiFeedbackCreated>(`/tenders/${tender.id}/ai-score/feedback`, { kind: "agree" });
      await loadFeedback();
      window.dispatchEvent(new Event(ANSWERS_CHANGED));
    } catch (err) {
      setScoreError(err instanceof ApiError ? err.message : "Не удалось сохранить ответ");
      // 409 — ответ другого менеджера уже на валидации: показать его под замочком.
      if (err instanceof ApiError && err.status === 409) await loadFeedback();
    }
  };

  /** Несогласие: замечание уходит модели на пересмотр, карточка следит за задачей. */
  const disagreeWithScore = async (text: string) => {
    setScoreError(null);
    try {
      const created = await api.post<AiFeedbackCreated>(`/tenders/${tender.id}/ai-score/feedback`, {
        kind: "disagree",
        text,
      });
      setFeedback((prev) => [created.feedback, ...(prev ?? [])]);
      if (created.job) {
        setRunningAction("ai-feedback");
        setJobId(created.job.id);
      }
      // Ответ администратора (и тендерного специалиста) заменяет ответы менеджеров на валидации — перечитать их статус.
      if (isTenderAdmin(user)) await loadFeedback();
      window.dispatchEvent(new Event(ANSWERS_CHANGED));
    } catch (err) {
      setScoreError(err instanceof ApiError ? err.message : "Не удалось отправить замечание");
      if (err instanceof ApiError && err.status === 409) await loadFeedback();
      throw err;
    }
  };

  const addComment = async (text: string) => {
    setError(null);
    try {
      await api.post(`/tenders/${tender.id}/comments`, { text });
      await loadHistory();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось сохранить комментарий");
    }
  };

  const cardTable = (key: string) => card?.tables?.[key];
  const cardTableCount = (key: string) => cardTable(key)?.rows.length;

  // Порядок вкладок — раздела 5.6 ТЗ: Основное, Дополнительно, Документы, Расчёт,
  // Конкуренция, Заявка. Остальное (карточка источника, требования, таблицы извещения,
  // история) идёт следом — это служебные разрезы тех же данных.
  //
  // «Похожие» убрана (04.09.2026): вкладка требует посчитанных эмбеддингов по
  // представительному корпусу, до тех пор честно показывала «недостаточно данных» и только
  // занимала место в ряду. Похожие закупки при этом никуда не делись — они по-прежнему
  // перечислены в блоке «AI-оценка по профилю» как обоснование измерения History.
  // Вкладки делятся на основные и «Ещё» (правка 28.09.2026). Раньше в ряд выстраивалось до
  // четырнадцати вкладок с иконками, и половина пряталась за правым краем — человек не знал,
  // что они есть. На виду то, с чем решают об участии: сама закупка, документы, требования,
  // конкуренция, расчёт и заявка. Служебные разрезы (карточка источника, таблицы извещения,
  // история) — в меню, и если открыта одна из них, её имя показывается на кнопке меню.
  //
  // «Похожие» убрана (04.09.2026): вкладка требует посчитанных эмбеддингов по
  // представительному корпусу, до тех пор честно показывала «недостаточно данных» и только
  // занимала место в ряду. Похожие закупки при этом никуда не делись — они по-прежнему
  // перечислены в блоке «AI-оценка по профилю» как обоснование измерения History.
  //
  // «Дополнительно» и «Заявка» поменялись местами (замечание 13.10.2026): условия закупки
  // (обеспечение, сроки поставки, оплата) смотрят при каждом решении об участии, а заявку
  // готовят по малой доле закупок — ей хватает места в меню «Ещё».
  // У завершённой закупки «Журнал событий» — первой вкладкой, а не в меню «Ещё».
  const eventsTab = {
    key: "events" as TabKey,
    label: "Журнал событий",
    badge: (card?.tables?.events?.rows.length ?? 0) + (monitoring?.events.length ?? 0),
    dot: hasNewEvents,
  };
  const primaryTabs: { key: TabKey; label: string; badge?: number; dot?: boolean }[] = [
    ...(finished ? [eventsTab] : []),
    { key: "overview", label: "Основное" },
    { key: "documents", label: "Документы", badge: documents?.length },
    { key: "extra", label: "Дополнительно" },
    // «Требования» — очередь нераспознанного (созвон 17.12.2026, раздел 228): то, что разбор
    // не определил или не отнёс к параметру, специалист разбирает здесь. Полный перечень
    // (услуги, участник, поставка) — в «Ещё → Все требования» (16.12.2026: «всё расписано в
    // «Конкуренции»»).
    {
      key: "unresolved",
      label: "Требования",
      badge: matrix ? unresolvedRequirements(matrix).length : unresolvedCount ?? undefined,
    },
    { key: "compliance", label: "Конкуренция" },
    { key: "calculation", label: "Расчёт" },
    // Кто и когда работал с закупкой, версии разбора, просмотры (раздел 197) — последней.
    { key: "info", label: "Информация" },
  ];
  const tableTabs: { key: TabKey; label: string; dot?: boolean }[] = [
    { key: "lots", label: "Лоты" },
    { key: "changes", label: "Изменения" },
    { key: "protocols", label: "Протоколы" },
    { key: "contracts", label: "Договоры" },
    { key: "events", label: "Журнал событий", dot: hasNewEvents },
  ];
  const moreTabs: { key: TabKey; label: string; badge?: number; dot?: boolean }[] = [
    { key: "requirements", label: "Все требования", badge: requirements?.length ?? tender.requirements_count },
    { key: "application", label: "Заявка" },
    { key: "card", label: "Карточка закупки" },
    ...tableTabs
      .filter((tab) => !(finished && tab.key === "events"))
      .filter(
        (tab) =>
          cardTable(tab.key) ||
          (tab.key === "events" && !!monitoring && (monitoring.enabled || monitoring.events.length > 0)),
      )
      .map((tab) => ({
        ...tab,
        badge:
          tab.key === "events"
            ? (cardTableCount(tab.key) ?? 0) + (monitoring?.events.length ?? 0)
            : cardTableCount(tab.key),
      })),
    { key: "history", label: "История" },
  ];
  const activeMoreTab = moreTabs.find((tab) => tab.key === activeTab);

  const headerActions: {
    key: string;
    label: string;
    icon: typeof Sparkles;
    hint?: string;
    disabled?: boolean;
    onSelect: () => void;
  }[] = [
    {
      key: "review",
      label: finished
        ? "Разбор недоступен — закупка завершена"
        : runningAction === "review"
          ? "Разбор идёт…"
          : "Разобрать закупку заново",
      icon: Sparkles,
      hint: finished ? FINISHED_LOCK : REVIEW_HINT,
      disabled: finished || runningAction !== null,
      onSelect: () => void startJob("review"),
    },
    { key: "tag", label: "Поставить тег", icon: TagIcon, onSelect: () => setIsTagPickerOpen(true) },
    {
      key: "upload",
      label: "Приложить файл",
      icon: readOnly ? Lock : Upload,
      hint: readOnly
        ? `Документы прикладывает тендерный специалист. ${MANAGER_LOCK_HINT}`
        : "Проект договора, ТЗ или спецификация, присланные заказчиком",
      disabled: isUploading || readOnly,
      onSelect: () => uploadInputRef.current?.click(),
    },
    {
      key: "share-titled",
      label: "Скопировать ссылку с названием",
      icon: Copy,
      hint: "Номер, название и ссылка — чтобы в чате было видно, что за закупка",
      onSelect: () => void shareTender(tender, "titled"),
    },
    { key: "history", label: "История и комментарии", icon: History, onSelect: () => setActiveTab("history") },
  ];

  const overall = percentValue(tender.ai_score);
  // Цвет оценки текстом, без плашки: те же пороги, что у scoreBadgeClass.
  const scoreTextClass = (percent: number) =>
    percent >= 80 ? "text-emerald-300" : percent >= 50 ? "text-amber-300" : "text-red-300";

  return (
    <div className="relative flex h-full min-h-0 flex-col">
      {isCommentsOpen && (
        <TenderCommentsDrawer items={feedback} onClose={() => setIsCommentsOpen(false)} />
      )}
      {/* Поле выбора файла — вне вкладок: «Приложить файл» есть и в меню шапки. */}
          <input
            ref={uploadInputRef}
            type="file"
            multiple
            accept=".pdf,.doc,.docx,.rtf,.xls,.xlsx,.xlsm,.txt,.zip,.7z,.rar"
            className="hidden"
            onChange={(e) => {
              if (e.target.files) void uploadDocuments(e.target.files);
              e.target.value = "";
            }}
          />
      {/* Шапка карточки (переделана 28.09.2026). Было три яруса: бейджи, заголовок с
          тегами и отдельный ряд кнопок (этап, релевантность, разбор). Теперь заголовок
          читается первым, а действия — иконками в одну строку справа: они нужны по разу на
          закупку, а занимали сотню пикселей высоты у каждой. */}
      <div className="shrink-0 px-6 pt-4">
        <div className="mb-2 flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2 text-xs text-zinc-500">
            <span className="font-medium text-zinc-400">{foundInLabel(tender)}</span>
            <span className="text-zinc-700">·</span>
            <span className="truncate tabular-nums">№ {tender.display_number ?? tender.external_id}</span>
          </div>

          <div className="flex shrink-0 items-center gap-0.5">
            {/* Релевантность — двумя иконками без рамки и подписи (редизайн 20.10.2026):
                выбранная подсвечена цветом, а словами состояние названо в строке свойств под
                заголовком — в ряду действий надпись «Неактуальна» дублировала этап. */}
            {readOnly ? (
              // Отметки «Релевантна/Неактуальна» ставит тендерный специалист (раздел 197).
              <HeaderAction
                label={`Отметку «Релевантна / Неактуальна» ставит тендерный специалист. ${MANAGER_LOCK_HINT}`}
                icon={Lock}
                className="cursor-not-allowed text-zinc-600"
              />
            ) : (
              <>
                <HeaderAction
                  label={
                    tender.relevance_status === "confirmed" ? "Отмечена как релевантная" : "Отметить как релевантную"
                  }
                  icon={BadgeCheck}
                  pressed={tender.relevance_status === "confirmed"}
                  onClick={
                    tender.relevance_status === "confirmed" ? undefined : () => void setRelevance("confirmed")
                  }
                  className={
                    tender.relevance_status === "confirmed"
                      ? "bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/20"
                      : "hover:text-emerald-300"
                  }
                />
                <HeaderAction
                  label={
                    tender.relevance_status === "rejected" ? "Отмечена как неактуальная" : "Отметить как неактуальную"
                  }
                  icon={Ban}
                  pressed={tender.relevance_status === "rejected"}
                  onClick={tender.relevance_status === "rejected" ? undefined : () => void setRelevance("rejected")}
                  className={
                    tender.relevance_status === "rejected"
                      ? "bg-red-500/15 text-red-300 hover:bg-red-500/20"
                      : "hover:text-red-300"
                  }
                />
              </>
            )}
            {/* «Комментарии» — ответы специалистов на заключение ИИ (28.09.2026): не основной
                блок, поэтому за иконкой; число — сколько ответов уже есть (счётчик BoardUI). */}
            <span className="relative inline-flex">
              <HeaderAction
                label="Комментарии специалистов к заключению ИИ"
                icon={MessageSquare}
                onClick={() => setIsCommentsOpen(true)}
              />
              {feedback && feedback.length > 0 && (
                <Counter color="primary" className="pointer-events-none absolute -right-1 -top-1 tabular-nums">
                  {feedback.length}
                </Counter>
              )}
            </span>
            <HeaderAction
              label={tender.is_bookmarked ? "Убрать из избранного" : "В избранное — чтобы вернуться к закупке позже"}
              icon={tender.is_bookmarked ? StarFilled : Star}
              pressed={tender.is_bookmarked}
              onClick={toggleBookmark}
              className={tender.is_bookmarked ? "text-amber-400" : undefined}
            />
            {/* Ссылка на закупку коллеге (16.12.2026, раздел 202): открывается у него целиком на
                отдельной странице, его фильтры и профили не мешают. Есть и в списке, и на странице. */}
            <ShareTenderButton tender={tender} />
            {/* «Загрузить в Битрикс» иконкой (20.10.2026): раньше выгрузка была только на
                отдельной странице, и её не находили. Там кнопка в шапке страницы, здесь не
                дублируется. */}
            {expandable && (
              <BitrixUploadButton
                tenderId={tender.id}
                stage={tender.stage}
                compact
                onTenderChanged={applyTender}
                canChangeStage={!readOnly}
                refreshKey={tender.ai_score}
              />
            )}
            {/* Черта отделяет действия над закупкой от управления самой панелью. */}
            <span className="mx-1 h-4 w-px bg-white/[0.08]" />
            {/* Полная карточка открывается в новой вкладке (24.10.2026): список с фильтрами
                и прокруткой остаётся на месте, к нему не нужно возвращаться заново. */}
            {expandable && (
              <Tip label="Развернуть в новой вкладке">
                <ButtonLink
                  href={`/tenders/${tender.id}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  variant="secondary"
                  size="small"
                  iconOnly
                  leadingIcon={Maximize2}
                  aria-label="Развернуть в новой вкладке"
                />
              </Tip>
            )}
            {/* «Другие действия» — меню BoardUI (Dropdown): строка — значок, название и пояснение мелким
                текстом под ним (раньше пояснение пряталось в подсказке). */}
            <Dropdown isOpen={isActionsOpen} onOpenChange={setIsActionsOpen}>
              <DropdownTrigger
                aria-label="Другие действия"
                // Вид — квадратной кнопки BoardUI (secondary, 32 px): стили из `buttonStyles`, триггер — их Dropdown.
                className={cx(
                  buttonStyles.base,
                  buttonStyles.size.small,
                  buttonStyles.iconOnlySize.small,
                  buttonStyles.variant.secondary,
                )}
              >
                <MoreHorizontal className="size-[18px]" aria-hidden />
              </DropdownTrigger>
              <DropdownPopover aria-label="Другие действия" placement="bottom end" className="w-[300px]">
                {headerActions.map((action, index) => (
                  <Fragment key={action.key}>
                    {index === headerActions.length - 1 && <DropdownDivider />}
                    <DropdownItem
                      onSelect={
                        action.disabled
                          ? undefined
                          : () => {
                              setIsActionsOpen(false);
                              action.onSelect();
                            }
                      }
                      className={action.disabled ? "cursor-not-allowed opacity-50" : undefined}
                    >
                      <action.icon size={16} className="mt-0.5 shrink-0 self-start text-text-secondary" aria-hidden />
                      <span className="flex min-w-0 flex-col items-start text-left">
                        <span className="text-body-medium text-text-primary">{action.label}</span>
                        {action.hint && (
                          <span className="text-caption-1-regular text-text-secondary">{action.hint}</span>
                        )}
                      </span>
                    </DropdownItem>
                  </Fragment>
                ))}
              </DropdownPopover>
            </Dropdown>
            {onClose && <HeaderAction label="Закрыть" icon={X} onClick={onClose} />}
          </div>
        </div>

        {/* Заголовок — без знака решения ИИ слева (редизайн 20.10.2026): крупный цветной
            круг перетягивал внимание с названия, решение теперь — в строке свойств. */}
        <h2 className="text-[17px] font-semibold leading-snug tracking-tight text-white">
          {tender.title}
        </h2>

        {/* Строка свойств: решение и оценка ИИ, этап, отметка человека и теги — то, что
            меняется по ходу работы. Без рамок у каждого элемента (редизайн 20.10.2026): пять
            «кнопок» подряд читались как панель управления; теперь это строка текста через
            точки, а интерактивность видна по наведению. Этап — выпадающим списком без
            подписи, что значит выбранный — в подсказке. */}
        <div className="relative mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
          <span
            className="inline-flex items-center gap-1.5"
            title="Решение ИИ и итоговая AI-оценка по профилю"
          >
            <DecisionMark decision={tender.ai_decision} size="xs" />
            <span
              className={`font-medium tabular-nums ${
                overall === null ? "text-zinc-500" : scoreTextClass(overall)
              }`}
            >
              {overall === null ? "AI-оценки нет" : `AI ${overall}%`}
            </span>
          </span>
          {finished && (
            <>
              <span className="text-zinc-700">·</span>
              <Tip
                label={
                  tender.winner?.name
                    ? `Победитель: ${tender.winner.name}${tender.winner.inn ? `, ИНН ${tender.winner.inn}` : ""}` +
                      (tender.winner.price ? ` · ${formatPrice(tender.winner.price, tender.currency)}` : "") +
                      (tender.winner.source_label ? ` (${tender.winner.source_label})` : "")
                    : "Закупка завершена; победитель пока не известен — Сова проверяет реестр договоров ЕИС"
                }
              >
                <Chip variant="caption" color="yellow" className="gap-1" tabIndex={0}>
                  <Trophy size={12} aria-hidden />
                  Завершён
                </Chip>
              </Tip>
              {tender.winner?.name && (
                <span
                  className={`max-w-[18rem] truncate ${tender.winner.is_ours ? "text-emerald-300" : "text-zinc-300"}`}
                  title={tender.winner.name}
                >
                  {tender.winner.is_ours ? "Мы победили" : `Победил ${tender.winner.name}`}
                </span>
              )}
            </>
          )}
          <span className="text-zinc-700">·</span>
          {readOnly ? (
            <span
              className="inline-flex cursor-not-allowed items-center gap-1 text-zinc-300"
              title={`Этап меняет тендерный специалист. ${MANAGER_LOCK_HINT}`}
            >
              {STAGE_LABELS[tender.stage as TenderStage] ?? tender.stage}
              <Lock size={10} className="text-zinc-600" />
            </span>
          ) : (
            // Этап — выпадающий список BoardUI строчного вида (раздел 207): что значит этап — под названием в списке.
            <Select<TenderStage>
              ariaLabel="Этап работы с закупкой"
              inlineLabel="Этап"
              size="sm"
              value={tender.stage as TenderStage}
              onChange={(stage) => void changeStage(stage)}
              className="-ml-2 w-auto"
              options={STAGE_ORDER.map((stage) => ({
                id: stage,
                label: STAGE_LABELS[stage],
                text: STAGE_LABELS[stage],
                hint: stageHint(stage) ?? undefined,
              }))}
            />
          )}
          {tender.relevance_status === "confirmed" && (
            <>
              <span className="text-zinc-700">·</span>
              <Chip variant="caption" color="lime">
                Релевантна
              </Chip>
            </>
          )}
          {tender.relevance_status === "rejected" && (
            <>
              <span className="text-zinc-700">·</span>
              <Chip variant="caption" color="rose">
                Неактуальна
              </Chip>
            </>
          )}
          {tender.tags.length > 0 && <span className="text-zinc-700">·</span>}
          {tender.tags.map((tag) => (
            <TagChip
              key={tag.id}
              tag={tag}
              onClick={() =>
                void setTags(tender.tags.filter((t) => t.id !== tag.id).map((t) => t.id))
              }
              title={`${tag.name} — нажмите, чтобы снять`}
            />
          ))}
          <Tip label="Поставить тег">
            <Button
              variant="secondary"
              size="xs"
              iconOnly
              leadingIcon={TagIcon}
              aria-label="Поставить тег"
              aria-expanded={isTagPickerOpen}
              onClick={() => setIsTagPickerOpen((v) => !v)}
              className={isTagPickerOpen ? "bg-button-ghost-active text-indigo-300" : undefined}
            />
          </Tip>
          {isTagPickerOpen && (
            <TagPicker
              selectedIds={tender.tags.map((tag) => tag.id)}
              onChange={(ids) => void setTags(ids)}
              onClose={() => setIsTagPickerOpen(false)}
              anchorClassName="left-0 top-full"
            />
          )}
        </div>

        {/* Вкладки — `Tabs` BoardUI (16.12.2026, раздел 207): подчёркивание едет к выбранной, число — их
            счётчиком. Раздел из «Ещё», если открыт, встаёт последней вкладкой — видно, где ты; react-aria
            иначе сам выбрал бы первую вкладку, не найдя выбранную в списке. «Ещё» — меню BoardUI рядом. */}
        <div className="mt-2 flex items-end gap-1">
          <Tabs
            selectedKey={activeTab}
            onSelectionChange={(key) => setActiveTab(key as TabKey)}
            className="min-w-0 flex-1 gap-0"
          >
            <TabList aria-label="Разделы закупки" className="overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
              {[...primaryTabs, ...(activeMoreTab ? [activeMoreTab] : [])].map((tab) => (
                <Tab key={tab.key} id={tab.key} count={tab.badge ? tab.badge : undefined}>
                  {tab.label}
                  {tab.dot && newEventsDot}
                </Tab>
              ))}
            </TabList>
          </Tabs>
          <Dropdown isOpen={isMoreOpen} onOpenChange={setIsMoreOpen}>
            <DropdownTrigger
              aria-label="Другие разделы закупки"
              className="mb-px flex h-9 shrink-0 items-center gap-1 whitespace-nowrap rounded-lg px-2.5 text-body-regular text-text-primary transition-colors hover:bg-button-ghost-hover"
            >
              Ещё
              {moreTabs.some((tab) => tab.dot) && newEventsDot}
              <ChevronDown size={14} aria-hidden className={isMoreOpen ? "rotate-180 transition-transform" : "transition-transform"} />
            </DropdownTrigger>
            <DropdownPopover aria-label="Другие разделы закупки" placement="bottom end" variant="compact" className="w-[260px]">
              {moreTabs.map((tab) => (
                <DropdownItem
                  key={tab.key}
                  selected={tab.key === activeTab}
                  onSelect={() => {
                    setIsMoreOpen(false);
                    setActiveTab(tab.key);
                  }}
                  className="justify-between"
                >
                  <span className="flex items-center gap-1.5">
                    {tab.label}
                    {tab.dot && newEventsDot}
                  </span>
                  {tab.badge !== undefined && tab.badge > 0 && <Counter className="tabular-nums">{tab.badge}</Counter>}
                </DropdownItem>
              ))}
            </DropdownPopover>
          </Dropdown>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
        {error && (
          <div className="mb-4 rounded-lg border border-red-500/20 bg-red-500/10 px-3 py-2 text-xs text-red-400">
            {error}
          </div>
        )}
        {/* Ход задачи (редизайн 23.10.2026): карточка с Мирой и шкалой по шагам вместо
            строки текста — «Шаг 1 из 3» теперь видно глазами, а не читается. */}
        {/* Заключение, полный разбор и пересмотр на «Основном» показывает сама Мира — второй
            баннер над ней дублировал ту же задачу (замечание 23.10.2026). */}
        {runningAction !== null && !(activeTab === "overview" && MIRA_ACTIONS.has(runningAction)) && (
          <div className="surface relative mb-4 overflow-hidden rounded-2xl px-4 py-3">
            <div className="flex items-center gap-3">
              <Mira
                size={34}
                busy
                mood={
                  runningAction === "ai-feedback"
                    ? "listening"
                    : runningAction === "analyze"
                      ? "reading"
                      : runningAction === "evaluate"
                        ? "comparing"
                        : moodFromProgress(jobProgress)
                }
              />
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-2">
                  <span className="truncate text-[13px] font-medium text-zinc-100">
                    {runningAction === "review"
                      ? "Полный разбор закупки"
                      : runningAction === "analyze"
                        ? "Анализ документов"
                        : runningAction === "evaluate"
                          ? "Расчёт соответствия"
                          : runningAction === "ai-feedback"
                            ? "Пересмотр по замечанию"
                            : "Заключение ИИ"}
                  </span>
                  {parseStep(jobProgress) && (
                    <span className="shrink-0 text-xs tabular-nums text-zinc-500">
                      {parseStep(jobProgress)?.step} / {parseStep(jobProgress)?.total}
                    </span>
                  )}
                </div>
                {/* Ход задачи от сервера (28.09.2026): «Матрица соответствия: 6 из 17
                    производителей» вместо безымянного индикатора на десять минут. */}
                <div className="truncate text-xs text-indigo-300/90">
                  {parseStep(jobProgress)?.label ?? jobProgress?.replace(/…$/, "") ?? "Ставлю в очередь…"}
                </div>
              </div>
              {jobId && !readOnly && (
                <Tip label="Убрать из очереди; идущий разбор остановится на ближайшем запросе к модели, сохранённое останется">
                  <Button
                    variant="secondary"
                    size="small"
                    leadingIcon={isCancellingJob ? BusyIcon : X}
                    disabled={isCancellingJob}
                    onClick={() => void cancelRunningJob()}
                  >
                    {isCancellingJob ? "Отменяю…" : "Отменить"}
                  </Button>
                </Tip>
              )}
            </div>
            <StepProgress text={jobProgress} className="mt-3" />
            <p className="mt-2 text-[11px] text-zinc-500">Можно перейти к другой закупке — работа продолжится.</p>
          </div>
        )}

        {/* Разбор уже запущен другим человеком (раздел 197): карточка следит за его задачей —
            второй разбор поверх первого не запускается. */}
        {runningAction !== null && jobOwner && (
          <div className="mb-4 flex items-center gap-2 rounded-lg border border-amber-400/20 bg-amber-400/[0.05] px-3 py-2 text-xs text-amber-200">
            <Loader2 size={13} className="shrink-0 animate-spin" />
            Закупку уже разбирает {jobOwner} — дождитесь результата, он появится здесь сам.
          </div>
        )}

        {actionMessage && (
          <div className="mb-4 rounded-lg border border-indigo-500/20 bg-indigo-500/[0.06] px-3 py-2 text-xs text-indigo-300">
            {actionMessage}
          </div>
        )}

        {activeTab === "overview" && (
          <div className="space-y-5">
            {/* Что и сколько закупается — первым (24.10.2026): заключение Миры длинное, и под
                ним количество приборов не видели без прокрутки. Блок в несколько строк. */}
            <PositionsSummary
              positions={positions}
              analyzed={tender.requirements_count > 0}
              onShowAll={() => setActiveTab("requirements")}
            />
            {/* Главная метрика — выше данных источника: с неё начинается решение об участии. */}
            <TenderAiScorePanel
              score={score}
              // Полный разбор заканчивается той же оценкой: пока он идёт, заключение занято,
              // иначе «Разобрать» здесь звало вторую задачу поверх него (29.09.2026).
              isRunning={runningAction === "ai-score" || runningAction === "review"}
              isReviewing={runningAction === "ai-feedback"}
              progress={
                runningAction === "ai-score" || runningAction === "review" ? jobProgress : null
              }
              // Без требований оценка вышла бы «только по карточке» — так получались 34% по
              // закупке, ТЗ которой никто не читал. Первый разбор поэтому полный.
              onRun={() =>
                void startJob(score || tender.requirements_count > 0 ? "ai-score" : "review")
              }
              locked={finished ? FINISHED_LOCK : null}
              onCancel={jobId && !readOnly ? () => void cancelRunningJob() : undefined}
              isCancelling={isCancellingJob}
              error={scoreError}
              feedback={feedback}
              onAgree={agreeWithScore}
              onDisagree={disagreeWithScore}
              onOpenComments={() => setIsCommentsOpen(true)}
            />
            <TenderOverviewTab tender={tender} onSave={saveChanges} readOnly={readOnly} />
          </div>
        )}

        {activeTab === "extra" && (
          <TenderExtraTab
            data={extra}
            isLoading={isExtraLoading}
            isRunning={
              isExtraRunning || runningAction === "ai-score" || runningAction === "review"
            }
            onRun={() => void runExtraSections()}
            error={extraError}
            locked={finished ? FINISHED_LOCK : null}
          />
        )}

        {activeTab === "calculation" && (
          <TenderCalculationTab
            statistics={niche}
            isLoading={isNicheLoading}
            okpd2={tender.okpd2_code}
          />
        )}

        {activeTab === "application" && (
          <TenderApplicationTab profile={profile} documents={documents} />
        )}

        {activeTab === "card" && (
          <TenderCardTab
            card={card}
            isLoading={isCardLoading}
            onRefresh={() => void loadCard(true)}
            isRefreshing={isCardRefreshing}
          />
        )}

        {/* Завершённая закупка открывается здесь — итог (кто победил) первым. */}
        {activeTab === "events" && finished && <WinnerBlock tender={tender} />}
        {activeTab === "events" && <TenderEventsJournal state={monitoring} />}
        {activeTab === "events" && <TenderGuaranteesRegistry tenderId={tender.id} readOnly={readOnly} />}

        {(activeTab === "lots" ||
          activeTab === "changes" ||
          activeTab === "protocols" ||
          activeTab === "contracts" ||
          (activeTab === "events" && (cardTable("events") || !monitoring?.events.length))) && (
          <TenderCardTab
            card={card}
            isLoading={isCardLoading}
            onRefresh={() => void loadCard(true)}
            isRefreshing={isCardRefreshing}
            tableKeys={[activeTab]}
          />
        )}

        {activeTab === "documents" && (
          <div>
            <div className="mb-3 flex items-center justify-between gap-3">
              <span className="text-xs text-zinc-500">
                Документы закупки — с площадки и приложенные вручную
              </span>
              <Tip
                label={
                  readOnly
                    ? `Документы прикладывает тендерный специалист. ${MANAGER_LOCK_HINT}`
                    : "Приложить файл, присланный заказчиком: проект договора, ТЗ, спецификацию"
                }
              >
                <Button
                  variant="secondary"
                  size="small"
                  leadingIcon={isUploading ? BusyIcon : readOnly ? Lock : Upload}
                  disabled={isUploading}
                  aria-disabled={readOnly}
                  onClick={readOnly ? undefined : () => uploadInputRef.current?.click()}
                >
                  {isUploading ? "Загружаю…" : "Добавить файл"}
                </Button>
              </Tip>
            </div>
            {documents === null && !docsError && (
              <SkeletonBlocks rows={3} blockClassName="h-14" />
            )}
            {docsError && <div className="text-sm text-red-400">{docsError}</div>}
            {documents && documents.length === 0 && (
              <div className="text-sm text-zinc-500">
                Документов нет — приложите файл кнопкой «Добавить файл»
              </div>
            )}
            {documents && documents.length > 0 && (
              <div className="space-y-2">
                {documents.map((document) => (
                  <DocumentRow
                    key={document.id}
                    document={document}
                    onDownload={() => void handleDownload(document)}
                    isDownloading={downloadingId === document.id}
                    onTogglePriority={readOnly ? undefined : () => void togglePriority(document)}
                  />
                ))}
              </div>
            )}
          </div>
        )}

        {activeTab === "requirements" &&
          (requirements === null ? (
            <SkeletonList rows={6} />
          ) : (
            <TenderRequirementsTab
              requirements={requirements}
              positions={positions ?? []}
              analysis={
                analysisJob === undefined
                  ? null
                  : {
                      ran: analysisJob !== null && analysisJob.status === "success",
                      documentsWithText:
                        documents === null
                          ? null
                          : documents.filter((document) => document.has_text).length,
                    }
              }
            />
          ))}

        {activeTab === "unresolved" &&
          (matrix === null ? (
            <SkeletonBlocks rows={4} blockClassName="h-24" />
          ) : (
            <TenderUnresolvedTab
              tenderId={tender.id}
              matrix={matrix}
              onMatrixChange={(next) => {
                setMatrix(next);
                setUnresolvedCount(unresolvedRequirements(next).length);
              }}
              readOnly={readOnly}
              onShowAll={() => setActiveTab("requirements")}
            />
          ))}

        {activeTab === "compliance" &&
          (matrix === null ? (
            <SkeletonBlocks rows={5} blockClassName="h-11" />
          ) : (
            <>
              {/* Интеграция в ПО верхнего уровня — отдельно и над матрицей: ответ на самое
                  частое требование ТЗ должен быть виден сразу (замечание тестировщика 16.09.2026). */}
              <TenderUpperSoftwareBlock tenderId={tender.id} />
              {/* Допуски (ПП 719, ЗАК Россетей, реестр ПО) — по той же причине над матрицей. */}
              <TenderRegistryBlock tenderId={tender.id} />
              <TenderComplianceTab
                tenderId={tender.id}
                matrix={matrix}
                onMatrixChange={setMatrix}
                requirementsCount={
                  requirements === null
                    ? null
                    : requirements.filter((item) => item.kind === "product").length
                }
              />
            </>
          ))}

        {activeTab === "history" && (
          <TenderHistoryTab entries={history} onComment={readOnly ? undefined : addComment} />
        )}

        {activeTab === "info" && <TenderInfoTab info={info} onRefresh={() => void loadInfo()} />}
      </div>
    </div>
  );
}
