import { AlertTriangle, CheckCircle2, X, XCircle } from "lucide-react";
import { useEffect, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";

import { Button } from "./Button";
import { cx } from "./cx";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "./Modal";

/**
 * Обратная связь BoardUI: всплывающие сообщения (Toast) и окно подтверждения (Alert Dialog).
 *
 * `toast()` — из любого места, без пропсов через три компонента: результат действия появляется в углу и
 * уходит сам, а не висит баннером над таблицей и не сдвигает её. `confirmAction()` — вместо
 * `window.confirm`: свой стиль, понятные кнопки, Esc отменяет (раздел 163). Хосты — `<FeedbackHost />`.
 */

// ── Toast ─────────────────────────────────────────────────────────────────────────────

export type ToastTone = "success" | "error" | "info";
interface ToastItem {
  id: number;
  tone: ToastTone;
  text: ReactNode;
}

let toasts: ToastItem[] = [];
let nextId = 1;
const toastListeners = new Set<() => void>();
const emitToasts = () => toastListeners.forEach((listener) => listener());

export function toast(text: ReactNode, tone: ToastTone = "success"): void {
  const id = nextId++;
  toasts = [...toasts.slice(-3), { id, tone, text }];
  emitToasts();
  // Ошибку держим дольше: её надо успеть прочитать.
  window.setTimeout(() => dismissToast(id), tone === "error" ? 9000 : 4500);
}

function dismissToast(id: number): void {
  toasts = toasts.filter((item) => item.id !== id);
  emitToasts();
}

const subscribeToasts = (listener: () => void) => {
  toastListeners.add(listener);
  return () => {
    toastListeners.delete(listener);
  };
};

// ── Confirm ───────────────────────────────────────────────────────────────────────────

export interface ConfirmOptions {
  title: string;
  description?: ReactNode;
  confirmLabel: string;
  tone?: "default" | "danger";
}

let confirmState: (ConfirmOptions & { resolve: (ok: boolean) => void }) | null = null;
const confirmListeners = new Set<() => void>();
const emitConfirm = () => confirmListeners.forEach((listener) => listener());

export function confirmAction(options: ConfirmOptions): Promise<boolean> {
  return new Promise((resolve) => {
    confirmState?.resolve(false);
    confirmState = { ...options, resolve };
    emitConfirm();
  });
}

function settleConfirm(ok: boolean): void {
  confirmState?.resolve(ok);
  confirmState = null;
  emitConfirm();
}

const subscribeConfirm = (listener: () => void) => {
  confirmListeners.add(listener);
  return () => {
    confirmListeners.delete(listener);
  };
};

// ── Host ──────────────────────────────────────────────────────────────────────────────

const ICON = { success: CheckCircle2, error: XCircle, info: AlertTriangle } as const;
const TONE = { success: "text-emerald-300", error: "text-red-300", info: "text-indigo-300" } as const;

export function FeedbackHost() {
  const items = useSyncExternalStore(subscribeToasts, () => toasts);
  const confirm = useSyncExternalStore(subscribeConfirm, () => confirmState);
  // Окно держим смонтированным, пока идёт анимация закрытия, — текст не пропадает раньше окна.
  const [shown, setShown] = useState<ConfirmOptions | null>(null);
  useEffect(() => {
    if (confirm) setShown(confirm);
  }, [confirm]);

  return (
    <>
      <div className="pointer-events-none fixed left-1/2 top-4 z-[90] flex w-[min(420px,calc(100vw-2rem))] -translate-x-1/2 flex-col gap-2" aria-live="polite">
        {items.map((item) => {
          const Icon = ICON[item.tone];
          return (
            <div
              key={item.id}
              role={item.tone === "error" ? "alert" : "status"}
              className="pointer-events-auto flex items-start gap-2.5 rounded-xl border border-white/10 bg-zinc-800 px-3.5 py-3 text-[13px] text-zinc-100 shadow-2xl"
            >
              <Icon size={16} className={cx("mt-px shrink-0", TONE[item.tone])} aria-hidden />
              <div className="min-w-0 flex-1 break-words">{item.text}</div>
              <button type="button" onClick={() => dismissToast(item.id)} className="shrink-0 text-zinc-500 hover:text-zinc-200" aria-label="Скрыть">
                <X size={14} />
              </button>
            </div>
          );
        })}
      </div>
      <Modal isOpen={confirm !== null} onOpenChange={(open) => !open && settleConfirm(false)} size="sm">
        {shown && (
          <>
            <ModalHeader title={shown.title} icon={shown.tone === "danger" ? AlertTriangle : undefined} tone={shown.tone === "danger" ? "danger" : "default"} />
            {shown.description && <ModalBody className="text-zinc-400">{shown.description}</ModalBody>}
            <ModalFooter>
              <Button variant="ghost" onClick={() => settleConfirm(false)} autoFocus>
                Отмена
              </Button>
              <Button variant={shown.tone === "danger" ? "danger" : "primary"} onClick={() => settleConfirm(true)}>
                {shown.confirmLabel}
              </Button>
            </ModalFooter>
          </>
        )}
      </Modal>
    </>
  );
}
