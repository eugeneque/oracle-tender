import { AlertTriangle, GitCompareArrows, Loader2, XCircle } from "lucide-react";
import { useEffect, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";

import { api } from "../../api/client";
import type { MarketCatalogJob, MarketProposalRun } from "../../api/types";
import { Button } from "../board/Button";
import { InfoTip } from "../board/Field";
import { ProgressBar } from "../board/Progress";
import { Banner } from "../board/Surface";
import { cx } from "../board/cx";
import { fmt } from "./format";
import { jobErrorCount, jobErrors, jobSummary } from "./jobs";
import { getProposalsVersion, openPreview, subscribeProposals } from "./previewStore";

function duration(seconds: number): string {
  const rounded = Math.max(0, Math.round(seconds));
  if (rounded < 60) return "меньше минуты";
  const minutes = Math.round(rounded / 60);
  if (minutes < 60) return `${minutes} мин`;
  return `${Math.floor(minutes / 60)} ч ${minutes % 60} мин`;
}

function Stat({ label, children, tone, hint }: { label: string; children: ReactNode; tone?: "warn"; hint?: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="flex items-center gap-1 text-xs text-zinc-500">
        {label}
        {hint && <InfoTip label={label}>{hint}</InfoTip>}
      </dt>
      <dd className={cx("mt-0.5 truncate text-[13px] font-medium tabular-nums", tone === "warn" ? "text-amber-300" : "text-zinc-100")}>{children}</dd>
    </div>
  );
}

/**
 * Идущая задача — карточка BoardUI (08.12.2026): название и «Остановить», полоса `ProgressBar`, под ней
 * показатели с подписями. Раньше — 11-пиксельная строка «Обработано 1 из 4 · Осталось 3 · … · Ошибок 2»
 * в тонированном баннере вплотную к таблице, и счётчик стоял по десять минут на одном типе.
 */
function RunningJob({ job, onCancel }: { job: MarketCatalogJob; onCancel?: (key: string) => void }) {
  // Перерисовка раз в секунду: время «прошло/осталось» идёт и между опросами сервера.
  const [, tick] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => tick((n) => n + 1), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const progress = job.progress;
  const total = progress?.total ?? null;
  const done = progress?.current ?? 0;
  const inType = progress?.steps ? Math.min(1, (progress.step ?? 0) / progress.steps) : 0;
  const fraction = total && total > 0 ? Math.min(1, (done + inType) / total) : null;
  const elapsed = job.started_at ? Math.max(0, (Date.now() - new Date(job.started_at).getTime()) / 1000) : 0;
  // Оценка — по доле сделанного с учётом пачек внутри типа; до первой пачки её нет (типы разного размера).
  const estimate = fraction && fraction >= 0.02 ? (elapsed / fraction) * (1 - fraction) : null;
  const current = progress?.mit_number
    ? [progress.notation, progress.mit_number].filter(Boolean).join(" · ") + (progress.steps ? ` — готово пачек ${Math.min(progress.steps, progress.step ?? 0)} из ${progress.steps}` : "")
    : "подготовка…";
  const failed = progress?.failed ?? 0;
  return (
    <section className="rounded-2xl border border-white/[0.08] bg-zinc-900/60 px-5 py-4" aria-live="polite">
      <div className="flex items-start gap-3">
        <Loader2 size={16} className="mt-0.5 shrink-0 animate-spin text-indigo-300" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold text-zinc-100" title={job.label}>
            {job.label}
          </p>
          <p className="mt-0.5 truncate text-xs text-zinc-500" title={current}>
            Сейчас: {current}
          </p>
        </div>
        {onCancel && (
          <Button size="sm" variant="ghost" icon={XCircle} onClick={() => onCancel(job.key)}>
            Остановить
          </Button>
        )}
      </div>
      <ProgressBar className="mt-4" value={fraction} label={`${job.label}: ход выполнения`} />
      <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
        <Stat label="Типов готово">{total === null ? done : `${done} из ${total}`}</Stat>
        <Stat label="Выполнено">{fraction === null ? "—" : `${Math.floor(fraction * 100)} %`}</Stat>
        <Stat label="Осталось" hint="Оценка по уже сделанной доле. Типы разного размера: у МИРТЕК-32-РУ написаний в разы больше, чем у МИРТЕК-212-РУ.">
          {estimate === null ? `уточняется · прошло ${duration(elapsed)}` : `≈ ${duration(estimate)}`}
        </Stat>
        <Stat
          label="Не размечено пачек"
          tone={failed > 0 ? "warn" : undefined}
          hint="Пачка — 8 написаний в одном запросе к модели. Если модель трижды ответила не по схеме, написания пачки остаются как были, остальные размечаются дальше. Причина — «Логирование → Ошибки ИИ»."
        >
          {failed}
        </Stat>
      </dl>
      {job.run_id != null && <RunProposals runId={job.run_id} />}
    </section>
  );
}

/**
 * Предложения идущего запуска — те же числа, что в «Задачи → Предложения ИИ» (08.12.2026): раньше пока задача шла,
 * «127 ждут решения · 754 697 поверок» было видно только там. Предложения типа появляются, когда тип размечен
 * целиком (песочница, раздел 161), — `useCatalogJobs` сообщает об этом, и сводка перечитывается.
 */
function RunProposals({ runId }: { runId: number }) {
  const version = useSyncExternalStore(subscribeProposals, getProposalsVersion);
  const [run, setRun] = useState<MarketProposalRun | null | undefined>(undefined);
  useEffect(() => {
    let alive = true;
    api
      .get<{ runs: MarketProposalRun[] }>("/meter-market/proposals/summary")
      .then((r) => alive && setRun(r.runs.find((item) => item.id === runId) ?? null))
      .catch(() => alive && setRun(null));
    return () => {
      alive = false;
    };
  }, [runId, version]);
  if (run === undefined) return null;
  return (
    <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-white/[0.06] pt-3">
      {run && run.pending > 0 ? (
        <p className="text-[13px] text-zinc-400">
          Ждут решения: <span className="font-medium tabular-nums text-zinc-100">{fmt(run.pending)}</span> · затрагивают поверок:{" "}
          <span className="font-medium tabular-nums text-zinc-100">{fmt(run.weight)}</span>
        </p>
      ) : (
        <p className="text-[13px] text-zinc-500">Предложения появятся, когда будет размечен первый тип: каждый тип проверяется целиком.</p>
      )}
      {run && run.pending > 0 && (
        <Button size="sm" icon={GitCompareArrows} onClick={() => openPreview(runId)}>
          Посмотреть
        </Button>
      )}
    </div>
  );
}

/** Итог задачи со сбоями — баннер BoardUI с перечнем, закрывается крестиком. */
function FinishedJob({ job, onDismiss }: { job: MarketCatalogJob; onDismiss: (key: string) => void }) {
  const list = jobErrors(job);
  const more = jobErrorCount(job) - list.length;
  return (
    <Banner
      tone={job.state === "error" ? "error" : "warn"}
      icon={AlertTriangle}
      title={`${job.label}: ${jobSummary(job)}`}
      onDismiss={() => onDismiss(job.key)}
    >
      {list.length > 0 && (
        <ul className="max-h-32 list-disc space-y-0.5 overflow-y-auto pl-4 text-[13px]">
          {list.map((error, index) => (
            <li key={`${job.key}-${index}`}>{error}</li>
          ))}
          {more > 0 && <li>и ещё {more}</li>}
        </ul>
      )}
    </Banner>
  );
}

export function CatalogJobs({
  jobs,
  onCancel,
  onDismiss,
}: {
  jobs: MarketCatalogJob[];
  onCancel?: (key: string) => void;
  onDismiss: (key: string) => void;
}) {
  if (!jobs.length) return null;
  return (
    <div className="mb-4 space-y-3">
      {jobs.map((job) =>
        job.state === "running" ? <RunningJob key={job.key} job={job} onCancel={onCancel} /> : <FinishedJob key={job.key} job={job} onDismiss={onDismiss} />,
      )}
    </div>
  );
}
