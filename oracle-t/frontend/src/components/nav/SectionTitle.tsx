import { ChevronRight } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useLocation } from "react-router-dom";

import { NAV_GROUPS, NAV_ITEMS, isNavItemActive } from "./navConfig";
import { WHATS_NEW_PATH } from "./WhatsNew";

/**
 * Название открытого раздела в шапке приложения (01.12.2026). Раньше верхняя полоса на всех
 * страницах, кроме «Тендеров», пустовала, а «хлебные крошки» стояли над заголовком внутри
 * страницы и отнимали у содержимого строку. Теперь место в разделе показывает шапка: группа
 * меню › раздел — те же подписи, что в боковой панели.
 *
 * На «Тендерах» в шапке стоит поиск по закупкам, а заголовок — в самой странице, поэтому
 * здесь там ничего не выводится.
 */

const EXTRA_TITLES: Record<string, string> = {
  "/account": "Учётная запись",
  "/changelog": "История обновлений",
  [WHATS_NEW_PATH]: "Что нового?",
};

export function SectionTitle() {
  const { pathname, search } = useLocation();
  if (pathname.startsWith("/tenders")) return null;

  const item = NAV_ITEMS.find((candidate) => !candidate.headerOnly && isNavItemActive(candidate, pathname, search));
  const title = item?.label ?? EXTRA_TITLES[pathname];
  if (!title) return null;
  const group = item ? NAV_GROUPS.find((g) => g.key === item.group)?.label : "Sova";
  const Icon = item?.icon;

  return (
    <AnimatePresence mode="wait" initial={false}>
      <motion.div
        key={title}
        initial={{ opacity: 0, y: 4 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -4 }}
        transition={{ duration: 0.18 }}
        className="flex min-w-0 shrink-0 items-center gap-2 text-sm"
      >
        {Icon && <Icon size={16} className="shrink-0 text-zinc-500" />}
        {group && group !== title && (
          <>
            <span className="whitespace-nowrap text-zinc-500">{group}</span>
            <ChevronRight size={14} className="shrink-0 text-zinc-700" />
          </>
        )}
        <span className="truncate font-medium text-zinc-100">{title}</span>
      </motion.div>
    </AnimatePresence>
  );
}
