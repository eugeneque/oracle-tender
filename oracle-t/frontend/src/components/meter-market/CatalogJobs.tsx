import { ChevronDown, ChevronUp, X } from "lucide-react";
import { useState } from "react";

import type { MarketCatalogJob } from "../../api/types";

function errors(job: MarketCatalogJob): string[] {
  return Array.isArray(job.result?.errors) ? (job.result?.errors as unknown[]).map(String) : [];
}

function errorCount(job: MarketCatalogJob): number {
  return typeof job.result?.errors_total === "number" ? Number(job.result?.errors_total) : errors(job).length;
}

function summary(job: MarketCatalogJob): string {
  const result = job.result ?? {};
  if (job.state === "running") return "выполняется";
  if (job.state === "error") return job.error ?? "Ошибка";
  const parts = [
    ["типов", result.types],
    ["предложений на проверку", result.proposals],
    ["без описания", result.without_description],
    ["ошибок", result.failed],
  ].filter(([, value]) => typeof value === "number").map(([label, value]) => `${label} ${String(value)}`);
  if (!parts.length) {
    const fallback = [
      ["скриптом", result.script],
      ["сопоставлено", result.mapped],
      ["новых", result.created],
      ["найдено", result.found],
    ].filter(([, value]) => typeof value === "number").map(([label, value]) => `${label} ${String(value)}`);
    parts.push(...fallback);
  }
  return `готово${parts.length ? `: ${parts.join(" · ")}` : ""}`;
}

function duration(seconds: number): string {
  const rounded = Math.max(0, Math.round(seconds));
  if (rounded < 60) return `${rounded} сек`;
  const minutes = Math.floor(rounded / 60);
  if (minutes < 60) return `${minutes} мин`;
  return `${Math.floor(minutes / 60)} ч ${minutes % 60} мин`;
}

function Progress({ job }: { job: MarketCatalogJob }) {
  const progress = job.progress;
  if (!progress) return <div className="text-zinc-400">Подготовка…</div>;
  const total = progress.total;
  const percent = total && total > 0 ? Math.min(100, Math.round((progress.current / total) * 100)) : 0;
  const elapsed = job.started_at ? Math.max(0, (Date.now() - new Date(job.started_at).getTime()) / 1000) : 0;
  const remaining = total === null ? null : Math.max(0, total - progress.current);
  const estimate = remaining && progress.current > 0 ? (elapsed / progress.current) * remaining : null;
  return (
    <div className="mt-2">
      <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
        <div className="h-full rounded-full bg-indigo-400 transition-all" style={{ width: `${percent}%` }} />
      </div>
      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-zinc-400">
        <span>Обработано {progress.current}{total === null ? "" : ` из ${total}`}</span>
        {remaining !== null && <span>Осталось {remaining}</span>}
        <span>{estimate === null ? "Время уточняется после первого типа" : `Осталось примерно ${duration(estimate)}`}</span>
        {progress.mit_number && <span className="font-mono">{progress.mit_number}</span>}
        <span>Ошибок {progress.failed}</span>
      </div>
    </div>
  );
}

export function CatalogJobs({ jobs, onCancel }: { jobs: MarketCatalogJob[]; onCancel?: (key: string) => void }) {
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  return (
    <>
      {jobs.slice(-3).filter((job) => !dismissed.has(job.key)).map((job) => {
        const jobErrors = errors(job);
        const isExpanded = expanded.has(job.key);
        return (
          <div key={job.key} className={`rounded-lg border px-3 py-2 text-xs ${job.state === "error" ? "border-red-500/20 bg-red-500/10 text-red-300" : job.state === "done" ? "border-emerald-500/15 bg-emerald-500/[0.07] text-emerald-300" : "border-indigo-500/20 bg-indigo-500/10 text-indigo-200"}`}>
            <div className="flex items-center gap-3">
              <span className="min-w-0 flex-1 truncate" title={`${job.label}: ${summary(job)}`}>{job.label}: {summary(job)}</span>
              {job.state === "running" && onCancel && <button type="button" className="shrink-0 text-red-300 hover:text-red-200" onClick={() => onCancel(job.key)}>Остановить</button>}
              {job.state !== "running" && <button type="button" className="shrink-0 rounded p-0.5 text-zinc-500 hover:bg-white/10 hover:text-zinc-200" aria-label="Закрыть результат задачи" onClick={() => setDismissed((current) => new Set(current).add(job.key))}><X size={14} /></button>}
            </div>
            {job.state === "running" ? <Progress job={job} /> : jobErrors.length > 0 && (
              <div className="mt-1">
                <button type="button" className="inline-flex items-center gap-1 text-[11px] text-zinc-400 hover:text-zinc-200" onClick={() => setExpanded((current) => {
                  const next = new Set(current);
                  if (next.has(job.key)) next.delete(job.key); else next.add(job.key);
                  return next;
                })}>
                  {isExpanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
                  Подробности ({errorCount(job)})
                </button>
                {isExpanded && <div className="mt-1 max-h-32 space-y-1 overflow-y-auto pr-2 text-[11px] text-zinc-400">{jobErrors.map((error, index) => <div key={`${job.key}-${index}`}>{error}</div>)}</div>}
              </div>
            )}
          </div>
        );
      })}
    </>
  );
}
