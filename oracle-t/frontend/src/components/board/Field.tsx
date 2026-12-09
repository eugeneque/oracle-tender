import { Check, ChevronDown, HelpCircle, Info } from "lucide-react";
import { forwardRef } from "react";
import type { InputHTMLAttributes, ReactNode } from "react";
import {
  Button as AriaButton,
  Checkbox as AriaCheckbox,
  ListBox,
  ListBoxItem,
  Popover,
  Select as AriaSelect,
  SelectValue,
  Tooltip,
  TooltipTrigger,
} from "react-aria-components";
import type { Key } from "react-aria-components";

import { cx } from "./cx";

/**
 * Поля формы BoardUI (Input, Select, Checkbox, Tooltip) — одна высота на всё: 36 px в формах, 32 px в
 * панели над таблицей (`size="sm"`). До 07.12.2026 в «Рынке ПУ» было 44 самодельных поля разной высоты
 * (раздел 163).
 */

export type FieldSize = "md" | "sm";

const CONTROL =
  "w-full min-w-0 border border-white/10 bg-white/[0.03] text-zinc-100 outline-none transition-colors placeholder:text-zinc-500 " +
  "hover:border-white/15 focus:border-indigo-400/60 disabled:cursor-not-allowed disabled:opacity-50";
const CONTROL_SIZE: Record<FieldSize, string> = {
  md: "h-9 rounded-[10px] px-3 text-sm",
  sm: "h-8 rounded-lg px-2.5 text-[13px]",
};

/** Подпись над полем и подсказка/ошибка под ним. */
export function Field({
  label,
  hint,
  error,
  className,
  children,
}: {
  label?: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <label className={cx("flex min-w-0 flex-col gap-1.5", className)}>
      {label && <span className="text-[13px] font-medium text-zinc-300">{label}</span>}
      {children}
      {error ? <span className="text-xs text-red-300">{error}</span> : hint && <span className="text-xs text-zinc-500">{hint}</span>}
    </label>
  );
}

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement> & { fieldSize?: FieldSize }>(function Input(
  { fieldSize = "md", className, ...props },
  ref,
) {
  return <input ref={ref} className={cx(CONTROL, CONTROL_SIZE[fieldSize], className)} {...props} />;
});

export interface SelectOption<T extends string> {
  id: T;
  label: ReactNode;
  /** Текст для поиска по первой букве и чтения с экрана, если `label` — не строка. */
  text?: string;
  hint?: ReactNode;
}

/** Выпадающий список BoardUI (Select): своя панель вместо системной — одинаково в обеих темах. */
export function Select<T extends string>({
  value,
  onChange,
  options,
  label,
  ariaLabel,
  placeholder = "Выберите",
  size = "md",
  className,
  isDisabled,
}: {
  value: T | null;
  onChange: (value: T) => void;
  options: SelectOption<T>[];
  label?: ReactNode;
  ariaLabel?: string;
  placeholder?: string;
  size?: FieldSize;
  className?: string;
  isDisabled?: boolean;
}) {
  return (
    <AriaSelect
      value={value as Key | null}
      onChange={(key) => key !== null && onChange(String(key) as T)}
      aria-label={label ? undefined : ariaLabel}
      placeholder={placeholder}
      isDisabled={isDisabled}
      className={cx("flex min-w-0 flex-col gap-1.5", className)}
    >
      {label && <span className="text-[13px] font-medium text-zinc-300">{label}</span>}
      <AriaButton className={cx(CONTROL, CONTROL_SIZE[size], "flex items-center justify-between gap-2 text-left data-[focus-visible]:border-indigo-400/60")}>
        <SelectValue className="truncate data-[placeholder]:text-zinc-500" />
        <ChevronDown size={14} className="shrink-0 text-zinc-500" aria-hidden />
      </AriaButton>
      <Popover
        offset={4}
        className="min-w-[var(--trigger-width)] overflow-auto rounded-xl border border-white/10 bg-zinc-900 p-1 shadow-xl outline-none"
      >
        <ListBox className="max-h-72 outline-none">
          {options.map((option) => (
            <ListBoxItem
              key={option.id}
              id={option.id}
              textValue={option.text ?? (typeof option.label === "string" ? option.label : option.id)}
              className={({ isFocused, isSelected }) =>
                cx(
                  "flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-[13px] outline-none",
                  isFocused ? "bg-white/[0.06] text-white" : "text-zinc-300",
                  isSelected && "font-medium text-white",
                )
              }
            >
              {({ isSelected }) => (
                <>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">{option.label}</span>
                    {option.hint && <span className="block truncate text-xs text-zinc-500">{option.hint}</span>}
                  </span>
                  {isSelected && <Check size={14} className="shrink-0 text-indigo-300" aria-hidden />}
                </>
              )}
            </ListBoxItem>
          ))}
        </ListBox>
      </Popover>
    </AriaSelect>
  );
}

