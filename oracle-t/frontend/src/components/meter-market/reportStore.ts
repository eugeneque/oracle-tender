import { useSyncExternalStore } from "react";

/**
 * Версия данных отчёта «Рынок ПУ» (07.12.2026, раздел 163). Правка в детализации (интерфейс, ПП 890,
 * переразметка) меняет числа отчёта под панелью; раньше они обновлялись «при следующем открытии». Теперь
 * правка поднимает версию, а загрузчики экранов отчёта перечитывают данные.
 */
let version = 0;
const listeners = new Set<() => void>();

export function bumpReport(): void {
  version += 1;
  listeners.forEach((listener) => listener());
}

export function useReportVersion(): number {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    () => version,
  );
}
