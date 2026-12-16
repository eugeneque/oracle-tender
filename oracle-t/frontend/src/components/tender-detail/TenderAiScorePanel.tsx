import { useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertOctagon,
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Info,
  Loader2,
  Lock,
  MessageSquareReply,
  RefreshCw,
  Repeat2,
  ThumbsDown,
  ThumbsUp,
  X,
} from "lucide-react";

import { useAuth } from "../../context/useAuth";
import { isTenderAdmin } from "../../utils/access";
import { HIDDEN_FROM_MODEL, LockedAnswer } from "../answers/ReviewLock";
import type {
  AiConclusion,
  AiFeedback,
  AiProfileScore,
  ChecklistItem,
  ConclusionFit,
  ConclusionMetric,
  ConclusionRisk,
  EvidenceItem,
} from "../../api/types";
import { useAiProvider } from "../../hooks/useAiProvider";
import { formatDateTime, percentValue, verdictLabel } from "../../utils/format";
import { AiProviderPicker } from "../AiProviderPicker";
import { Mira, moodFromProgress } from "../mira/Mira";
import type { MiraMood } from "../mira/Mira";
import { MiraFrame } from "../mira/MiraFrame";
import { parseStep } from "../ui/StepProgress";

/**
 * «Заключение ИИ» (28.09.2026) — главный блок карточки закупки.
 *
 * Раньше здесь был «Разбор ИИ»: три шкалы профиля (История / Задача / Компетенции) и
 * шесть цветных карточек текста. Он отвечал на вопрос «похожа ли закупка на нас», а
 * тендерному отделу нужен другой ответ — проходим ли мы, каким прибором, а если нет — кто
 * проходит. Поэтому сверху стоит вывод, под ним приборы, затем стратегия входа, риски и
 * метрики. Измерения профиля не пропали — они в свёрнутом «Как считались измерения».
 *
 * Редизайн 23.10.2026: блок ведёт Мира — маскот ИИ вместо переливающейся сферы. По её
 * лицу видна стадия (читает документы, сверяет с каталогом, думает) и итог (подходим, с
 * оговорками, не подходим), под шапкой во время работы — шкала по шагам.
 *
 * С заключением специалист соглашается или спорит. Причина несогласия уходит модели на
 * пересмотр, ответ модели показывается здесь же, а вся переписка — в «Комментариях».
 */

const FIT_MOOD: Record<ConclusionFit, MiraMood> = {
  fit: "happy",
  fit_with_caveats: "doubtful",
  not_fit: "sad",
  unknown: "idle",
};

/** Что Мира делает сейчас — от первого лица, по стадии задачи на сервере. */
function busyLine(mood: MiraMood, progress: string | null): string {
  if (mood === "listening") return "Перечитываю закупку с учётом вашего замечания…";
  if (mood === "reading") return "Читаю документацию закупки…";
  if (mood === "comparing") {
    // «Матрица соответствия: 6 из 17 производителей — Энергомера» — ход полезнее общей фразы.
    return progress && !parseStep(progress) ? `${progress.replace(/…$/, "")}…` : "Сверяю требования с каталогом…";
  }
  // «AI-оценка: измерения «Задача» и «Компетенции»» — конкретнее общей фразы.
  if (progress && !parseStep(progress)) return `${progress.replace(/…$/, "")}…`;
  return "Думаю над заключением…";
}

const FIT_STYLE: Record<ConclusionFit, string> = {
  fit: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  fit_with_caveats: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  not_fit: "border-red-500/30 bg-red-500/10 text-red-300",
  unknown: "border-white/10 bg-white/5 text-zinc-400",
};

const PRODUCT_STATUS_STYLE: Record<string, string> = {
  fits: "text-emerald-300",
  partial: "text-amber-300",
  not_fits: "text-red-300",
  unchecked: "text-zinc-500",
};

const PRODUCT_STATUS_ICON: Record<string, typeof Check> = {
  fits: Check,
  partial: AlertTriangle,
  not_fits: AlertOctagon,
  unchecked: Info,
};

const SEVERITY_STYLE: Record<ConclusionRisk["severity"], { dot: string; label: string }> = {
  significant: { dot: "bg-red-400", label: "значительный" },
  moderate: { dot: "bg-amber-400", label: "умеренный" },
  minor: { dot: "bg-zinc-500", label: "незначительный" },
};

const METRIC_TONE: Record<ConclusionMetric["tone"], string> = {
  good: "text-emerald-300",
  warn: "text-amber-300",
  bad: "text-red-300",
  neutral: "text-zinc-100",
};

