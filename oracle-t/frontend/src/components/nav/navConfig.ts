import type { LucideIcon } from "lucide-react";
import {
  Ban,
  BarChart3,
  CheckCircle2,
  CloudDownload,
  MessagesSquare,
  Boxes,
  BrainCircuit,
  Building2,
  KanbanSquare,
  LayoutGrid,
  ScrollText,
  Settings,
  Star,
  Timer,
  Trophy,
  Users as UsersIcon,
} from "lucide-react";

import type { User } from "../../api/types";
import { canOpen } from "../../utils/access";

// Разделы приложения — один список на оба вида меню. Боковая панель показывает пункты
// подряд, шапка — группами с выпадающими подпунктами (`group`). «Что нового?» сюда не
// входит: это не раздел, а отдельный блок (WhatsNewNavItem / WhatsNewPill).

export interface NavItem {
  label: string;
  to: string;
  icon: LucideIcon;
  /** Подпись под пунктом в выпадающем меню шапки. */
  hint: string;
  group: NavGroupKey;
  /** Пункт только выпадающего меню шапки (в боковой панели его заменяет основной раздел). */
  headerOnly?: boolean;
  /** Вложенный пункт боковой панели: `to` родителя, под которым он раскрывается (06.10.2026 —
   * «Релевантные» и «Неактуальные» под «Тендерами», чтобы меню не разрасталось). */
  parent?: string;
  /** Пункт нижнего блока боковой панели — рядом с «Что нового?», а не в списке разделов
   * (23.10.2026, редизайн панели: настройки нужны редко и не должны разрывать группы). */
  sidebarFooter?: boolean;
}

export type NavGroupKey = "tenders" | "market" | "company" | "system";

export const NAV_GROUPS: { key: NavGroupKey; label: string }[] = [
  { key: "tenders", label: "Тендеры" },
  { key: "market", label: "Рынок" },
  { key: "company", label: "Компания" },
  { key: "system", label: "Система" },
];

export const NAV_ITEMS: NavItem[] = [
  { label: "Тендеры", to: "/tenders", icon: KanbanSquare, hint: "Все закупки, отбор и оценка ИИ", group: "tenders" },
  {
    label: "Избранное",
    to: "/tenders?favourites=1",
    icon: Star,
    hint: "Закупки, к которым обещали вернуться",
    group: "tenders",
    headerOnly: true,
  },
  {
    label: "Минутки",
    to: "/tenders?minutes=1",
    icon: Timer,
    hint: "Срок подачи заявок — в день размещения",
    group: "tenders",
  },
  {
    label: "Релевантные",
    to: "/tenders?marked=relevant",
    icon: CheckCircle2,
    hint: "Отмечены специалистами «Релевантна» — общий список",
    group: "tenders",
    parent: "/tenders",
  },
  {
    label: "Неактуальные",
    to: "/tenders?marked=rejected",
    icon: Ban,
    hint: "Отмечены «Неактуально» — уже просмотрены",
    group: "tenders",
    parent: "/tenders",
  },
  {
    // 01.12.2026: закончившиеся закупки и кто в них победил (раздел 148).
    label: "Завершённые",
    to: "/tenders?marked=finished",
    icon: Trophy,
    hint: "Закончившиеся закупки и их победители",
    group: "tenders",
    parent: "/tenders",
  },
  {
    // 15.12.2026: ответы менеджеров на заключение ИИ — администратор проверяет, менеджер видит
    // свои (раздел 197).
    label: "Ответы",
    to: "/tenders/answers",
    icon: MessagesSquare,
    hint: "Ответы менеджеров на заключение ИИ — проверка",
    group: "tenders",
    parent: "/tenders",
  },
  { label: "Аналитика", to: "/analytics", icon: BarChart3, hint: "Динамика, победители, доли", group: "market" },
  { label: "Каталог продукции", to: "/catalog", icon: Boxes, hint: "Модели производителей и Госреестр", group: "market" },
  { label: "Моя компания", to: "/company", icon: Building2, hint: "Профиль, участия и реквизиты", group: "company" },
  { label: "Пользователи", to: "/users", icon: UsersIcon, hint: "Учётные записи и роли", group: "company" },
  // 23.10.2026: «Интеграции» разделены — ИИ отдельным пунктом, внешние сервисы — «Приложения».
  { label: "Модели ИИ", to: "/ai", icon: BrainCircuit, hint: "Ключи моделей и расход токенов", group: "system" },
  { label: "Приложения", to: "/apps", icon: LayoutGrid, hint: "Bitrix24, почта, Rusprofile", group: "system" },
  // 09.11.2026: обновление с GitHub из интерфейса — без входа на сервер (раздел 91).
  { label: "Обновление", to: "/system-update", icon: CloudDownload, hint: "Новая версия с GitHub", group: "system" },
  { label: "Логирование", to: "/logs", icon: ScrollText, hint: "Журнал операций системы", group: "system" },
  { label: "Настройки", to: "/settings", icon: Settings, hint: "Источники, профиль отбора, вид меню", group: "system", sidebarFooter: true },
];

/** Пункты, доступные роли пользователя (`utils/access.ts`). */
export function visibleNavItems(user: User | null | undefined): NavItem[] {
  return NAV_ITEMS.filter((item) => canOpen(user, item.to));
}

/** Вложенные адреса (`/tenders/:id`) подсвечивают свой раздел. Пункт с query в `to`
 * («Минутки» — `/tenders?minutes=1`) активен при этом query и забирает подсветку у пункта
 * того же адреса без query: иначе горели бы оба. */
export function isNavItemActive(item: NavItem, pathname: string, search: string): boolean {
  const [path, query] = item.to.split("?");
  if (query) return pathname === path && search.includes(query);
  if (NAV_ITEMS.some((other) => other.to.startsWith(`${path}?`) && isNavItemActive(other, pathname, search)))
    return false;
  // Подстраница со своим адресом («Тендеры → Ответы») тоже забирает подсветку у родителя.
  if (NAV_ITEMS.some((other) => other.to !== item.to && !other.to.includes("?") && other.to.startsWith(`${path}/`) && (pathname === other.to || pathname.startsWith(`${other.to}/`))))
    return false;
  return pathname === path || pathname.startsWith(`${path}/`);
}
