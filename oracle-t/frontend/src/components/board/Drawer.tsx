import { X } from "lucide-react";
import type { ReactNode } from "react";
import { Dialog, Heading, Modal as AriaModal, ModalOverlay } from "react-aria-components";

import { cx } from "./cx";

/**
 * Боковая панель BoardUI (Drawer) на react-aria: выезжает справа, страница под ней видна сквозь лёгкое
 * затемнение. Для «таблица → карточка строки»: таблица остаётся перед глазами, правка — в панели, а не
 * раскрытой строкой посреди таблицы (раздел 163). Шапка и подвал закреплены, прокручивается только тело.
 *
 * Ширины как в оригинале: sm 320, md 400, lg 600 px; ml 760 px — для панели с разделами слева; xl 880 px — для справочника кодов, где рядом код,
 * значение и таблица проверки обозначений. На телефоне — во всю ширину.
 */

export type DrawerSize = "sm" | "md" | "lg" | "ml" | "xl";

const SIZE: Record<DrawerSize, string> = {
  sm: "sm:max-w-[320px]",
  md: "sm:max-w-[400px]",
  lg: "sm:max-w-[600px]",
  // Две колонки — разделы слева, настройки справа (фильтры «Тендеров», 09.12.2026).
  ml: "sm:max-w-[760px]",
  xl: "sm:max-w-[880px]",
};

export function Drawer({
  isOpen,
  onOpenChange,
  size = "lg",
  isDismissable = true,
  label,
  children,
}: {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  size?: DrawerSize;
  /** Щелчок по фону закрывает панель. Выключать, когда в панели несохранённый ввод. */
  isDismissable?: boolean;
  label?: string;
  children: ReactNode | ((close: () => void) => ReactNode);
}) {
  return (
    <ModalOverlay
      isOpen={isOpen}
      onOpenChange={onOpenChange}
      isDismissable={isDismissable}
      className="fixed inset-0 z-[60] bg-scrim/40 transition-opacity duration-300 ease-out data-[entering]:opacity-0 data-[exiting]:opacity-0"
    >
      <AriaModal
        className={cx(
          "fixed inset-y-0 right-0 flex w-full outline-none",
          "transform-gpu transition-transform duration-300 ease-[cubic-bezier(0.32,0.72,0,1)]",
          "data-[entering]:translate-x-full data-[exiting]:translate-x-full",
          SIZE[size],
        )}
      >
        <Dialog
          aria-label={label}
          className="flex h-full w-full flex-col border-l border-white/10 bg-zinc-900 shadow-2xl outline-none"
        >
          {({ close }) => (typeof children === "function" ? children(close) : children)}
        </Dialog>
      </AriaModal>
    </ModalOverlay>
  );
}

export function DrawerHeader({
  title,
  description,
  onClose,
  leading,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  onClose?: () => void;
  /** Слева от заголовка: «назад» из режима правки. */
  leading?: ReactNode;
  /** Под заголовком: метки статуса. */
  children?: ReactNode;
}) {
  return (
    <div className="flex shrink-0 items-start gap-2 border-b border-white/[0.06] px-5 pb-4 pt-5">
      {leading}
      <div className="min-w-0 flex-1">
        <Heading slot="title" className="break-words text-base font-semibold leading-snug text-white">
          {title}
        </Heading>
        {description && <div className="mt-0.5 text-[13px] text-zinc-400">{description}</div>}
        {children && <div className="mt-2 flex flex-wrap items-center gap-1.5">{children}</div>}
      </div>
      {onClose && (
        <button
          type="button"
          onClick={onClose}
          aria-label="Закрыть"
          className="-mr-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-zinc-500 transition-colors hover:bg-white/[0.06] hover:text-zinc-200"
        >
          <X size={16} />
        </button>
      )}
    </div>
  );
}

export function DrawerBody({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={cx("min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4 text-sm text-zinc-300", className)}>{children}</div>;
}

export function DrawerFooter({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div className={cx("flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-white/[0.06] px-5 py-3", className)}>{children}</div>
  );
}

/** Раздел панели: мелкий заголовок и содержимое. */
export function DrawerSection({ title, action, children }: { title: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="mb-6 last:mb-0">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="text-xs font-medium text-zinc-500">{title}</h3>
        {action}
      </div>
      {children}
    </section>
  );
}
