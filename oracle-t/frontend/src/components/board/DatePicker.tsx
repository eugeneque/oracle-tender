import { CalendarDate, DateFormatter, getLocalTimeZone, parseDate, startOfMonth, startOfYear, today } from "@internationalized/date";
import { Calendar as CalendarIcon, ChevronLeft, ChevronRight, X } from "lucide-react";
import { useContext, useState } from "react";
import type { ReactNode } from "react";
import {
  Button as AriaButton,
  Calendar as AriaCalendar,
  CalendarCell,
  CalendarGrid,
  CalendarGridBody,
  CalendarGridHeader,
  CalendarHeaderCell,
  CalendarStateContext,
  Dialog,
  DialogTrigger,
  I18nProvider,
  Popover,
  RangeCalendar as AriaRangeCalendar,
  RangeCalendarStateContext,
} from "react-aria-components";
import type { DateValue } from "react-aria-components";

import { Button } from "./Button";
import { cx } from "./cx";

/**
 * Календарь и выбор даты BoardUI (Date Calendar, Date Picker) на react-aria (09.12.2026). Раньше даты в
 * фильтрах «Тендеров» были системными `<input type="date">`: у каждого браузера свой вид, тёмная тема их не
 * красит, а период «размещён с … по …» набирался двумя отдельными полями. Теперь — кнопка с периодом, по
 * ней всплывает панель: слева быстрые периоды, справа два месяца, внизу «Отмена» / «Применить».
 *
 * Как в оригинале: выбор в панели — черновик, значение меняется только по «Применить»; сегодня отмечено
 * точкой; неделя с понедельника (локаль ru-RU независимо от языка браузера). Значения — строки ISO
 * `YYYY-MM-DD`, пустая строка — «не задано»: так их хранят фильтры и так их ждёт API.
 */

const LOCALE = "ru-RU";
const TZ = getLocalTimeZone();
const SHORT = new DateFormatter(LOCALE, { day: "2-digit", month: "2-digit", year: "numeric" });
const MONTH = new DateFormatter(LOCALE, { month: "long", year: "numeric" });

export interface DateRangeValue {
  start: string;
  end: string;
}

export interface DatePreset {
  id: string;
  label: string;
  /** Считается при открытии панели: «сегодня» должно быть сегодняшним и после полуночи. */
  range: () => { start: CalendarDate; end: CalendarDate } | null;
}

function toDate(value: string): CalendarDate | null {
  if (!value) return null;
  try {
    return parseDate(value);
  } catch {
    return null;
  }
}

const fmt = (date: CalendarDate) => SHORT.format(date.toDate(TZ));

