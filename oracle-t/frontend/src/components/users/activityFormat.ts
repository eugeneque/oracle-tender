import type { HeatmapDelta } from "../board/HeatmapCard";

/** «+14 %» к предыдущему периоду; без базы для сравнения — без метки (честнее, чем «+∞»). */
export function percentDelta(current: number, previous: number, suffix: string): HeatmapDelta | null {
  if (previous <= 0) return null;
  const change = Math.round(((current - previous) / previous) * 100);
  return {
    label: `${change > 0 ? "+" : ""}${change} % ${suffix}`,
    color: change > 0 ? "green" : change < 0 ? "red" : "neutral",
  };
}

/** 1 234 567 → «1,2 млн»; 12 345 → «12,3 тыс.». */
export function compactNumber(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toLocaleString("ru-RU", { maximumFractionDigits: 1 })} млн`;
  if (value >= 10_000) return `${(value / 1_000).toLocaleString("ru-RU", { maximumFractionDigits: 1 })} тыс.`;
  return value.toLocaleString("ru-RU");
}

export const WEEKDAY_NAMES = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"];