function SectionTitle({ children, aside }: { children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <div className="mb-2 flex items-baseline justify-between gap-3">
      <h4 className="text-xs font-medium uppercase tracking-wide text-zinc-500">{children}</h4>
      {aside}
    </div>
  );
}

function Products({ conclusion }: { conclusion: AiConclusion }) {
  return (
    <div>
      <SectionTitle
        aside={
          !conclusion.matrix_built && (
            <span className="text-[11px] text-zinc-600">
              {conclusion.product_requirements
                ? "с каталогом не сравнивались"
                : "по ТЗ не проверялись"}
            </span>
          )
        }
      >
        Наши приборы
      </SectionTitle>
      {conclusion.our_products.length === 0 ? (
        <p className="text-sm text-zinc-500">Подходящего прибора в каталоге МИРТЕК не названо.</p>
      ) : (
        <ul className="divide-y divide-white/[0.06]">
          {conclusion.our_products.map((item, index) => {
            const Icon = PRODUCT_STATUS_ICON[item.status] ?? Info;
            return (
              <li key={item.product_id} className="flex gap-2.5 py-2 first:pt-0">
                <Icon size={15} className={`mt-0.5 shrink-0 ${PRODUCT_STATUS_STYLE[item.status]}`} />
                <div className="min-w-0">
                  <div className="flex flex-wrap items-baseline gap-x-2">
                    <span className={`text-sm ${index === 0 ? "font-medium text-zinc-100" : "text-zinc-200"}`}>
                      {item.model}
                    </span>
                    <span className={`text-xs ${PRODUCT_STATUS_STYLE[item.status]}`}>{item.status_label}</span>
                  </div>
                  {item.note && <p className="text-xs leading-relaxed text-zinc-500">{item.note}</p>}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

/** Почему матрицы нет: от этого зависит, что делать — ждать документов или пересчитать. */
function matrixMissingText(conclusion: AiConclusion): string {
  const count = conclusion.product_requirements;
  if (count === 0) {
    return "В документации нет требований к товару — сравнивать приборы конкурентов не с чем.";
  }
  const extracted = count ? `ТЗ разобрано (требований к товару: ${count}), но ` : "";
  return (
    `${extracted}${count ? "м" : "М"}атрица соответствия не построена — ` +
    "«Обновить» достроит её и пересчитает заключение."
  );
}

function Competitors({ conclusion }: { conclusion: AiConclusion }) {
  return (
    <div>
      <SectionTitle>{conclusion.fit === "not_fit" ? "Кто проходит вместо нас" : "Кто ещё проходит"}</SectionTitle>
      {conclusion.competitors.length === 0 ? (
        <p className="text-sm text-zinc-500">
          {conclusion.matrix_built ? "Проходящих конкурентов не названо." : matrixMissingText(conclusion)}
        </p>
      ) : (
        <ul className="divide-y divide-white/[0.06]">
          {conclusion.competitors.map((item) => {
            const Icon = PRODUCT_STATUS_ICON[item.status] ?? Info;
            return (
              <li key={item.manufacturer_id} className="flex gap-2.5 py-2 first:pt-0">
                <Icon size={15} className={`mt-0.5 shrink-0 ${PRODUCT_STATUS_STYLE[item.status]}`} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline gap-x-2">
                    <span className="text-sm text-zinc-200">
                      {item.manufacturer}
                      {item.model && <span className="text-zinc-400"> · {item.model}</span>}
                    </span>
                    <span className={`text-xs ${PRODUCT_STATUS_STYLE[item.status]}`}>{item.status_label}</span>
                  </div>
                  {item.note && <p className="text-xs leading-relaxed text-zinc-500">{item.note}</p>}
                </div>
                {item.matrix_percentage !== null && (
                  <span className="shrink-0 text-xs tabular-nums text-zinc-500" title="Соответствие по матрице">
                    {Math.round(item.matrix_percentage)}%
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function Strategy({ strategy }: { strategy: NonNullable<AiConclusion["strategy"]> }) {
  return (
    <div>
      <SectionTitle>Стратегия входа</SectionTitle>
      <p className="text-sm leading-relaxed text-zinc-300">{strategy.approach}</p>
      {strategy.price && (
        <p className="mt-2 text-sm leading-relaxed text-zinc-400">
          <span className="text-zinc-500">Цена: </span>
          {strategy.price}
        </p>
      )}
      {strategy.steps.length > 0 && (
        <ol className="mt-3 space-y-1.5">
          {strategy.steps.map((step, index) => (
            <li key={index} className="flex gap-2.5 text-sm text-zinc-300">
              <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-white/[0.06] text-[11px] tabular-nums text-zinc-400">
                {index + 1}
              </span>
              <span className="leading-relaxed">{step}</span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function Risks({ risks }: { risks: ConclusionRisk[] }) {
  return (
    <div>
      <SectionTitle aside={<span className="text-[11px] text-zinc-600">{risks.length}</span>}>Риски</SectionTitle>
      {risks.length === 0 ? (
        <p className="text-sm text-zinc-500">Рисков не названо.</p>
      ) : (
        <ul className="divide-y divide-white/[0.06] rounded-lg border border-white/[0.06]">
          {risks.map((risk, index) => {
            const style = SEVERITY_STYLE[risk.severity] ?? SEVERITY_STYLE.moderate;
            return (
              <li key={index} className="grid grid-cols-[auto_1fr] gap-x-3 px-3 py-2.5">
                <span className={`mt-1.5 h-2 w-2 rounded-full ${style.dot}`} title={style.label} />
                <div className="min-w-0">
                  <div className="flex flex-wrap items-baseline gap-x-2">
                    <span className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
                      {risk.category_label}
                    </span>
                    <span className="text-sm leading-relaxed text-zinc-200">{risk.text}</span>
                  </div>
                  {risk.mitigation && (
                    <p className="mt-0.5 text-xs leading-relaxed text-zinc-500">→ {risk.mitigation}</p>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function Metrics({ metrics }: { metrics: ConclusionMetric[] }) {
  if (metrics.length === 0) return null;
  return (
    <div>
      <SectionTitle>Метрики</SectionTitle>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-4">
        {metrics.map((metric) => (
          <div key={metric.key} className="rounded-lg bg-white/[0.03] px-3 py-2" title={metric.hint ?? undefined}>
            <div className="text-[11px] text-zinc-500">{metric.label}</div>
            <div className={`text-sm font-medium tabular-nums ${METRIC_TONE[metric.tone]}`}>{metric.value}</div>
            {metric.hint && <div className="truncate text-[11px] text-zinc-600">{metric.hint}</div>}
          </div>
        ))}
      </div>
    </div>
  );
}

// --- как считались измерения профиля --------------------------------------------------------

const EVIDENCE_LABELS: Record<string, string> = {
  requirement: "требование",
  company_profile_field: "профиль компании",
  tender_document: "документ",
  similar_tender: "похожий тендер",
  company_participation: "наше участие",
  tender_field: "карточка",
};

const CHECK_STATUS_STYLE: Record<string, string> = {
  met: "text-emerald-300",
  partial: "text-amber-300",
  unknown: "text-amber-300",
  not_met: "text-red-300",
  not_applicable: "text-zinc-500",
};

function Dimension({
  title,
  score,
  comment,
  evidence,
  checklist = null,
}: {
  title: string;
  score: string | null;
  comment: string | null;
  evidence: EvidenceItem[];
  checklist?: ChecklistItem[] | null;
}) {
  const percent = percentValue(score);
  return (
    <div className="py-3 first:pt-0 last:pb-0">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-sm font-medium text-zinc-200">{title}</span>
        <span className="text-sm tabular-nums text-zinc-400">
          {percent === null
            ? checklist !== null && checklist.length === 0
              ? "не применимо"
              : "нет данных"
            : `${percent}%`}
        </span>
      </div>
      {comment && <p className="mt-1 text-xs leading-relaxed text-zinc-400">{comment}</p>}
      {checklist && checklist.length > 0 && (
        <ul className="mt-2 space-y-1">
          {checklist.map((item, index) => (
            <li key={index} className="text-xs text-zinc-400">
              <span className={CHECK_STATUS_STYLE[item.status] ?? "text-zinc-500"}>{item.status_label}</span>
              <span className="text-zinc-300"> · {item.title}</span>
              {item.comment && <span className="text-zinc-500"> — {item.comment}</span>}
            </li>
          ))}
        </ul>
      )}
      {evidence.length > 0 && (
        <ul className="mt-2 space-y-0.5">
          {evidence.slice(0, 8).map((item, index) => (
            <li key={`${item.ref_id}-${index}`} className="text-[11px] text-zinc-500">
              <span className="text-zinc-600">{EVIDENCE_LABELS[item.type] ?? "карточка"}:</span>{" "}
              {item.note ?? item.ref_id}
            </li>
          ))}
          {evidence.length > 8 && <li className="text-[11px] text-zinc-600">и ещё {evidence.length - 8}</li>}
        </ul>
      )}
    </div>
  );
}

function DimensionsDetails({ score, defaultOpen = false }: { score: AiProfileScore; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="border-t border-white/[0.06] pt-3">
      <button
        onClick={() => setOpen((value) => !value)}
        className="flex items-center gap-1 text-xs text-zinc-500 hover:text-zinc-300"
      >
        {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
        Как считались измерения профиля
      </button>
      {open && (
        <div className="mt-3 divide-y divide-white/[0.06]">
          <Dimension
            title="История — наши исходы в похожих закупках"
            score={score.history_score}
            comment={score.history_comment}
            evidence={score.history_evidence}
          />
          <Dimension
            title="Задача — предмет закупки против профиля"
            score={score.task_score}
            comment={score.task_comment}
            evidence={score.task_evidence}
            checklist={score.task_checklist}
          />
          <Dimension
            title="Компетенции — допуски и требования к участнику"
            score={score.competencies_score}
            comment={score.competencies_comment}
            evidence={score.competencies_evidence}
            checklist={score.competencies_checklist}
          />
        </div>
      )}
    </div>
  );
}

// --- ответ специалиста -------------------------------------------------------------------

/** Возражения по похожим закупкам, учтённые в этом заключении (23.10.2026, раздел 71
 * ARCHITECTURE.md): видно, откуда модель взяла знание, и можно открыть исходную закупку. */
function PrecedentsNote({ items }: { items: NonNullable<AiConclusion["precedents"]> }) {
  return (
    <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2">
      <div className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wide text-zinc-500">
        <Repeat2 size={12} />
        Учтены возражения по похожим закупкам
      </div>
      <ul className="mt-1.5 space-y-1.5">
        {items.map((item) => (
          <li key={item.feedback_id} className="text-xs leading-relaxed text-zinc-400">
            <Link
              to={`/tenders/${item.tender_id}`}
              className="text-zinc-300 hover:text-indigo-300"
              title={item.tender_title ?? undefined}
            >
              {item.tender_external_id ? `№ ${item.tender_external_id}` : "Закупка"}
            </Link>
            {item.user_name && <span className="text-zinc-600"> · {item.user_name}</span>}
            {item.text && <span>: «{item.text}»</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * Замечание специалиста, на которое отвечает заключение (14.12.2026). Раньше над заключением был
 * только «Ответ на замечание специалиста», а само замечание — в «Комментариях» за иконкой в шапке:
 * из ленты действий («Замечание к заключению ИИ») его было не найти. Своё замечание — то, после
 * которого ИИ пересмотрел заключение (`after.score_id`); если заключение пересчитали заново
 * («Обновить»), модель отвечает на последнее замечание до расчёта — его и показываем.
 */
function remarkFor(score: AiProfileScore, feedback: AiFeedback[] | null): AiFeedback | null {
  // Ответ менеджера до проверки (и отклонённый) модель не видела — он не «замечание специалиста».
  const remarks = (feedback ?? []).filter(
    (item) => item.kind === "disagree" && item.text && !HIDDEN_FROM_MODEL.includes(item.status),
  );
  const own = remarks.find((item) => item.after?.score_id === score.id);
  if (own) return own;
  if (!score.conclusion?.feedback_response) return null;
  const calculated = score.calculated_at ? Date.parse(score.calculated_at) : Number.POSITIVE_INFINITY;
  return (
    remarks
      .filter((item) => Date.parse(item.created_at) <= calculated)
      .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))[0] ?? null
  );
}

function RemarkThread({
  remark,
  response,
  remarksCount,
  onOpenComments,
}: {
  remark: AiFeedback | null;
  response: string | null | undefined;
  remarksCount: number;
  onOpenComments?: () => void;
}) {
  return (
    <div className="space-y-2.5 border-l-2 border-indigo-400/60 pl-3">
      {remark && (
        <div>
          <div className="flex flex-wrap items-baseline gap-x-2 text-[11px] font-medium uppercase tracking-wide text-zinc-400">
            Замечание специалиста
            <span className="font-normal normal-case tracking-normal text-zinc-500">
              {remark.user_name ?? "Специалист"} · {formatDateTime(remark.created_at)}
            </span>
          </div>
          <p className="mt-0.5 whitespace-pre-line text-sm leading-relaxed text-zinc-200">{remark.text}</p>
        </div>
      )}
      {response && (
        <div>
          <div className="text-[11px] font-medium uppercase tracking-wide text-indigo-300">
            {remark ? "Ответ ИИ" : "Ответ на замечание специалиста"}
          </div>
          <p className="mt-0.5 text-sm leading-relaxed text-zinc-300">{response}</p>
        </div>
      )}
      {onOpenComments && remarksCount > 1 && (
        <button onClick={onOpenComments} className="text-xs text-indigo-300 hover:text-indigo-200">
          Все замечания ({remarksCount}) и как менялось заключение →
        </button>
      )}
    </div>
  );
}

function FeedbackBar({
  score,
  feedback,
  isReviewing,
  onAgree,
  onDisagree,
}: {
  score: AiProfileScore;
  feedback: AiFeedback[] | null;
  isReviewing: boolean;
  onAgree: () => Promise<void>;
  onDisagree: (text: string) => Promise<void>;
}) {
  const { user } = useAuth();
  const manager = user?.role === "manager";
  const [mode, setMode] = useState<"idle" | "disagree">("idle");
  const [text, setText] = useState("");
  const [isSending, setIsSending] = useState(false);

  const agreements = (feedback ?? []).filter(
    (item) => item.kind === "agree" && item.before?.score_id === score.id && !HIDDEN_FROM_MODEL.includes(item.status),
  );
  // Ответ менеджера на валидации (раздел 197): пока он не проверен, второй менеджер не отвечает —
  // видит размытый ответ под замочком; автор видит свой.
  const awaiting = (feedback ?? []).find((item) => item.status === "awaiting_review") ?? null;
  const lastError = (feedback ?? []).find((item) => item.kind === "disagree" && item.status === "error");

  const send = async (action: () => Promise<void>) => {
    setIsSending(true);
    try {
      await action();
      setMode("idle");
      setText("");
    } finally {
      setIsSending(false);
    }
  };

  if (isReviewing) {
    return (
      <div className="flex items-center gap-2 rounded-lg border border-indigo-500/20 bg-indigo-500/[0.06] px-3 py-2 text-xs text-indigo-300">
        <Loader2 size={13} className="animate-spin" />
        ИИ пересматривает заключение по замечанию — ниже прежний вариант.
      </div>
    );
  }

  if (awaiting && (manager || awaiting.user_id === user?.id)) {
    const own = awaiting.user_id === user?.id;
    return (
      <div className="space-y-1.5">
        {own ? (
          <div className="rounded-lg border border-amber-400/20 bg-amber-400/[0.05] px-3 py-2 text-xs text-zinc-300">
            <div className="mb-1 flex items-center gap-1.5 text-amber-300">
              <Lock size={12} />
              Ваш ответ на валидации у проверяющего — модели он передан не будет, пока его не примут
            </div>
            <span className="text-zinc-400">{awaiting.kind === "agree" ? "Согласен" : "Не согласен"}</span>
            {awaiting.text ? `: ${awaiting.text}` : ""}
          </div>
        ) : (
          <LockedAnswer item={awaiting} hint="Новый ответ можно будет дать после решения проверяющего" />
        )}
      </div>
    );
  }

  return (
    <div className="space-y-2">
      {awaiting && (
        <LockedAnswer
          item={awaiting}
          hint={
            isTenderAdmin(user)
              ? "Проверьте его на странице «Тендеры → Ответы» — или ответьте сами, он будет заменён"
              : undefined
          }
        />
      )}
      {mode === "idle" ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-zinc-500">Согласны с заключением?</span>
          <button
            onClick={() => void send(onAgree)}
            disabled={isSending}
            className="flex items-center gap-1.5 rounded-full border border-white/10 px-3 py-1.5 text-xs text-zinc-300 transition-colors hover:border-emerald-500/40 hover:bg-emerald-500/10 hover:text-emerald-300 disabled:opacity-50"
          >
            <ThumbsUp size={13} />
            Согласен
          </button>
          <button
            onClick={() => setMode("disagree")}
            className="flex items-center gap-1.5 rounded-full border border-white/10 px-3 py-1.5 text-xs text-zinc-300 transition-colors hover:border-red-500/40 hover:bg-red-500/10 hover:text-red-300"
          >
            <ThumbsDown size={13} />
            Не согласен
          </button>
          {agreements.length > 0 && (
            <span className="text-[11px] text-zinc-600">
              Согласились: {agreements.map((item) => item.user_name ?? "специалист").join(", ")}
            </span>
          )}
        </div>
      ) : (
        <div className="rounded-lg border border-white/10 bg-white/[0.02] p-3">
          <label className="mb-1.5 block text-xs text-zinc-400">
            {manager
              ? "Почему вы не согласны? Ответ уйдёт на проверку администратору или тендерному специалисту — модели он передаётся только после неё."
              : "Почему вы не согласны? ИИ пересмотрит заключение по вашему замечанию."}
          </label>
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={3}
            autoFocus
            placeholder="В п. 4.2 ТЗ требуется запись в ПП 719 — у МИР С-05 её нет"
            className="w-full resize-y rounded-lg border border-white/10 bg-white/[0.03] px-3 py-2 text-sm text-white placeholder-zinc-600 outline-none focus:border-indigo-500"
          />
          <div className="mt-2 flex items-center gap-2">
            <button
              onClick={() => void send(() => onDisagree(text.trim()))}
              disabled={isSending || text.trim().length < 5}
              className="flex items-center gap-1.5 rounded-lg bg-indigo-500 px-3 py-1.5 text-xs font-medium text-snow hover:bg-indigo-400 disabled:opacity-50"
            >
              {isSending ? <Loader2 size={13} className="animate-spin" /> : <MessageSquareReply size={13} />}
              {manager ? "Отправить на проверку" : "Отправить на пересмотр"}
            </button>
            <button
              onClick={() => setMode("idle")}
              className="rounded-lg px-3 py-1.5 text-xs text-zinc-400 hover:bg-white/5"
            >
              Отмена
            </button>
          </div>
        </div>
      )}
      {lastError && (
        <p className="text-xs text-red-300">
          Пересмотр по замечанию не удался: {lastError.error ?? "ошибка модели"}. Отправьте замечание ещё раз.
        </p>
      )}
    </div>
  );
}

// --- панель ------------------------------------------------------------------------------

const COLLAPSED_KEY = "tender.aiPanelCollapsed";

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

function writeCollapsed(value: boolean): void {
  try {
    if (value) localStorage.setItem(COLLAPSED_KEY, "1");
    else localStorage.removeItem(COLLAPSED_KEY);
  } catch {
    // не запомнили — выбор действует до перезагрузки
  }
}

/** Честный срок: сама оценка — 1–3 минуты, но перед ней сервер достраивает матрицу
 *  соответствия, если её нет, — это по вызову модели на каждого из 17 производителей,
 *  10–15 минут на закупку с десятками требований (28.09.2026). */
function runningHint(progress: string | null): string {
  const tail = "Карточку можно закрыть — работа продолжится, в том числе после перезапуска сервера.";
  if (progress?.startsWith("Матрица")) {
    return `Сначала достраивается матрица соответствия — по вызову модели на каждого производителя, на закупке с десятками требований это 10–15 минут. ${tail}`;
  }
  return `Обычно 1–3 минуты; если перед оценкой нужно достроить матрицу соответствия — до 15 минут. ${tail}`;
}

export function TenderAiScorePanel({
  score,
  isRunning,
  isReviewing,
  progress = null,
  onRun,
  onCancel,
  isCancelling = false,
  error,
  feedback,
  onAgree,
  onDisagree,
  onOpenComments,
  locked = null,
}: {
  score: AiProfileScore | null;
  isRunning: boolean;
  isReviewing: boolean;
  /** Ход задачи от сервера: «Матрица соответствия: 6 из 17 производителей — Энергомера». */
  progress?: string | null;
  onRun: () => void;
  /** Остановить идущую задачу — пока она идёт, кнопка «Обновить» становится «Отменить». */
  onCancel?: () => void;
  isCancelling?: boolean;
  error: string | null;
  feedback: AiFeedback[] | null;
  onAgree: () => Promise<void>;
  onDisagree: (text: string) => Promise<void>;
  /** Открыть «Комментарии» — всю переписку специалистов с ИИ по закупке. */
  onOpenComments?: () => void;
  /** Почему разбор нельзя запустить (закупка завершена, 01.12.2026): кнопка неактивна,
   * «Не согласен» (пересмотр) скрыт, прошлое заключение остаётся для чтения. */
  locked?: string | null;
}) {
  const provider = useAiProvider();
  // Свернуть разбор до шапки (01.12.2026): у завершённых закупок он нужен как справка, а не
  // как первое, что видно. Выбор запоминается для всех карточек.
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const toggleCollapsed = () =>
    setCollapsed((value) => {
      writeCollapsed(!value);
      return !value;
    });
  const conclusion = score?.conclusion ?? null;
  const remark = score ? remarkFor(score, feedback) : null;
  const remarksCount = (feedback ?? []).filter((item) => item.kind === "disagree").length;
  const busy = isRunning || isReviewing;
  // Закупка изменилась после разбора (12.11.2026, раздел 100 ARCHITECTURE.md): новый срок,
  // НМЦК, документы. Разбор сам не перезапускается — блок тускнеет и просит «Обновить».
  const outdatedEvents = score?.outdated_events ?? [];
  // У завершённой закупки «неактуальность» не лечится: обновить разбор нельзя (01.12.2026).
  const outdated = !isRunning && !locked && outdatedEvents.length > 0;
  const mood: MiraMood = isReviewing
    ? "listening"
    : isRunning
      ? moodFromProgress(progress)
      : conclusion
        ? FIT_MOOD[conclusion.fit]
        : error && !score
          ? "error"
          : "idle";

  return (
    <MiraFrame
      tone={busy ? "working" : mood}
      busy={busy}
      progress={isRunning ? progress : null}
      className="surface rounded-[22px]"
    >
      {/* Мягкое свечение под шапкой в цвет настроения Миры. */}
      <div className="mira-glow pointer-events-none absolute inset-x-0 top-0 h-28 rounded-t-[22px]" data-mood={busy ? "working" : mood} />
      <div className="relative flex items-center gap-3.5 px-5 pb-4 pt-5">
        <Mira mood={mood} size={48} busy={busy} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-[15px] font-semibold text-white">Мира</h3>
            {provider && <AiProviderPicker status={provider} />}
            {outdated && (
              <span className="rounded-full border border-amber-400/30 bg-amber-400/10 px-2 py-0.5 text-[11px] font-medium text-amber-300">
                Информация неактуальная
              </span>
            )}
          </div>
          <p className={`mt-0.5 truncate text-xs ${busy ? "text-zinc-300" : "text-zinc-500"}`}>
            {busy
              ? busyLine(mood, progress)
              : collapsed && conclusion
                ? `${conclusion.fit_label} · ${conclusion.headline}`
                : score
                  ? `${formatDateTime(score.calculated_at)}${score.ai_model ? ` · ${score.ai_model}` : ""}`
                  : locked
                    ? "Закупку не разбирали"
                    : "Скажу, проходим ли мы, каким прибором и кто ещё проходит"}
          </p>
        </div>
        {busy && onCancel ? (
          <button
            onClick={onCancel}
            disabled={isCancelling}
            title="Убрать из очереди; идущий разбор остановится на ближайшем запросе к модели, сохранённое останется"
            className="flex shrink-0 items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium text-zinc-400 transition-colors hover:bg-red-500/10 hover:text-red-300 disabled:opacity-50"
          >
            <X size={13} />
            {isCancelling ? "Отменяю…" : "Отменить"}
          </button>
        ) : locked ? (
          <button
            disabled
            title={locked}
            className="flex shrink-0 cursor-not-allowed items-center gap-1.5 rounded-full border border-white/[0.06] px-3.5 py-1.5 text-xs font-medium text-zinc-600"
          >
            <Lock size={12} />
            {score ? "Обновить" : "Разобрать"}
          </button>
        ) : (
          <button
            onClick={onRun}
            disabled={busy}
            title="Пересчитать заключение с учётом всех замечаний"
            className="nav-card flex shrink-0 items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium text-zinc-200 hover:text-white active:scale-[0.97] disabled:opacity-50"
          >
            {busy ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
            {score ? "Обновить" : "Разобрать"}
          </button>
        )}
        <button
          onClick={toggleCollapsed}
          title={collapsed ? "Развернуть разбор" : "Свернуть разбор"}
          aria-expanded={!collapsed}
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-zinc-500 transition-colors hover:bg-white/5 hover:text-zinc-200"
        >
          {collapsed ? <ChevronRight size={16} /> : <ChevronDown size={16} />}
        </button>
      </div>
      {locked && !collapsed && (
        <p className="relative -mt-1 flex items-center gap-1.5 px-5 pb-3 text-[11px] text-zinc-500">
          <Lock size={11} />
          {locked}
        </p>
      )}
      {!collapsed && (
      <>
      {/* Прогресс — по контуру блока (MiraFrame); здесь — подпись шага. */}
      {isRunning && parseStep(progress) && (
        <p className="relative -mt-1 px-5 pb-3 text-[11px] text-zinc-500">
          Шаг {parseStep(progress)?.step} из {parseStep(progress)?.total} · {parseStep(progress)?.label}
        </p>
      )}
      <div className="relative mx-5 h-px bg-white/[0.06]" />

      {outdated && (
        <div className="relative mx-5 mt-4 rounded-xl border border-amber-400/20 bg-amber-400/[0.06] px-3.5 py-2.5 text-xs text-amber-200">
          <p className="font-medium">
            После разбора закупка изменилась — заключение может быть неверным. Нажмите «Обновить».
          </p>
          <ul className="mt-1.5 space-y-0.5 text-amber-200/80">
            {outdatedEvents.slice(0, 5).map((event, index) => (
              <li key={`${event.event_type}-${index}`}>
                {event.title} · {formatDateTime(event.detected_at)}
              </li>
            ))}
            {outdatedEvents.length > 5 && <li>и ещё {outdatedEvents.length - 5}</li>}
          </ul>
        </div>
      )}

      <div
        className={`relative space-y-5 px-5 py-5 transition-opacity ${
          outdated ? "opacity-40 saturate-50" : ""
        }`}
      >
        {error && (
          <div className="rounded-lg border border-red-500/20 bg-red-500/10 px-3 py-2 text-xs text-red-300">{error}</div>
        )}

        {/* Ход — в шапке у Миры; здесь только пометка, что ниже не новый результат. */}
        {isRunning && score && <p className="text-[11px] text-zinc-500">Ниже — прежнее заключение, пока Мира считает новое.</p>}

        {!score && (
          <p className="text-sm text-zinc-500">
            {isRunning
              ? runningHint(progress)
              : locked
                ? "Закупку не разбирали, а после её завершения разбор уже не запускается."
                : error
                ? "Для заключения нужен заполненный профиль компании («Моя компания»)."
                : "Заключения ещё нет — нажмите «Разобрать». Модель прочитает документацию, сравнит закупку с каталогом и профилем компании и скажет, проходим ли мы и каким прибором."}
          </p>
        )}

        {score && conclusion && (
          <>
            <div>
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <span className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${FIT_STYLE[conclusion.fit]}`}>
                  {conclusion.fit_label}
                </span>
                {score.verdict && (
                  <span className="text-xs text-zinc-500">
                    {score.verdict_label ?? verdictLabel(score.verdict)}
                  </span>
                )}
              </div>
              <p className="text-[17px] font-semibold leading-snug tracking-[-0.01em] text-white">{conclusion.headline}</p>
              {conclusion.rationale && (
                <p className="mt-1.5 text-sm leading-relaxed text-zinc-400">{conclusion.rationale}</p>
              )}
            </div>

            {(conclusion.feedback_response || remark) && (
              <RemarkThread
                remark={remark}
                response={conclusion.feedback_response}
                remarksCount={remarksCount}
                onOpenComments={onOpenComments}
              />
            )}

            {conclusion.precedents && conclusion.precedents.length > 0 && (
              <PrecedentsNote items={conclusion.precedents} />
            )}

            {!locked && (
              <FeedbackBar
                score={score}
                feedback={feedback}
                isReviewing={isReviewing}
                onAgree={onAgree}
                onDisagree={onDisagree}
              />
            )}

            <div className="grid gap-5 border-t border-white/[0.06] pt-4 md:grid-cols-2">
              <Products conclusion={conclusion} />
              <Competitors conclusion={conclusion} />
            </div>

            {conclusion.strategy && (
              <div className="border-t border-white/[0.06] pt-4">
                <Strategy strategy={conclusion.strategy} />
              </div>
            )}

            <div className="border-t border-white/[0.06] pt-4">
              <Risks risks={conclusion.risks} />
            </div>

            <div className="border-t border-white/[0.06] pt-4">
              <Metrics metrics={conclusion.metrics} />
            </div>

            <DimensionsDetails score={score} />
          </>
        )}

        {score && !conclusion && (
          <>
            <div>
              {score.verdict && (
                <span className="mb-2 inline-block rounded-md border border-white/10 bg-white/5 px-2 py-0.5 text-xs text-zinc-300">
                  {score.verdict_label ?? verdictLabel(score.verdict)}
                </span>
              )}
              {score.summary && <p className="text-sm leading-relaxed text-zinc-300">{score.summary}</p>}
              <p className="mt-2 text-xs text-zinc-500">
                Разбор посчитан до появления заключения — нажмите «Обновить», чтобы узнать, каким
                прибором мы проходим и кто ещё проходит.
              </p>
            </div>
            <DimensionsDetails score={score} defaultOpen />
          </>
        )}
      </div>
      </>
      )}
    </MiraFrame>
  );
}
