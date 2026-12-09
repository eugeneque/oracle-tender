import { HelpCircle, Info } from "lucide-react";
import { forwardRef } from "react";
import type { InputHTMLAttributes, ReactNode } from "react";
import { Button as AriaButton, Tooltip, TooltipTrigger } from "react-aria-components";
import type { Key } from "react-aria-components";

import { Checkbox as BoardCheckbox } from "@/components/base/checkbox/checkbox";
import { Select as BoardSelect, SelectItem } from "@/components/base/select/select";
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
  /** Короткая подпись для кнопки строчного вида (`inlineLabel`): в списке — полная, в строке — суть. */
  short?: string;
}

/**
 * Появление всплывающей панели — как `MENU_POPOVER_SURFACE` BoardUI (09.12.2026): 150 мс, прозрачность,
 * масштаб 95 % и размытие 2 px на входе и выходе, растёт от края у кнопки.
 */
export const POPOVER_MOTION =
  "transition duration-150 ease-out data-[entering]:opacity-0 data-[entering]:scale-95 data-[entering]:blur-[2px] " +
  "data-[exiting]:opacity-0 data-[exiting]:scale-95 data-[exiting]:blur-[2px] " +
  "data-[placement=bottom]:origin-top-left data-[placement=top]:origin-bottom-left";

/**
 * Выпадающий список — `Select` BoardUI 1:1 (`src/boardui`, раздел 179): кнопка с рамкой и тенью xs, стрелка
 * разворачивается, панель меню BoardUI (150 мс: прозрачность, масштаб, размытие), выбранная строка — фоном,
 * длинный список прокручивается под размытием сверху и открывается на выбранной строке. Здесь — только
 * перевод нашего вида `options` в `SelectItem`.
 */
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
  inlineLabel,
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
  /**
   * Строчный вид (10.12.2026, «Сортировка» над списком тендеров): без рамки и фона — «Сортировка
   * <значение цветом ссылки> ⌄», как подпись в тексте. Панель со списком — та же, BoardUI.
   */
  inlineLabel?: ReactNode;
}) {
  const selected = options.find((option) => option.id === value);
  return (
    <BoardSelect
      value={value as Key | null}
      onChange={(key) => key !== null && onChange(String(key) as T)}
      aria-label={label ? undefined : ariaLabel}
      label={label}
      placeholder={placeholder}
      isDisabled={isDisabled}
      size={size}
      className={cx("min-w-0", className)}
      triggerClassName={
        inlineLabel
          ? // Сова: без рамки, фона и тени; при наведении — мягкая подложка, как у пройденной «крошки».
            "gap-1.5 border-transparent bg-transparent shadow-none hover:border-transparent hover:bg-background-primary-hover [&>svg]:text-indigo-400"
          : "[&_[data-placeholder]]:text-text-tertiary"
      }
      renderValue={
        inlineLabel ? (
          <>
            <span className="text-body-semibold text-text-primary">{inlineLabel}</span>
            <span className="truncate text-body-medium text-indigo-400">{selected ? (selected.short ?? selected.label) : placeholder}</span>
          </>
        ) : undefined
      }
    >
      {options.map((option) => (
        <SelectItem key={option.id} id={option.id} textValue={option.text ?? (typeof option.label === "string" ? option.label : option.id)}>
          {option.hint ? (
            <span className="flex min-w-0 flex-col">
              <span className="truncate">{option.label}</span>
              <span className="truncate text-caption-1-regular text-text-secondary">{option.hint}</span>
            </span>
          ) : (
            option.label
          )}
        </SelectItem>
      ))}
    </BoardSelect>
  );
}

/**
 * Флажок — `Checkbox` BoardUI 1:1: градиент акцента с внутренним бликом, светлее при наведении, галочка
 * прорисовывается штрихом за 200 мс. Подпись — их Body 1/Medium; свою можно передать детьми.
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
  size = "md",
}: {
  isSelected: boolean;
  onChange: (selected: boolean) => void;
  isIndeterminate?: boolean;
  isDisabled?: boolean;
  children?: ReactNode;
  ariaLabel?: string;
  className?: string;
  size?: "sm" | "md";
}) {
  return (
    <BoardCheckbox
      isSelected={isSelected}
      onChange={onChange}
      isIndeterminate={isIndeterminate}
      isDisabled={isDisabled}
      aria-label={ariaLabel}
      size={size}
      className={cx("relative outline-none", isDisabled && "opacity-50", className)}
    >
      {children}
    </BoardCheckbox>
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
