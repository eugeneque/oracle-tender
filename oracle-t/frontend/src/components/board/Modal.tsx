import { X } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Dialog, Heading, Modal as AriaModal, ModalOverlay } from "react-aria-components";

import { cx } from "./cx";

/**
 * Модальное окно BoardUI (Modal): центрированная панель над затемнённой страницей на react-aria —
 * фокус заперт внутри и возвращается к кнопке, страница не прокручивается, Esc и щелчок по фону
 * закрывают. Появление как в оригинале: фон темнеет за 300 мс, панель проявляется из 0.85 и лёгкого
 * размытия по кривой iOS; при `prefers-reduced-motion` — только прозрачность.
 *
 * Управляется снаружи: `isOpen` + `onOpenChange`. Шапка, тело (прокручивается само) и подвал —
 * `ModalHeader`, `ModalBody`, `ModalFooter`.
 */

export type ModalSize = "sm" | "md" | "lg" | "xl" | "2xl" | "full" | "screen";

const SIZE: Record<ModalSize, string> = {
  sm: "max-w-[400px]",
  md: "max-w-[480px]",
  lg: "max-w-[640px]",
  xl: "max-w-[800px]",
  "2xl": "max-w-[1040px]",
  full: "max-w-[1280px]",
  // Рабочее окно поверх раздела (предпросмотр исправлений): почти весь экран, а не колонка 1280 px (08.12.2026).
  screen: "max-w-[1760px]",
};

export function Modal({
  isOpen,
  onOpenChange,
  size = "md",
  isDismissable = true,
  label,
  className,
  children,
}: {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  size?: ModalSize;
  /** Щелчок по фону закрывает окно. Выключать, когда в окне несохранённый ввод. */
  isDismissable?: boolean;
  /** Имя окна для чтения с экрана, если в нём нет `ModalHeader`. */
  label?: string;
  className?: string;
  children: ReactNode | ((close: () => void) => ReactNode);
}) {
  return (
    <ModalOverlay
      isOpen={isOpen}
      onOpenChange={onOpenChange}
      isDismissable={isDismissable}
      className={cx(
        "group/modal fixed inset-0 z-[70] flex items-center justify-center p-4 sm:p-6",
        "bg-scrim/60 transition-opacity duration-300 ease-out data-[entering]:opacity-0 data-[exiting]:opacity-0",
      )}
    >
      <AriaModal
        className={cx(
          "relative flex max-h-full w-full flex-col outline-none",
          "transform-gpu transition-[opacity,transform,filter] duration-300 ease-[cubic-bezier(0.32,0.72,0,1)]",
          "data-[entering]:opacity-0 data-[exiting]:opacity-0",
          "motion-safe:data-[entering]:scale-[0.85] motion-safe:data-[entering]:blur-[4px]",
          "motion-safe:data-[exiting]:scale-[0.85] motion-safe:data-[exiting]:blur-[4px]",
          SIZE[size],
        )}
      >
        <Dialog
          aria-label={label}
          className={cx(
            "flex min-h-0 flex-col gap-2 overflow-clip rounded-3xl border border-white/10 bg-zinc-900 py-4 shadow-2xl outline-none",
            className,
          )}
        >
          {({ close }) => (typeof children === "function" ? children(close) : children)}
        </Dialog>
      </AriaModal>
    </ModalOverlay>
  );
}

export function ModalHeader({
  title,
  description,
  icon: Icon,
  tone = "default",
  onClose,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  icon?: LucideIcon;
  tone?: "default" | "danger";
  onClose?: () => void;
  /** Под описанием: вкладки, шаги, сводка. */
  children?: ReactNode;
}) {
  return (
    <div className="flex shrink-0 items-start gap-3 px-5">
      {Icon && (
        <span
          className={cx(
            "flex h-9 w-9 shrink-0 items-center justify-center rounded-full",
            tone === "danger" ? "bg-red-500/15 text-red-300" : "bg-white/[0.06] text-zinc-300",
          )}
        >
          <Icon size={17} aria-hidden />
        </span>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <Heading slot="title" className="py-1 text-[15px] font-semibold text-white">
          {title}
        </Heading>
        {description && <div className="text-sm text-zinc-400">{description}</div>}
        {children}
      </div>
      {onClose && (
        <button
          type="button"
          onClick={onClose}
          aria-label="Закрыть"
          className="-mr-1 mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-zinc-500 transition-colors hover:bg-white/[0.06] hover:text-zinc-200"
        >
          <X size={16} />
        </button>
      )}
    </div>
  );
}

export function ModalBody({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div className={cx("min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-1 text-sm text-zinc-300", className)}>{children}</div>
  );
}

export function ModalFooter({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div
      className={cx(
        "mt-2 flex shrink-0 flex-col-reverse gap-2 border-t border-white/[0.06] px-5 pt-4 sm:flex-row sm:items-center sm:justify-end",
        className,
      )}
    >
      {children}
    </div>
  );
}