/**
 * Флажок BoardUI: квадрат 16 px с галочкой, подпись справа; вся строка нажимается.
 *
 * `relative` на подписи обязателен (08.12.2026): react-aria прячет настоящий `<input>` с `position: absolute`.
 * Без позиционированного предка он вставал туда, где была бы строка без прокрутки таблицы, — далеко под
 * экраном; при щелчке браузер переводил на него фокус и прокручивал весь `<html>`: страница «пропадала»,
 * оставалась одна полоса «Выбрано типов» («Приборы», флажок типа внизу прокрученной таблицы).
 */
export function Checkbox({
  isSelected,
  onChange,
  isIndeterminate,
  isDisabled,
  children,
  ariaLabel,
  className,
}: {
  isSelected: boolean;
  onChange: (selected: boolean) => void;
  isIndeterminate?: boolean;
  isDisabled?: boolean;
  children?: ReactNode;
  ariaLabel?: string;
  className?: string;
}) {
  return (
    <AriaCheckbox
      isSelected={isSelected}
      onChange={onChange}
      isIndeterminate={isIndeterminate}
      isDisabled={isDisabled}
      aria-label={ariaLabel}
      className={cx("group relative inline-flex cursor-pointer items-center gap-2 text-[13px] text-zinc-300 outline-none data-[disabled]:cursor-not-allowed data-[disabled]:opacity-50", className)}
    >
      {({ isSelected: on, isIndeterminate: mixed }) => (
        <>
          <span
            className={cx(
              "flex h-4 w-4 shrink-0 items-center justify-center rounded-[5px] border transition-colors",
              "group-data-[focus-visible]:ring-2 group-data-[focus-visible]:ring-indigo-400/70",
              on || mixed ? "border-indigo-500 bg-indigo-500 text-snow" : "border-white/20 bg-white/[0.03] group-hover:border-white/30",
            )}
          >
            {mixed ? <span className="h-0.5 w-2 rounded bg-current" /> : on && <Check size={12} strokeWidth={3} aria-hidden />}
          </span>
          {children}
        </>
      )}
    </AriaCheckbox>
  );
}

/**
 * Значок «?» с подсказкой — вместо абзаца пояснений на экране (раздел 163): объяснение есть, но не занимает
 * место у тех, кто его уже знает.
 */
export function InfoTip({
  children,
  label = "Пояснение",
  icon = "help",
  className,
}: {
  children: ReactNode;
  label?: string;
  /** `info` — «(i)»: пояснение к значению (причина правки), `help` — «?»: как пользоваться. */
  icon?: "help" | "info";
  className?: string;
}) {
  const Icon = icon === "info" ? Info : HelpCircle;
  return (
    <TooltipTrigger delay={250} closeDelay={100}>
      <AriaButton
        aria-label={label}
        className={cx(
          "inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-zinc-500 outline-none hover:text-zinc-300 data-[focus-visible]:ring-2 data-[focus-visible]:ring-indigo-400/70",
          className,
        )}
      >
        <Icon size={13} aria-hidden />
      </AriaButton>
      <Tooltip
        offset={6}
        className="max-w-xs rounded-lg border border-white/10 bg-zinc-800 px-3 py-2 text-xs leading-relaxed text-zinc-200 shadow-lg"
      >
        {children}
      </Tooltip>
    </TooltipTrigger>
  );
}

/** Подсказка при наведении на любой элемент (не только «?»). */
export function Hint({ content, children }: { content: ReactNode; children: ReactNode }) {
  if (!content) return <>{children}</>;
  return (
    <TooltipTrigger delay={300} closeDelay={100}>
      <AriaButton className="inline-flex max-w-full cursor-default items-center text-left outline-none">{children}</AriaButton>
      <Tooltip offset={6} className="max-w-xs whitespace-pre-line rounded-lg border border-white/10 bg-zinc-800 px-3 py-2 text-xs leading-relaxed text-zinc-200 shadow-lg">
        {content}
      </Tooltip>
    </TooltipTrigger>
  );
}
