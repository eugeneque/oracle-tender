import { Loader2 } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { forwardRef } from "react";
import type { ButtonHTMLAttributes, ReactNode } from "react";

import { cx } from "./cx";

/**
 * Кнопка BoardUI (Buttons, Figma 3656:13819): четыре вида и три размера, иконка рисуется самой кнопкой —
 * размер иконки нельзя перепутать. Размеры 1:1 с оригиналом: md 36 px, sm 32 px, xs 24 px.
 * `busy` — спиннер вместо иконки, кнопка не нажимается, но не тускнеет (подпись читается).
 */

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
export type ButtonSize = "md" | "sm" | "xs";

export interface ButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children"> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  icon?: LucideIcon;
  trailingIcon?: LucideIcon;
  iconOnly?: boolean;
  busy?: boolean;
  children?: ReactNode;
}

const SIZE: Record<ButtonSize, string> = {
  md: "h-9 rounded-[10px] px-3 text-sm gap-1.5",
  sm: "h-8 rounded-lg px-2.5 text-[13px] gap-1.5",
  xs: "h-6 rounded-md px-2 text-xs gap-1",
};
const ICON_ONLY: Record<ButtonSize, string> = { md: "w-9 px-0", sm: "w-8 px-0", xs: "w-6 px-0" };
const ICON: Record<ButtonSize, number> = { md: 16, sm: 15, xs: 13 };
const VARIANT: Record<ButtonVariant, string> = {
  primary: "bg-indigo-500 text-snow shadow-sm hover:bg-indigo-600 disabled:bg-white/[0.06] disabled:text-zinc-500 disabled:shadow-none",
  secondary:
    "border border-white/10 bg-white/[0.04] text-zinc-200 hover:bg-white/[0.08] hover:text-white disabled:text-zinc-600 disabled:hover:bg-white/[0.04]",
  ghost: "text-zinc-400 hover:bg-white/[0.06] hover:text-zinc-100 disabled:text-zinc-600 disabled:hover:bg-transparent",
  danger: "bg-red-500/90 text-snow hover:bg-red-500 disabled:bg-white/[0.06] disabled:text-zinc-500",
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", icon: Icon, trailingIcon: Trailing, iconOnly, busy, className, children, disabled, type, ...props },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type ?? "button"}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      className={cx(
        "inline-flex shrink-0 select-none items-center justify-center whitespace-nowrap font-medium transition-[background-color,color,transform] duration-150",
        "outline-none focus-visible:ring-2 focus-visible:ring-indigo-400/70 focus-visible:ring-offset-2 focus-visible:ring-offset-zinc-950",
        "active:scale-[0.98] disabled:cursor-not-allowed disabled:active:scale-100",
        SIZE[size],
        iconOnly && ICON_ONLY[size],
        VARIANT[variant],
        busy && "disabled:cursor-progress",
        className,
      )}
      {...props}
    >
      {busy ? <Loader2 size={ICON[size]} className="shrink-0 animate-spin" aria-hidden /> : Icon && <Icon size={ICON[size]} className="shrink-0" aria-hidden />}
      {!iconOnly && children}
      {Trailing && <Trailing size={ICON[size]} className="shrink-0 opacity-70" aria-hidden />}
    </button>
  );
});
