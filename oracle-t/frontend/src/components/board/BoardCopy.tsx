import type { ReactNode } from "react";
import { I18nProvider } from "react-aria-components";

import { TemplateCopyProvider } from "@/components/foundations/template-copy/template-copy";

/**
 * Русские подписи перенесённых компонентов BoardUI (раздел 179). Сами файлы `src/boardui` не правим ради
 * перевода: у BoardUI для этого есть `TemplateCopyProvider` — он пропускает видимый текст их разметки через
 * `translate`, а незнакомые строки (наши, уже русские) возвращаются как есть. Даты, месяцы и дни недели
 * календаря переводит react-aria по `I18nProvider`.
 */

const COPY: Record<string, string> = {
  Cancel: "Отмена",
  Apply: "Применить",
  Today: "Сегодня",
  Yesterday: "Вчера",
  "Last week": "Прошлая неделя",
  "This month": "Этот месяц",
  "Last month": "Прошлый месяц",
  "This year": "Этот год",
  "Last year": "Прошлый год",
  "All time": "За всё время",
  "Start date": "Начало",
  "End date": "Конец",
  "Date range": "Период",
  "Select date range": "Выберите период",
  "Select date": "Выберите дату",
  Date: "Дата",
  Calendar: "Календарь",
  "Previous month": "Предыдущий месяц",
  "Next month": "Следующий месяц",
  Previous: "Назад",
  Next: "Вперёд",
  Pagination: "Страницы",
  Notifications: "Уведомления",
  "Dismiss notification": "Скрыть уведомление",
  "Clear search": "Очистить поиск",
  Search: "Поиск",
  Breadcrumb: "Путь к разделу",
  Loading: "Загрузка",
};

/** «1 день», «3 дня», «12 дней». */
function days(n: number): string {
  const mod10 = n % 10;
  const mod100 = n % 100;
  const word = mod10 === 1 && mod100 !== 11 ? "день" : mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14) ? "дня" : "дней";
  return `${n} ${word}`;
}

function translate(text: string): string {
  const known = COPY[text];
  if (known) return known;
  const selected = /^(\d+) days? selected$/.exec(text);
  if (selected) return `Выбрано: ${days(Number(selected[1]))}`;
  const page = /^Go to page (\d+)$/.exec(text);
  if (page) return `Страница ${page[1]}`;
  return text;
}

export function BoardCopy({ children }: { children: ReactNode }) {
  return (
    <I18nProvider locale="ru-RU">
      <TemplateCopyProvider translate={translate}>{children}</TemplateCopyProvider>
    </I18nProvider>
  );
}
