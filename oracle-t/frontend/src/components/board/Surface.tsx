import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { cx } from "./cx";

/**
 * Поверхности BoardUI: карточка-секция, карточка показателя (Stat Cards), пустое состояние и баннер
 * (Notification). Плотность — как в оригинале: 20 px внутри карточки, заголовок секции — 14 px/medium.
 */

export function Card({
  title,
  description,
  actions,
  children,
  className,
  padded = true,
}: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  /** Без внутренних отступов — для таблицы во всю ширину карточки. */
  padded?: boolean;
}) {
  return (
    <section className={cx("rounded-2xl border border-white/[0.08] bg-zinc-900/60", className)}>
      {(title || actions) && (
        <header className="flex items-start justify-between gap-3 px-5 pb-3 pt-4">
          <div className="min-w-0">
            {title && <h3 className="text-sm font-semibold text-zinc-100">{title}</h3>}
            {description && <p className="mt-0.5 text-xs leading-relaxed text-zinc-500">{description}</p>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={cx(padded && "px-5 pb-5", !title && !actions && padded && "pt-5")}>{children}</div>
    </section>
  );
}

export function StatCard({
  label,
  value,
  hint,
  tone = "default",
  onClick,
  compact = false,
}: {
  label: ReactNode;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "default" | "good" | "bad" | "muted" | "warn";
  onClick?: () => void;
  /** Плотнее (xl, отступ 12 px) — для узких мест вроде виджета в центре уведомлений. */
  compact?: boolean;
}) {
  const valueTone = {
    default: "text-white",
    good: "text-emerald-300",
    bad: "text-red-300",
    muted: "text-zinc-400",
    warn: "text-amber-300",
  }[tone];
  const body = (
    <>
      <span className="text-xs text-zinc-500">{label}</span>
      <span className={cx("mt-1 truncate font-semibold tabular-nums tracking-tight", compact ? "text-xl" : "text-2xl", valueTone)}>
        {value}
      </span>
      {hint && <span className="mt-0.5 text-xs text-zinc-500">{hint}</span>}
    </>
  );
  const base = cx(
    "flex min-w-0 flex-col rounded-2xl border border-white/[0.08] bg-zinc-900/60 text-left",
    compact ? "px-3 py-2.5" : "px-4 py-3.5",
  );
  return onClick ? (
    <button
      type="button"
      onClick={onClick}
      title="Детализация: из чего сложилось число"
      className={cx(base, "transition-colors hover:border-white/15 hover:bg-white/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400/70")}
    >
      {body}
    </button>
  ) : (
    <div className={base}>{body}</div>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
}: {
  icon?: LucideIcon;
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
      {Icon && (
        <span className="mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-white/[0.05] text-zinc-400">
          <Icon size={18} aria-hidden />
        </span>
      )}
      <p className="text-sm font-medium text-zinc-200">{title}</p>
      {description && <p className="mt-1 max-w-md text-sm text-zinc-500">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Banner({
  tone = "info",
  icon: Icon,
  title,
  children,
  action,
  onDismiss,
}: {
  tone?: "info" | "success" | "warn" | "error";
  icon?: LucideIcon;
  title?: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  onDismiss?: () => void;
}) {
  const tones = {
    info: "border-indigo-400/20 bg-indigo-500/[0.07] text-indigo-100",
    success: "border-emerald-400/20 bg-emerald-500/[0.07] text-emerald-200",
    warn: "border-amber-400/20 bg-amber-500/[0.07] text-amber-100",
    error: "border-red-400/20 bg-red-500/[0.08] text-red-200",
  }[tone];
  return (
    <div role={tone === "error" ? "alert" : "status"} className={cx("flex items-start gap-3 rounded-xl border px-4 py-3 text-sm", tones)}>
      {Icon && <Icon size={16} className="mt-0.5 shrink-0 opacity-80" aria-hidden />}
      <div className="min-w-0 flex-1">
        {title && <p className="font-medium">{title}</p>}
        {children && <div className={cx(title ? "mt-0.5 opacity-80" : "")}>{children}</div>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
      {onDismiss && (
        <button type="button" onClick={onDismiss} className="shrink-0 text-xs opacity-60 hover:opacity-100" aria-label="Скрыть">
          ✕
        </button>
      )}
    </div>
  );
}
