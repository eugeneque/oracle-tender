import type { MarketCatalogJob } from "../../api/types";
import type { ChipColor } from "../board/Chip";

/** Разбор итога фоновой задачи справочника — для карточки задачи и всплывающего сообщения (08.12.2026). */

const STOPPED = "Остановлено пользователем";

export function jobErrors(job: MarketCatalogJob): string[] {
  return Array.isArray(job.result?.errors) ? (job.result?.errors as unknown[]).map(String) : [];
}

export function jobErrorCount(job: MarketCatalogJob): number {
  return typeof job.result?.errors_total === "number" ? Number(job.result?.errors_total) : jobErrors(job).length;
}

/** Итог задачи требует внимания (баннер, а не всплывающее сообщение): сбой или не размеченные пачки. */
export function jobNeedsAttention(job: MarketCatalogJob): boolean {
  if (job.state === "running") return false;
  if (job.state === "error") return job.error !== STOPPED;
  return jobErrorCount(job) > 0 || Number(job.result?.failed ?? 0) > 0;
}

export function jobSummary(job: MarketCatalogJob): string {
  const result = job.result ?? {};
  if (job.state === "running") return "выполняется";
  if (job.state === "error") return job.error ?? "Ошибка";
  const parts = [
    ["типов", result.types],
    ["предложений на проверку", result.proposals],
    ["без описания", result.without_description],
    ["не размечено пачек", result.failed],
  ]
    .filter(([, value]) => typeof value === "number" && (value as number) > 0)
    .map(([label, value]) => `${label} ${String(value)}`);
  if (!parts.length) {
    const fallback = [
      ["скриптом", result.script],
      ["сопоставлено", result.mapped],
      ["новых", result.created],
      ["найдено", result.found],
    ]
      .filter(([, value]) => typeof value === "number")
      .map(([label, value]) => `${label} ${String(value)}`);
    parts.push(...fallback);
  }
  return `готово${parts.length ? `: ${parts.join(" · ")}` : ""}`;
}

/** Статус запуска предпросмотра (`meter_market_markup_runs.state`) — подпись и цвет чипа BoardUI (08.12.2026). */
export const RUN_STATUS: Record<string, { label: string; color: ChipColor }> = {
  running: { label: "Идёт", color: "amber" },
  ready: { label: "Готово", color: "green" },
  failed: { label: "С ошибкой", color: "red" },
};
