/** Форматирование чисел вкладки «Рынок ПУ». */

export const fmt = (value: number) => new Intl.NumberFormat("ru-RU").format(Math.round(value));

export function fmtShare(value: number): string {
  return `${value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} %`;
}

/** «2026-12-17» → «17.12.2026». */
export function fmtDay(iso: string): string {
  const [year, month, day] = iso.slice(0, 10).split("-");
  return `${day}.${month}.${year}`;
}

export function quarterLabel(key: string): string {
  const [year, quarter] = key.split("-");
  return `${quarter} кв. ${year}`;
}

/**
 * Длинные списки «Аналитики» — по 50 строк на страницу (решение пользователя 07.12.2026, раздел 163).
 * Очереди после решения перезагружаются и укорачиваются: номер страницы прижимаем к последней, чтобы
 * не остаться на пустой странице за концом списка.
 */
export const PAGE_SIZE = 50;

export function clampPage(page: number, total: number): number {
  return Math.max(0, Math.min(page, Math.ceil(total / PAGE_SIZE) - 1));
}

export function pageSlice<T>(items: T[], page: number): T[] {
  const start = clampPage(page, items.length) * PAGE_SIZE;
  return items.slice(start, start + PAGE_SIZE);
}
