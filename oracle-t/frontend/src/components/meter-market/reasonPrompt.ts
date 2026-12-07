import { ApiError } from "../../api/client";

/**
 * Причина правки в «Рынке ПУ» — логика (раздел 160): виды причин, проверка, «спросить и повторить».
 * Окно и поля — `EditReason.tsx` (имя файла другое нарочно: на macOS регистр в путях не различается).
 */

export interface EditReasonValue {
  reason: string;
  reason_kind: string | null;
}

// Тот же список, что `meter_market_edits.REASON_KINDS` на сервере.
export const REASON_KINDS: { kind: string; label: string }[] = [
  { kind: "ai_wrong", label: "ИИ разметил неверно" },
  { kind: "rule_wrong", label: "Правило или расшифровка кода дали неверно" },
  { kind: "verifier", label: "Ошибка поверителя в обозначении" },
  { kind: "source", label: "Неверные исходные данные (описание типа, ГИСП, импорт)" },
  { kind: "clarify", label: "Уточнение — ошибки не было" },
  { kind: "own_fix", label: "Исправляю своё прежнее решение" },
  { kind: "other", label: "Другое" },
];
export const REASON_MIN_CHARS = 5;

export const reasonReady = (value: EditReasonValue) => value.reason.trim().length >= REASON_MIN_CHARS;

export function isReasonRequired(err: unknown): boolean {
  return err instanceof ApiError && err.status === 422 && /почему меняете/.test(err.message);
}

// ── Окно по запросу сервера ──────────────────────────────────────────────────────────────

export interface Pending {
  title: string;
  detail: string;
  resolve: (value: EditReasonValue | null) => void;
}

let pending: Pending | null = null;
export const getPending = () => pending;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((listener) => listener());

export function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function settle(value: EditReasonValue | null): void {
  pending?.resolve(value);
  pending = null;
  emit();
}

function askReason(title: string, detail: string): Promise<EditReasonValue | null> {
  return new Promise((resolve) => {
    pending?.resolve(null);
    pending = { title, detail, resolve };
    emit();
  });
}

/**
 * Выполнить правку; если сервер требует причину — спросить её и повторить. `null` — пользователь отменил окно
 * (правка не сохранена, сообщать об успехе не нужно).
 */
export async function withReason<T>(title: string, call: (reason?: EditReasonValue) => Promise<T>): Promise<T | null> {
  try {
    return await call(undefined);
  } catch (err) {
    if (!isReasonRequired(err)) throw err;
    const reason = await askReason(title, (err as ApiError).message);
    if (!reason) return null;
    return await call(reason);
  }
}

/** Параметры причины для DELETE (тело у DELETE не передаём). */
export function reasonQuery(reason?: EditReasonValue): string {
  if (!reason) return "";
  const params = new URLSearchParams({ reason: reason.reason });
  if (reason.reason_kind) params.set("reason_kind", reason.reason_kind);
  return `?${params.toString()}`;
}

