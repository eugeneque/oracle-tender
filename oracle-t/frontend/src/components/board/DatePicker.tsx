import { endOfMonth, getLocalTimeZone, parseDate, startOfMonth, startOfYear, today } from "@internationalized/date";
import type { CalendarDate } from "@internationalized/date";

import { CloseButton } from "@/components/base/buttons/close-button";
import { DateRangePicker as BoardDateRangePicker } from "@/components/base/date-picker/date-range-picker";
import type { DateRangePreset } from "@/components/base/date-picker/date-range-picker";

/**
 * Выбор периода — `DateRangePicker` BoardUI 1:1 (`src/boardui`, раздел 179): слева быстрые периоды, справа два
 * месяца (диапазон заливается плавно), внизу — даты с правкой с клавиатуры, «N дней выбрано» и «Отмена»/
 * «Применить»; панель появляется с масштабом и размытием. Здесь — только перевод ISO-строк фильтров в даты
 * календаря, наши пресеты («вперёд» у срока подачи) и крестик сброса рядом: у кнопки BoardUI его нет.
 */

export interface DateRangeValue {
  start: string;
  end: string;
}

const TZ = getLocalTimeZone();

function toDate(value: string): CalendarDate | null {
  if (!value) return null;
  try {
    return parseDate(value);
  } catch {
    return null;
  }
}

/** Быстрые периоды «назад» — для дат, которые уже прошли (размещение). */
export const PAST_PRESETS = (): DateRangePreset[] => {
  const now = today(TZ);
  const lastMonth = startOfMonth(now).subtract({ months: 1 });
  return [
    { label: "Сегодня", range: { start: now, end: now } },
    { label: "Вчера", range: { start: now.subtract({ days: 1 }), end: now.subtract({ days: 1 }) } },
    { label: "7 дней", range: { start: now.subtract({ days: 6 }), end: now } },
    { label: "30 дней", range: { start: now.subtract({ days: 29 }), end: now } },
    { label: "Этот месяц", range: { start: startOfMonth(now), end: now } },
    { label: "Прошлый месяц", range: { start: lastMonth, end: endOfMonth(lastMonth) } },
    { label: "Этот год", range: { start: startOfYear(now), end: now } },
  ];
};

/** Быстрые периоды «вперёд» — для сроков (окончание подачи заявок). */
export const FUTURE_PRESETS = (): DateRangePreset[] => {
  const now = today(TZ);
  return [
    { label: "Сегодня", range: { start: now, end: now } },
    { label: "Завтра", range: { start: now.add({ days: 1 }), end: now.add({ days: 1 }) } },
    { label: "7 дней", range: { start: now, end: now.add({ days: 6 }) } },
    { label: "14 дней", range: { start: now, end: now.add({ days: 13 }) } },
    { label: "30 дней", range: { start: now, end: now.add({ days: 29 }) } },
    { label: "До конца месяца", range: { start: now, end: endOfMonth(now) } },
  ];
};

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
  presets?: () => DateRangePreset[];
  /** Для чтения с экрана: «Дата размещения». */
  label: string;
}) {
  const start = toDate(value.start);
  const end = toDate(value.end);
  // Полупериод («с 01.12» из ссылки) календарь BoardUI не покажет — достраиваем до одного дня.
  const range = start || end ? { start: (start ?? end)!, end: (end ?? start)! } : null;
  return (
    <div className="flex items-center gap-1.5">
      <BoardDateRangePicker
        aria-label={label}
        placeholder={placeholder}
        presets={presets}
        value={range}
        onChange={(next) => onChange(next ? { start: next.start.toString(), end: next.end.toString() } : { start: "", end: "" })}
      />
      {range && <CloseButton size="sm" aria-label="Сбросить период" onClick={() => onChange({ start: "", end: "" })} />}
    </div>
  );
}
