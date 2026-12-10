import type { ReactNode } from "react";
import { Navigate } from "react-router-dom";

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

  if (isLoading) {
    // Проверка сессии — доли секунды: мелькавшее «Загрузка…» только дёргало экран (10.12.2026).
    return <div aria-busy className="h-screen" />;
  }
  if (!user) {
    return <Navigate to="/login" replace />;
  }
  if ((requireRole && user.role !== requireRole) || (section && !canOpen(user, section))) {
    return <Navigate to="/tenders" replace />;
  }
  return <>{children}</>;
}
