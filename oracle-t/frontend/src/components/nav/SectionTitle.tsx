import { AnimatePresence, motion } from "motion/react";
import { useLocation } from "react-router-dom";

import { Breadcrumbs } from "../board/Breadcrumbs";
import { NAV_GROUPS, NAV_ITEMS, isNavItemActive } from "./navConfig";
import { WHATS_NEW_PATH } from "./WhatsNew";

/**
 * Название открытого раздела в шапке приложения (01.12.2026). Раньше верхняя полоса на всех
 * страницах, кроме «Тендеров», пустовала, а «хлебные крошки» стояли над заголовком внутри
 * страницы и отнимали у содержимого строку. Теперь место в разделе показывает шапка: группа
 * меню › раздел — те же подписи, что в боковой панели.
 *
 * С 09.12.2026 — «хлебными крошками» BoardUI (Breadcrumb). На «Тендерах» шапку целиком занимает
 * строка заголовка самой страницы (путь, счётчики, действия), поэтому здесь там ничего не выводится.
 * С 10.12.2026 так же устроены «Пользователи» (счётчики и «Добавить пользователя» в шапке).
 */

/** Разделы, которые ставят строку заголовка в шапку сами (`PageHeaderPortal`). */
const OWN_HEADER_PATHS = ["/tenders", "/users"];

const EXTRA_TITLES: Record<string, string> = {
  "/account": "Учётная запись",
  "/changelog": "История обновлений",
  [WHATS_NEW_PATH]: "Что нового?",
};

export function SectionTitle() {
  const { pathname, search } = useLocation();
  if (OWN_HEADER_PATHS.some((path) => pathname.startsWith(path))) return null;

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
        className="flex min-w-0 shrink-0 items-center"
      >
        <Breadcrumbs
          items={[
            ...(group && group !== title ? [{ id: "group", label: group }] : []),
            { id: "current", label: title, icon: Icon },
          ]}
        />
      </motion.div>
    </AnimatePresence>
  );
}