function monthTitle(date: CalendarDate): string {
  // «декабрь 2026 г.» → «Декабрь 2026»
  const text = MONTH.format(date.toDate(TZ)).replace(/\s*г\.?$/, "");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Быстрые периоды «назад» — для дат, которые уже прошли (размещение). */
export const PAST_PRESETS: DatePreset[] = [
  { id: "today", label: "Сегодня", range: () => ({ start: today(TZ), end: today(TZ) }) },
  { id: "yesterday", label: "Вчера", range: () => ({ start: today(TZ).subtract({ days: 1 }), end: today(TZ).subtract({ days: 1 }) }) },
  { id: "week", label: "Последние 7 дней", range: () => ({ start: today(TZ).subtract({ days: 6 }), end: today(TZ) }) },
  { id: "month", label: "Этот месяц", range: () => ({ start: startOfMonth(today(TZ)), end: today(TZ) }) },
  {
    id: "last-month",
    label: "Прошлый месяц",
    range: () => {
      const start = startOfMonth(today(TZ)).subtract({ months: 1 });
      return { start, end: startOfMonth(today(TZ)).subtract({ days: 1 }) };
    },
  },
  { id: "year", label: "Этот год", range: () => ({ start: startOfYear(today(TZ)), end: today(TZ) }) },
  { id: "all", label: "За всё время", range: () => null },
];

/** Быстрые периоды «вперёд» — для сроков (окончание подачи заявок). */
export const FUTURE_PRESETS: DatePreset[] = [
  { id: "today", label: "Сегодня", range: () => ({ start: today(TZ), end: today(TZ) }) },
  { id: "tomorrow", label: "Завтра", range: () => ({ start: today(TZ).add({ days: 1 }), end: today(TZ).add({ days: 1 }) }) },
  { id: "week", label: "Ближайшие 7 дней", range: () => ({ start: today(TZ), end: today(TZ).add({ days: 6 }) }) },
  { id: "two-weeks", label: "Ближайшие 14 дней", range: () => ({ start: today(TZ), end: today(TZ).add({ days: 13 }) }) },
  { id: "month", label: "Ближайшие 30 дней", range: () => ({ start: today(TZ), end: today(TZ).add({ days: 29 }) }) },
  { id: "all", label: "Любой срок", range: () => null },
];

// ── Сетка месяца ──────────────────────────────────────────────────────────────────────

function NavButton({ slot, label, hidden }: { slot: "previous" | "next"; label: string; hidden?: boolean }) {
  const Icon = slot === "previous" ? ChevronLeft : ChevronRight;
  if (hidden) return <span className="h-7 w-7" aria-hidden />;
  return (
    <AriaButton
      slot={slot}
      aria-label={label}
      className="flex h-7 w-7 items-center justify-center rounded-lg text-zinc-400 outline-none transition-colors hover:bg-white/[0.06] hover:text-zinc-100 data-[focus-visible]:ring-2 data-[focus-visible]:ring-indigo-400/70 data-[disabled]:opacity-30"
    >
      <Icon size={16} aria-hidden />
    </AriaButton>
  );
}

/** Один месяц: заголовок со стрелками и сетка дней. `offset` — номер месяца в панели из двух. */
function MonthPanel({ offset = 0, showPrev, showNext, range }: { offset?: number; showPrev?: boolean; showNext?: boolean; range: boolean }) {
  const rangeState = useContext(RangeCalendarStateContext);
  const singleState = useContext(CalendarStateContext);
  const state = range ? rangeState : singleState;
  const start = state?.visibleRange.start.add({ months: offset });
  const now = today(TZ);
  return (
    <div className="w-[252px]">
      <header className="mb-1 flex items-center justify-between">
        <NavButton slot="previous" label="Предыдущий месяц" hidden={!showPrev} />
        <span className="text-[13px] font-semibold text-zinc-100">{start ? monthTitle(start as CalendarDate) : ""}</span>
        <NavButton slot="next" label="Следующий месяц" hidden={!showNext} />
      </header>
      <CalendarGrid offset={offset ? { months: offset } : undefined} weekdayStyle="short" className="w-full border-collapse">
        <CalendarGridHeader>
          {(day) => <CalendarHeaderCell className="h-8 text-[11px] font-medium text-zinc-500">{day}</CalendarHeaderCell>}
        </CalendarGridHeader>
        <CalendarGridBody>
          {(date) => (
            <CalendarCell
              date={date}
              className={({ isSelected, isSelectionStart, isSelectionEnd, isOutsideMonth }) =>
                cx(
                  "group relative flex h-9 w-9 items-center justify-center text-[13px] outline-none",
                  isOutsideMonth && "invisible",
                  // Полоса периода: между краями — подложка, у краёв скругляется.
                  range && isSelected && !isOutsideMonth && "bg-indigo-500/15",
                  range && isSelectionStart && "rounded-l-[10px]",
                  range && isSelectionEnd && "rounded-r-[10px]",
                )
              }
            >
              {({ formattedDate, isSelected, isSelectionStart, isSelectionEnd, isDisabled, isUnavailable, isFocusVisible }) => {
                const edge = range ? isSelectionStart || isSelectionEnd : isSelected;
                return (
                  <span
                    className={cx(
                      "relative flex h-9 w-9 items-center justify-center rounded-[10px] tabular-nums transition-colors",
                      edge
                        ? "bg-indigo-500 font-semibold text-snow"
                        : isSelected
                          ? "text-indigo-100"
                          : "text-zinc-200 group-hover:bg-white/[0.07]",
                      (isDisabled || isUnavailable) && "text-zinc-600 line-through group-hover:bg-transparent",
                      isFocusVisible && "ring-2 ring-indigo-400/70",
                    )}
                  >
                    {formattedDate}
                    {date.compare(now) === 0 && (
                      <span className={cx("absolute bottom-1 h-1 w-1 rounded-full", edge ? "bg-snow" : "bg-indigo-400")} aria-hidden />
                    )}
                  </span>
                );
              }}
            </CalendarCell>
          )}
        </CalendarGridBody>
      </CalendarGrid>
    </div>
  );
}

/** Календарь на один месяц (Date Calendar) — для встраивания в панели. */
export function DateCalendar({ value, onChange, minValue, maxValue }: { value: string; onChange: (value: string) => void; minValue?: string; maxValue?: string }) {
  return (
    <I18nProvider locale={LOCALE}>
      <AriaCalendar
        aria-label="Календарь"
        value={toDate(value)}
        onChange={(date: DateValue) => onChange(date.toString())}
        minValue={toDate(minValue ?? "") ?? undefined}
        maxValue={toDate(maxValue ?? "") ?? undefined}
      >
        <MonthPanel showPrev showNext range={false} />
      </AriaCalendar>
    </I18nProvider>
  );
}

/** Календарь периода (Date Range Calendar): два месяца рядом. */
export function DateRangeCalendar({
  value,
  onChange,
}: {
  value: { start: CalendarDate; end: CalendarDate } | null;
  onChange: (value: { start: CalendarDate; end: CalendarDate }) => void;
}) {
  return (
    <I18nProvider locale={LOCALE}>
      <AriaRangeCalendar
        aria-label="Период"
        visibleDuration={{ months: 2 }}
        value={value}
        onChange={(next) => onChange({ start: next.start as CalendarDate, end: next.end as CalendarDate })}
        className="flex gap-4"
      >
        <MonthPanel offset={0} showPrev range />
        <MonthPanel offset={1} showNext range />
      </AriaRangeCalendar>
    </I18nProvider>
  );
}

// ── Кнопка-поле ───────────────────────────────────────────────────────────────────────

function Trigger({ text, placeholder, active, onClear, clearLabel }: { text: string | null; placeholder: string; active: boolean; onClear: () => void; clearLabel: string }) {
  return (
    <div className="relative flex min-w-0">
      <AriaButton
        className={cx(
          "flex h-9 w-full min-w-0 items-center gap-2 rounded-[10px] border px-3 pr-8 text-left text-sm outline-none transition-colors",
          "data-[focus-visible]:border-indigo-400/60",
          active ? "border-indigo-400/40 bg-indigo-500/10 text-indigo-100" : "border-white/10 bg-white/[0.03] text-zinc-500 hover:border-white/15",
        )}
      >
        <CalendarIcon size={15} className={cx("shrink-0", active ? "text-indigo-300" : "text-zinc-500")} aria-hidden />
        <span className="min-w-0 truncate tabular-nums">{text ?? placeholder}</span>
      </AriaButton>
      {active && (
        <button
          type="button"
          onClick={onClear}
          aria-label={clearLabel}
          className="absolute right-2 top-1/2 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded-full text-indigo-300 hover:bg-white/10 hover:text-white"
        >
          <X size={12} />
        </button>
      )}
    </div>
  );
}

const POPOVER = "rounded-2xl border border-white/10 bg-zinc-900 shadow-2xl outline-none";

/** Подпись периода на кнопке: «01.12.2026 — 09.12.2026», «с 01.12.2026», «по 09.12.2026». */
export function formatRange(value: DateRangeValue): string | null {
  const start = toDate(value.start);
  const end = toDate(value.end);
  if (start && end) return start.compare(end) === 0 ? fmt(start) : `${fmt(start)} — ${fmt(end)}`;
  if (start) return `с ${fmt(start)}`;
  if (end) return `по ${fmt(end)}`;
  return null;
}

/**
 * Выбор периода (Date Range Picker). Слева — быстрые периоды, справа — два месяца, внизу — выбранный
 * период с числом дней и кнопки. Крестик на кнопке сбрасывает период, не открывая панель.
 */
export function DateRangePicker({
  value,
  onChange,
  placeholder = "Любой период",
  presets = PAST_PRESETS,
  label,
}: {
  value: DateRangeValue;
  onChange: (value: DateRangeValue) => void;
  placeholder?: string;
  presets?: DatePreset[];
  /** Для чтения с экрана: «Дата размещения». */
  label: string;
}) {
  const [draft, setDraft] = useState<{ start: CalendarDate; end: CalendarDate } | null>(null);
  const [preset, setPreset] = useState<string | null>(null);
  const text = formatRange(value);

  const open = (isOpen: boolean) => {
    if (!isOpen) return;
    const start = toDate(value.start);
    const end = toDate(value.end);
    // Полупериод («с 01.12») календарь не покажет — достраиваем до одного дня, чтобы было от чего идти.
    setDraft(start || end ? { start: (start ?? end)!, end: (end ?? start)! } : null);
    setPreset(null);
  };

  const days = draft ? draft.end.compare(draft.start) + 1 : 0;

  return (
    <I18nProvider locale={LOCALE}>
      <DialogTrigger onOpenChange={open}>
        <Trigger
          text={text}
          placeholder={placeholder}
          active={text !== null}
          onClear={() => onChange({ start: "", end: "" })}
          clearLabel={`Сбросить: ${label}`}
        />
        <Popover offset={6} placement="bottom start" className={POPOVER}>
          <Dialog aria-label={label} className="outline-none">
            {({ close }) => (
              <div className="flex">
                <div className="flex w-[184px] shrink-0 flex-col gap-1 border-r border-white/[0.06] p-3">
                  {presets.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => {
                        setPreset(item.id);
                        setDraft(item.range());
                      }}
                      className={cx(
                        "w-full rounded-lg px-2 py-1.5 text-left text-[13px] transition-colors duration-150",
                        preset === item.id ? "bg-white/[0.08] font-medium text-white" : "text-zinc-400 hover:bg-white/[0.05] hover:text-zinc-100",
                      )}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
                <div className="flex flex-col p-3 pb-3">
                  <DateRangeCalendar
                    value={draft}
                    onChange={(next) => {
                      setPreset(null);
                      setDraft(next);
                    }}
                  />
                  <div className="mt-3 flex items-center justify-between gap-3 border-t border-white/[0.06] pt-3">
                    <span className="min-w-0 truncate text-[13px] tabular-nums text-zinc-300">
                      {draft ? (
                        <>
                          {formatRange({ start: draft.start.toString(), end: draft.end.toString() })}
                          <span className="ml-2 rounded-lg bg-white/[0.06] px-2 py-0.5 text-xs text-zinc-400">
                            {days} {days % 10 === 1 && days % 100 !== 11 ? "день" : [2, 3, 4].includes(days % 10) && ![12, 13, 14].includes(days % 100) ? "дня" : "дней"}
                          </span>
                        </>
                      ) : (
                        <span className="text-zinc-500">{preset === "all" ? "Без ограничения" : "Выберите начало и конец"}</span>
                      )}
                    </span>
                    <span className="flex shrink-0 gap-2">
                      <Button size="sm" variant="ghost" onClick={close}>
                        Отмена
                      </Button>
                      <Button
                        size="sm"
                        variant="primary"
                        disabled={!draft && preset !== "all"}
                        onClick={() => {
                          onChange(draft ? { start: draft.start.toString(), end: draft.end.toString() } : { start: "", end: "" });
                          close();
                        }}
                      >
                        Применить
                      </Button>
                    </span>
                  </div>
                </div>
              </div>
            )}
          </Dialog>
        </Popover>
      </DialogTrigger>
    </I18nProvider>
  );
}

/** Выбор одной даты (Date Picker): та же кнопка, в панели — один месяц. */
export function DatePicker({
  value,
  onChange,
  placeholder = "Выберите дату",
  label,
  footer,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  label: string;
  footer?: ReactNode;
}) {
  const date = toDate(value);
  return (
    <I18nProvider locale={LOCALE}>
      <DialogTrigger>
        <Trigger text={date ? fmt(date) : null} placeholder={placeholder} active={date !== null} onClear={() => onChange("")} clearLabel={`Сбросить: ${label}`} />
        <Popover offset={6} placement="bottom start" className={POPOVER}>
          <Dialog aria-label={label} className="p-3 outline-none">
            {({ close }) => (
              <>
                <DateCalendar
                  value={value}
                  onChange={(next) => {
                    onChange(next);
                    close();
                  }}
                />
                {footer}
              </>
            )}
          </Dialog>
        </Popover>
      </DialogTrigger>
    </I18nProvider>
  );
}
