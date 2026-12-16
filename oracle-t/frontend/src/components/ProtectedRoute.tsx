import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { useAuth } from "../context/useAuth";
import type { UserRole } from "../api/types";
import { canOpen } from "../utils/access";

export function ProtectedRoute({
  children,
  requireRole,
  section,
}: {
  children: ReactNode;
  requireRole?: UserRole;
  /** Адрес раздела: доступ по ролям из `utils/access.ts`. */
  section?: string;
}) {
  const { user, isLoading } = useAuth();
  const location = useLocation();

  if (isLoading) {
    // Проверка сессии — доли секунды: мелькавшее «Загрузка…» только дёргало экран (10.12.2026).
    return <div aria-busy className="h-screen" />;
  }
  if (!user) {
    // Присланная ссылка на закупку (раздел 202) не теряется на входе: адрес уходит в `next`, и после
    // входа человек попадает туда, куда шёл, а не в общий список. В адресе, а не в state истории —
    // чтобы пережил обновление страницы входа.
    const target = `${location.pathname}${location.search}${location.hash}`;
    const keep = target !== "/" && target !== "/tenders";
    return <Navigate to={keep ? `/login?next=${encodeURIComponent(target)}` : "/login"} replace />;
  }
  if ((requireRole && user.role !== requireRole) || (section && !canOpen(user, section))) {
    return <Navigate to="/tenders" replace />;
  }
  return <>{children}</>;
}
