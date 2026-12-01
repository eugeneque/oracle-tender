import type { ReactNode } from "react";

/**
 * Заголовок страницы. «Хлебные крошки» над ним убраны 01.12.2026: место в разделе теперь
 * показывает шапка приложения (`nav/SectionTitle`), а здесь они дублировали её и отнимали
 * у содержимого строку.
 */
export function PageHeader({
  title,
  icon,
  actions,
  /** Плотная шапка для страниц, где содержимое живёт в панелях фиксированной высоты:
   * каждый лишний десяток пикселей наверху забирается у карточки, которую читают. */
  compact = false,
}: {
  title: string;
  icon?: ReactNode;
  actions?: ReactNode;
  compact?: boolean;
}) {
  return (
    <div className={compact ? "mb-2 shrink-0" : "mb-8"}>
      <div className="flex items-center justify-between gap-4">
        <div className={`flex items-center ${compact ? "gap-2" : "gap-3"}`}>
          {icon}
          <h1
            className={`font-bold tracking-tight text-white ${compact ? "text-xl" : "text-3xl"}`}
          >
            {title}
          </h1>
        </div>
        {actions}
      </div>
    </div>
  );
}
