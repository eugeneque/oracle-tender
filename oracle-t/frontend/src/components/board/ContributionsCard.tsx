import { useMemo, useState } from "react";

import { useCountUp } from "@/hooks/use-count-up";
import { Chip } from "./Chip";
import { Skeleton } from "./Skeleton";
import { cx } from "./cx";
import type { HeatmapDelta } from "./HeatmapCard";

/**
 * Карточка активности BoardUI (Contributions Card, 10.12.2026, раздел 181): итог с дельтой, четыре
 * показателя плитками и сетка дней (недели столбцами, пн…вс строками) с переключателем периода.
 * У BoardUI компонент — в платной версии (Pro), исходников нет; собран по их превью, а ступени цвета
 * (`.contribution-cell[data-tier]`) и появление ячеек (`animate-cell-pop`) — их же CSS из открытого
 * репозитория (`index.css`). Наведение на день — его дата и число в заголовке.
 */

export interface ContributionStat {
  label: string;
  value: string;
}

const PERIODS = [
  { id: "quarter", label: "3 мес", caption: "за 3 месяца", weeks: 13 },
  { id: "half", label: "6 мес", caption: "за полгода", weeks: 26 },
  { id: "year", label: "Год", caption: "за год", weeks: 53 },
] as const;
type PeriodId = (typeof PERIODS)[number]["id"];

const MONTHS = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
const WEEKDAYS = ["Пн", "", "Ср", "", "Пт", "", ""];

const parse = (iso: string) => new Date(`${iso}T00:00:00`);
const dayTitle = (iso: string) =>
  parse(iso).toLocaleDateString("ru-RU", { weekday: "short", day: "numeric", month: "long" });

/** Ступень 0…5 — доля от самого активного дня периода. */
const tier = (count: number, max: number) => (count <= 0 ? 0 : Math.min(5, Math.max(1, Math.ceil((count / max) * 5))));

export function ContributionsCard({
  title,
  delta,
  stats,
  days,
  activityLabel = "Активность",
  className,
  loading = false,
}: {
  /** Данные едут: число, плитки и сетка — заглушками Skeleton BoardUI. */
  loading?: boolean;
  /** Начало заголовка: «Действий» → «Действий за год». */
  title: string;
  delta?: HeatmapDelta | null;
  stats: ContributionStat[];
  /** Дни подряд с понедельника; последний — сегодня. */
  days: { date: string; count: number }[];
  activityLabel?: string;
  className?: string;
}) {
  const [period, setPeriod] = useState<PeriodId>("year");
  const [hover, setHover] = useState<number | null>(null);
  const current = PERIODS.find((item) => item.id === period)!;
  const weeks = current.weeks;

  const visible = useMemo(() => days.slice(Math.max(0, days.length - (days.length % 7 || 7) - (weeks - 1) * 7)), [days, weeks]);
  const max = Math.max(1, ...visible.map((day) => day.count));
  const columns = Math.ceil(visible.length / 7);
  const periodTotal = visible.reduce((sum, day) => sum + day.count, 0);

  // Подпись месяца — над первой неделей, где он начинается.
  const monthLabels = useMemo(() => {
    const labels: { column: number; label: string }[] = [];
    let previous = -1;
    for (let column = 0; column < columns; column++) {
      const day = visible[column * 7];
      if (!day) continue;
      const month = parse(day.date).getMonth();
      if (month !== previous) {
        // У края подпись не помещается — обрезанное «де» хуже, чем никакого.
        const fits = column < columns - 2 && (column > 0 || parse(day.date).getDate() <= 7);
        if (fits) labels.push({ column, label: MONTHS[month] });
        previous = month;
      }
    }
    return labels;
  }, [visible, columns]);

  const hovered = hover !== null ? visible[hover] : null;
  const display = useCountUp(hovered ? hovered.count : periodTotal);

  return (
    <section className={cx("flex min-w-0 flex-col gap-4 rounded-2xl border border-white/[0.08] bg-zinc-900/60 px-5 pb-4 pt-4", className)}>
      <div className="flex min-w-0 flex-col gap-0.5">
        <p className="truncate text-[13px] text-zinc-400">
          {hovered ? dayTitle(hovered.date) : `${title} ${current.caption}`}
        </p>
        <div className="flex items-center gap-2">
          {loading ? (
            <Skeleton shape="text" className="my-1 h-6 w-16" />
          ) : (
            <p key={hover ?? period} className="animate-number-fade text-2xl font-semibold tabular-nums tracking-tight text-white">
              {display.toLocaleString("ru-RU")}
            </p>
          )}
          {!hovered && delta && <Chip color={delta.color}>{delta.label}</Chip>}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 xl:grid-cols-4">
        {stats.map((stat) => (
          <div key={stat.label} className="min-w-0 rounded-xl bg-white/[0.04] px-3 py-2.5">
            {loading ? (
              <Skeleton shape="text" className="my-[5px] h-3.5 w-14" />
            ) : (
              <div className="truncate text-[15px] font-medium tabular-nums text-zinc-100">{stat.value}</div>
            )}
            <div className="truncate text-xs text-zinc-500">{stat.label}</div>
          </div>
        ))}
      </div>

      <div className="flex items-center justify-between gap-3">
        <span className="text-[13px] text-zinc-400">{activityLabel}</span>
        <div className="flex items-center gap-3" role="radiogroup" aria-label="Период">
          {PERIODS.map((item) => (
            <button
              key={item.id}
              type="button"
              role="radio"
              aria-checked={period === item.id}
              onClick={() => setPeriod(item.id)}
              className={cx(
                "text-[13px] font-medium transition-colors",
                period === item.id ? "text-zinc-100" : "text-zinc-500 hover:text-zinc-300",
              )}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      <div className={cx("relative overflow-x-auto", loading && "min-h-[120px]")} onMouseLeave={() => setHover(null)} aria-busy={loading || undefined}>
        {loading && <Skeleton className="absolute left-6 right-0 top-0 h-[102px] rounded-[6px]" />}
        <div
          className="contributions-grid grid min-w-[520px] gap-[3px]"
          data-accent="blue"
          style={{ gridTemplateColumns: `1.5rem repeat(${columns}, minmax(0, 1fr))`, gridTemplateRows: "repeat(7, auto)", gridAutoFlow: "column" }}
        >
          {WEEKDAYS.map((label, row) => (
            <span key={row} className="flex items-center text-[10px] leading-none text-zinc-500" style={{ gridColumn: 1, gridRow: row + 1 }}>
              {label}
            </span>
          ))}
          {visible.map((day, index) => (
            <span
              key={`${period}-${day.date}`}
              data-tier={tier(day.count, max)}
              onMouseEnter={() => setHover(index)}
              className={cx(
                "contribution-cell animate-cell-pop h-3 rounded-[3px]",
                hover === index && "outline outline-1 outline-offset-1 outline-zinc-400",
              )}
              style={{ gridColumn: Math.floor(index / 7) + 2, gridRow: (index % 7) + 1, animationDelay: `${((index * 37) % 29) * 14}ms` }}
              aria-label={`${dayTitle(day.date)}: ${day.count}`}
            />
          ))}
        </div>
        <div className="mt-1.5 grid min-w-[520px] gap-[3px]" style={{ gridTemplateColumns: `1.5rem repeat(${columns}, minmax(0, 1fr))` }}>
          {monthLabels.map((item) => (
            <span key={item.column} className="whitespace-nowrap text-[10px] text-zinc-500" style={{ gridColumn: item.column + 2, gridRow: 1 }}>
              {item.label}
            </span>
          ))}
        </div>
      </div>
    </section>
  );
}
