import { ChevronRight } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { Breadcrumb, Breadcrumbs as AriaBreadcrumbs, Link } from "react-aria-components";

import { cx } from "./cx";

/**
 * «Хлебные крошки» BoardUI (Breadcrumb) на react-aria (09.12.2026): путь к разделу в шапке. Пройденные
 * шаги нажимаются — темнеют и получают мягкую подложку при наведении, текущий — не нажимается и выделен
 * цветом. Перед подписью можно поставить значок.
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
  return (
    <AriaBreadcrumbs items={items} className={cx("flex min-w-0 items-center", className)}>
      {(item) => {
        const Icon = item.icon;
        const current = item.id === items[items.length - 1]?.id;
        // Шаг без ссылки и действия (группа меню) — просто подпись, без подложки при наведении.
        const interactive = !current && !!(item.href || item.onPress);
        return (
          <Breadcrumb id={item.id} className="flex min-w-0 items-center">
            <Link
              href={current ? undefined : item.href}
              onPress={current ? undefined : item.onPress}
              className={cx(
                "flex min-w-0 items-center gap-1.5 whitespace-nowrap rounded-md px-1.5 py-0.5 outline-none transition-colors",
                "data-[focus-visible]:ring-2 data-[focus-visible]:ring-indigo-400/70",
                size === "lg" ? "text-[15px]" : "text-sm",
                current
                  ? "cursor-default font-semibold text-zinc-100"
                  : interactive
                    ? "cursor-pointer text-zinc-500 hover:bg-white/[0.06] hover:text-zinc-100"
                    : "cursor-default text-zinc-500",
              )}
            >
              {Icon && <Icon size={size === "lg" ? 16 : 15} className={cx("shrink-0", current ? "text-zinc-400" : "text-zinc-500")} aria-hidden />}
              <span className="truncate">{item.label}</span>
            </Link>
            {!current && <ChevronRight size={14} className="mx-0.5 shrink-0 text-zinc-700" aria-hidden />}
          </Breadcrumb>
        );
      }}
    </AriaBreadcrumbs>
  );
}
