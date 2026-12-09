import { AlertTriangle } from "lucide-react";
import { useEffect, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";

import { Button } from "./Button";
import { Toaster, toast as boardToast } from "@/components/base/toast/toast";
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

/**
 * Сообщение — `toast` BoardUI 1:1 (`src/boardui`, раздел 179): карточка со значком статуса и полосой
 * обратного отсчёта, въезжает пружиной, при наведении отсчёт замирает, стопка — не больше трёх. Ошибку
 * держим дольше: её надо успеть прочитать.
 */
export function toast(text: ReactNode, tone: ToastTone = "success"): void {
  const duration = tone === "error" ? 9000 : 5000;
  if (tone === "error") boardToast.error(text, { duration });
  else if (tone === "info") boardToast.info(text, { duration });
  else boardToast.success(text, { duration });
}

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

export function FeedbackHost() {
  const confirm = useSyncExternalStore(subscribeConfirm, () => confirmState);
  // Окно держим смонтированным, пока идёт анимация закрытия, — текст не пропадает раньше окна.
  const [shown, setShown] = useState<ConfirmOptions | null>(null);
  useEffect(() => {
    if (confirm) setShown(confirm);
  }, [confirm]);

  return (
    <>
      <Toaster aria-label="Уведомления" closeLabel="Скрыть уведомление" />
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
