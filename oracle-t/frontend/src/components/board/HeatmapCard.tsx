import { useState } from "react";
import type { ReactNode } from "react";

import { useCountUp } from "@/hooks/use-count-up";
import { Chip } from "./Chip";
import { Skeleton } from "./Skeleton";
import { cx } from "./cx";

/**
 * Тепловая карта BoardUI (Heatmap Chart Card, 10.12.2026, раздел 181): матрица строк × столбцов, цвет —
 * доля от максимума по шкале акцента, «Меньше → Больше» внизу, заголовок связан с наведением: над ячейкой
 * вместо итога — её значение и подпись. Сам компонент у BoardUI — в платной версии (Pro), исходников нет;
 * собран по их превью и токенам (`--color-chart-neutral`, счётчик `useCountUp`, `animate-number-fade`).
 */

export interface HeatmapDelta {
  label: string;
  color: "green" | "red" | "neutral";
}

/** Цвет ячейки: пустая — дорожка графика, дальше — акцент Совы с непрозрачностью по доле от максимума. */
function heatColor(ratio: number): string {
  if (ratio <= 0) return "var(--color-chart-neutral)";
  const share = Math.round(18 + 82 * Math.min(1, ratio));
  return `color-mix(in oklab, var(--color-accent-500) ${share}%, var(--color-chart-neutral))`;
}

export function HeatmapLegend({ less = "Меньше", more = "Больше" }: { less?: string; more?: string }) {
  return (
    <div className="flex items-center gap-1.5 text-[11px] text-zinc-500">
      {less}
      {[0, 0.25, 0.5, 0.75, 1].map((ratio) => (
        <span key={ratio} className="h-2.5 w-2.5 rounded-[3px]" style={{ background: heatColor(ratio) }} aria-hidden />
      ))}
      {more}
    </div>
  );
}

export function HeatmapCard({
  title,
  total,
  delta,
  rows,
  columns,
  columnLabel,
  cells,
  cellLabel,
  action,
  footer,
  className,
  loading = false,
}: {
  /** Данные едут: число и сетка — заглушками Skeleton BoardUI, подписи осей — на месте. */
  loading?: boolean;
  title: string;
  total: number;
  delta?: HeatmapDelta | null;
  rows: string[];
  /** Подписи столбцов; пустая строка — без подписи. */
  columns: string[];
  /** Полная подпись столбца для заголовка при наведении. */
  columnLabel?: (column: number) => string;
  cells: number[][];
  cellLabel?: (row: number, column: number) => string;
  action?: ReactNode;
  footer?: ReactNode;
  className?: string;
}) {
  const [hover, setHover] = useState<[number, number] | null>(null);
  const max = Math.max(1, ...cells.flat());
  const value = hover ? cells[hover[0]][hover[1]] : total;
  const display = useCountUp(value);
  const label = hover
    ? (cellLabel?.(hover[0], hover[1]) ?? `${rows[hover[0]]}, ${columnLabel?.(hover[1]) ?? columns[hover[1]]}`)
    : title;

  return (
    <section className={cx("flex min-w-0 flex-col gap-4 rounded-2xl border border-white/[0.08] bg-zinc-900/60 px-5 pb-4 pt-4", className)}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-0.5">
          <p className="truncate text-[13px] text-zinc-400">{label}</p>
          <div className="flex items-center gap-2">
            {loading ? (
              <Skeleton shape="text" className="my-1 h-6 w-20" />
            ) : (
              <p key={hover ? hover.join(":") : "total"} className="animate-number-fade text-2xl font-semibold tabular-nums tracking-tight text-white">
                {display.toLocaleString("ru-RU")}
              </p>
            )}
            {!hover && delta && <Chip color={delta.color}>{delta.label}</Chip>}
          </div>
        </div>
        {action}
      </div>

      <div className="relative overflow-x-auto" onMouseLeave={() => setHover(null)} aria-busy={loading || undefined}>
        {/* Одна заглушка на всю сетку, а не по ячейке: полоса света BoardUI идёт от края каждого блока,
            и у 168 ячеек она бежала бы вразнобой. */}
        {loading && <Skeleton className="absolute bottom-[22px] left-[2.25rem] right-0 top-0 rounded-[6px]" />}
        <div
          className={cx("grid min-w-[560px] items-center gap-[3px]", loading && "[&_span[aria-label]]:invisible")}
          style={{ gridTemplateColumns: `2.25rem repeat(${columns.length}, minmax(0, 1fr))` }}
        >
          {rows.map((row, r) => (
            <div key={row} className="contents">
              <span className="pr-2 text-[11px] text-zinc-500">{row}</span>
              {cells[r].map((count, c) => (
                <span
                  key={c}
                  onMouseEnter={() => setHover([r, c])}
                  className={cx(
                    "h-5 rounded-[4px] transition-[outline-color] duration-150",
                    "outline outline-1 outline-offset-1 outline-transparent",
                    hover?.[0] === r && hover?.[1] === c && "outline-zinc-400",
                  )}
                  style={{ background: heatColor(count / max) }}
                  aria-label={`${row}, ${columnLabel?.(c) ?? columns[c]}: ${count}`}
                />
              ))}
            </div>
          ))}
          <span />
          {columns.map((column, c) => (
            <span key={c} className="pt-1 text-center text-[10px] tabular-nums text-zinc-500">
              {column}
            </span>
          ))}
        </div>
      </div>

      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0 text-[11px] text-zinc-500">{footer}</div>
        <HeatmapLegend />
      </div>
    </section>
  );
}
