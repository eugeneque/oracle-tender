import type { User, UserRole } from "../api/types";

/**
 * Доступ ролей к разделам — в одном месте для меню, поиска по разделам и маршрутов (29.10.2026).
 * Тот же доступ сервер проверяет сам (`require_analytics`, `deny_analyst_catalog`): скрыть пункт
 * меню мало, адрес можно набрать руками.
 *
 * Аналитик — «Тендеры» (с «Минутками»), «Аналитика», «Настройки», «Логирование»; «Каталог
 * продукции», «Пользователи», «Моя компания», «Приложения» и «Модели ИИ» ему закрыты.
 * «Аналитика» — только у аналитика и администратора.
 *
 * Менеджер (15.12.2026, раздел 197) — «Тендеры» (с подстраницей «Ответы»), «Каталог продукции» и
 * «Моя компания» только на просмотр, своя учётная запись. «Настройки», «Логирование», «Аналитика»,
 * «Приложения», «Модели ИИ» и «Пользователи» ему закрыты. Что ему можно менять, сервер решает сам
 * (`role_access.MANAGER_WRITES`); здесь — что показывать.
 */

export const ROLE_LABELS: Record<UserRole, string> = {
  admin: "Администратор",
  analyst: "Аналитик",
  user: "Пользователь",
  manager: "Менеджер",
};

export const ROLE_HINTS: Record<UserRole, string> = {
  admin: "Все разделы и управление системой",
  analyst: "Тендеры, Аналитика с рынком ПУ, Настройки, Логирование",
  user: "Тендеры, каталог, компания, приложения — без Аналитики",
  manager: "Тендеры и разбор ИИ (ответы — на проверку администратору), каталог и компания — просмотр",
};

/** Разделы с ограниченным доступом: адрес → роли, которым он открыт. Не перечисленное открыто всем. */
export const SECTION_ROLES: Record<string, UserRole[]> = {
  "/analytics": ["admin", "analyst"],
  "/catalog": ["admin", "user", "manager"],
  "/company": ["admin", "user", "manager"],
  "/apps": ["admin", "user"],
  // Ответы менеджеров: администратор их проверяет, менеджер видит свои (раздел 197).
  "/tenders/answers": ["admin", "manager"],
  "/settings": ["admin", "user", "analyst"],
  "/logs": ["admin", "user", "analyst"],
  "/users": ["admin"],
  "/ai": ["admin"],
  "/system-update": ["admin"],
};

export function canOpen(user: User | null | undefined, to: string): boolean {
  const path = to.split("?")[0];
  const section = Object.keys(SECTION_ROLES).find((prefix) => path === prefix || path.startsWith(`${prefix}/`));
  return !section || (!!user && SECTION_ROLES[section].includes(user.role));
}

/** Менеджер: правка закрыта в «Каталоге», «Моей компании», матрице, этапах и отметках (раздел 197). */
export function isManager(user: User | null | undefined): boolean {
  return user?.role === "manager";
}

/** Подсказка на заблокированном действии менеджера. */
export const MANAGER_LOCK_HINT = "Только просмотр — роль «Менеджер»";
