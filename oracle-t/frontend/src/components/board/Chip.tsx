import type { HTMLAttributes } from "react";

import { cx } from "./cx";

/**
 * Метка BoardUI (Chip): цветная пара «фон/текст» — статус, источник значения, дельта.
 * Цвета смысловые и работают в обеих темах (шкалы Совы зеркалятся в светлой).
 */

export type ChipColor = "neutral" | "blue" | "green" | "red" | "amber" | "purple";

const COLOR: Record<ChipColor, string> = {
  neutral: "bg-white/[0.06] text-zinc-300",
  blue: "bg-sky-500/15 text-sky-300",
  green: "bg-emerald-500/15 text-emerald-300",
  red: "bg-red-500/15 text-red-300",
  amber: "bg-amber-500/15 text-amber-300",
  purple: "bg-violet-500/15 text-violet-300",
};

export function Chip({
  color = "neutral",
  size = "md",
  className,
  ...props
}: HTMLAttributes<HTMLSpanElement> & { color?: ChipColor; size?: "sm" | "md" }) {
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-md font-medium",
        size === "sm" ? "px-1.5 py-px text-[11px]" : "px-1.5 py-0.5 text-xs",
        COLOR[color],
        className,
      )}
      {...props}
    />
  );
}

/** Точка статуса BoardUI (Status Dot) с подписью. */
export function StatusDot({ color = "neutral", children }: { color?: ChipColor; children?: React.ReactNode }) {
  const dot: Record<ChipColor, string> = {
    neutral: "bg-zinc-500",
    blue: "bg-sky-400",
    green: "bg-emerald-400",
    red: "bg-red-400",
    amber: "bg-amber-400",
    purple: "bg-violet-400",
  };
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-zinc-400">
      <span className={cx("h-1.5 w-1.5 shrink-0 rounded-full", dot[color])} aria-hidden />
      {children}
    </span>
  );
}
