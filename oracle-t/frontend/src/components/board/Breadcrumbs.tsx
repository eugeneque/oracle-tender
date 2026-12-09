import type { LucideIcon } from "lucide-react";

import { Breadcrumb, BreadcrumbItem as BoardBreadcrumbItem } from "@/components/base/breadcrumb/breadcrumb";
import { cx } from "./cx";

/**
 * «Хлебные крошки» — `Breadcrumb` BoardUI 1:1 (`src/boardui`, раздел 179): пройденные шаги темнеют и получают
 * мягкую подложку при наведении (150 мс), текущий не нажимается. Здесь — только наш вид `items`; `size="lg"` —
 * заголовок страницы в шапке (шрифт крупнее, текущий шаг — основным цветом).
 */

export interface BreadcrumbItem {
  id: string;
  label: string;
  icon?: LucideIcon;
  /** Переход по ссылке приложения. */
  href?: string;
  /** Действие вместо ссылки: «Тендеры» внутри раздела «Релевантные» снимает раздел. */
  onPress?: () => void;
}

export function Breadcrumbs({ items, className, size = "md" }: { items: BreadcrumbItem[]; className?: string; size?: "md" | "lg" }) {
  const lg = size === "lg";
  return (
    // Сова: у BoardUI `w-full` (крошки — отдельной строкой); у нас они в шапке рядом с кнопками — по содержимому.
    <Breadcrumb aria-label="Путь к разделу" className={cx("w-auto min-w-0", className)}>
      {items.map((item, index) => {
        const current = index === items.length - 1;
        return (
          <BoardBreadcrumbItem
            key={item.id}
            icon={item.icon}
            href={current ? undefined : item.href}
            onClick={current ? undefined : item.onPress}
            current={current || (!item.href && !item.onPress)}
            className={cx(lg && "text-body-medium", lg && current && "text-body-semibold text-text-primary", !current && !item.href && !item.onPress && "text-text-tertiary")}
          >
            {item.label}
          </BoardBreadcrumbItem>
        );
      })}
    </Breadcrumb>
  );
}
