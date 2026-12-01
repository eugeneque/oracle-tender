import { useEffect, useSyncExternalStore } from "react";

import { api } from "../../api/client";
import type { SystemUpdatePulse } from "../../api/types";

/**
 * Состояние обновления Sova для каркаса (01.12.2026): блок с кругом в шапке, пока
 * устанавливается новая версия (видят все), и точка у «Обновления» в меню, когда на GitHub
 * есть новая версия (видит администратор). Один опрос на всё приложение — общий модульный
 * стор, на который подписываются шапка и меню.
 *
 * Во время установки backend перезапускается, и опрос получает ошибки сети: это не «всё
 * сломалось», а ожидаемая пауза — блок остаётся на месте с подписью «Sova перезапускается».
 */

const IDLE_POLL_MS = 60_000;
const ACTIVE_POLL_MS = 3_000;

export interface UpdatePulseSnapshot {
  pulse: SystemUpdatePulse | null;
  /** API не отвечает, пока идёт установка (перезапуск backend). */
  offline: boolean;
  /** Установку застали в этой вкладке — только тогда показываем её итог. */
  witnessed: boolean;
  /** Итог показан и закрыт пользователем. */
  dismissed: boolean;
}

let snapshot: UpdatePulseSnapshot = { pulse: null, offline: false, witnessed: false, dismissed: false };
const listeners = new Set<() => void>();
let timer: number | null = null;
let subscribers = 0;

function emit(next: Partial<UpdatePulseSnapshot>) {
  snapshot = { ...snapshot, ...next };
  listeners.forEach((listener) => listener());
}

export function isUpdateActive(pulse: SystemUpdatePulse | null): boolean {
  return pulse?.state === "queued" || pulse?.state === "running";
}

function schedule() {
  if (timer !== null) window.clearTimeout(timer);
  if (subscribers === 0) return;
  const busy = isUpdateActive(snapshot.pulse) || snapshot.offline;
  timer = window.setTimeout(() => void refreshUpdatePulse(), busy ? ACTIVE_POLL_MS : IDLE_POLL_MS);
}

/** Перечитать сейчас — например, сразу после нажатия «Установить» на странице обновления. */
export async function refreshUpdatePulse(): Promise<void> {
  try {
    const pulse = await api.get<SystemUpdatePulse>("/system/update/pulse");
    const active = isUpdateActive(pulse);
    emit({
      pulse,
      offline: false,
      witnessed: snapshot.witnessed || active,
      // новая установка снова показывает блок, даже если прошлый итог закрыли
      dismissed: active ? false : snapshot.dismissed,
    });
  } catch {
    // Ошибка вне установки — просто ждём следующего опроса, ничего не показывая.
    if (isUpdateActive(snapshot.pulse) || snapshot.offline) emit({ offline: true });
  } finally {
    schedule();
  }
}

export function dismissUpdateResult() {
  emit({ dismissed: true });
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Подписка на состояние. `watch` — компонент, который держит опрос (каркас приложения). */
export function useUpdatePulse(watch = false): UpdatePulseSnapshot {
  useEffect(() => {
    if (!watch) return;
    subscribers += 1;
    if (subscribers === 1) void refreshUpdatePulse();
    return () => {
      subscribers -= 1;
      if (subscribers === 0 && timer !== null) {
        window.clearTimeout(timer);
        timer = null;
      }
    };
  }, [watch]);
  return useSyncExternalStore(subscribe, () => snapshot);
}
