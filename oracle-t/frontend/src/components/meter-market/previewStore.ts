/**
 * Открыть «Предпросмотр исправлений» откуда угодно (раздел 161): после ИИ-разметки, «Пересчитать разметку»,
 * из справочника. Окно одно — `ProposalPreviewHost` в `MarketTab`. `undefined` — окно закрыто, `null` — все
 * ожидающие предложения, число — предложения одного запуска.
 */

type Listener = () => void;

let current: number | null | undefined;
let version = 0;
const listeners = new Set<Listener>();
const changed = new Set<Listener>();

export const getPreviewRun = () => current;
export const getProposalsVersion = () => version;

export function openPreview(runId: number | null = null) {
  current = runId;
  listeners.forEach((l) => l());
}

export function closePreview() {
  current = undefined;
  listeners.forEach((l) => l());
}

export function subscribePreview(listener: Listener) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Решение принято — справочник и счётчики перечитываются. */
export function notifyProposalsChanged() {
  version += 1;
  changed.forEach((l) => l());
}

export function subscribeProposals(listener: Listener) {
  changed.add(listener);
  return () => {
    changed.delete(listener);
  };
}
