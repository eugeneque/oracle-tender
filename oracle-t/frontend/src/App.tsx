import { Suspense, lazy } from "react";
import type { ComponentType } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { AuthProvider } from "./context/AuthContext";
import { AppLayout } from "./components/AppShell";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { WHATS_NEW_PATH } from "./components/nav/WhatsNew";
import { LoginPage } from "./pages/Login";
import { TendersPage } from "./pages/Tenders";

/**
 * Страницы — отдельными файлами сборки (10.12.2026): раньше всё приложение было одним файлом на 2 МБ, и
 * вход на «Тендеры» тянул «Аналитику», «Каталог», Wiki и настройки целиком. Сразу грузятся только вход и
 * «Тендеры» — первая страница после входа; остальные — при первом переходе (пока едут — заглушки
 * Skeleton в каркасе, `AppLayout`).
 */
const page = <K extends string>(load: () => Promise<Record<K, ComponentType>>, name: K) =>
  lazy(() => load().then((module) => ({ default: module[name] })));

const AccountPage = page(() => import("./pages/Account"), "AccountPage");
const AnswersPage = page(() => import("./pages/Answers"), "AnswersPage");
const AiSettingsPage = page(() => import("./pages/AiSettings"), "AiSettingsPage");
const AnalyticsPage = page(() => import("./pages/Analytics"), "AnalyticsPage");
const CatalogPage = page(() => import("./pages/Catalog"), "CatalogPage");
const ChangelogPage = page(() => import("./pages/Changelog"), "ChangelogPage");
const CompanyPage = page(() => import("./pages/Company"), "CompanyPage");
const HomePage = page(() => import("./pages/Home"), "HomePage");
const LogsPage = page(() => import("./pages/Logs"), "LogsPage");
const SettingsPage = page(() => import("./pages/Settings"), "SettingsPage");
const SystemUpdatePage = page(() => import("./pages/SystemUpdate"), "SystemUpdatePage");
const TenderFullPage = page(() => import("./pages/TenderFull"), "TenderFullPage");
const UsersPage = page(() => import("./pages/Users"), "UsersPage");
const UserDetailPage = page(() => import("./pages/UserDetail"), "UserDetailPage");
const WikiArticlePage = page(() => import("./pages/Wiki"), "WikiArticlePage");
const WikiPage = page(() => import("./pages/Wiki"), "WikiPage");
const AppDetailPage = page(() => import("./pages/Apps"), "AppDetailPage");
const AppsPage = page(() => import("./pages/Apps"), "AppsPage");
const LegacyIntegrationsRedirect = page(() => import("./pages/Apps"), "LegacyIntegrationsRedirect");

export default function App() {
  return (
    <AuthProvider>
      {/* Страницы вне каркаса (Wiki) ждут свой файл здесь; страницы каркаса — в `AppLayout`, с заглушками. */}
      <Suspense fallback={<div aria-busy className="h-screen" />}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        {/* Сова Wiki (19.11.2026) — база знаний со своей шапкой, вне каркаса с боковой панелью;
            открыта любой роли, но только вошедшему. */}
        <Route path="/wiki" element={<ProtectedRoute><WikiPage /></ProtectedRoute>} />
        <Route path="/wiki/:slug" element={<ProtectedRoute><WikiArticlePage /></ProtectedRoute>} />
        {/* Каркас с меню — общий для всех страниц и не пересоздаётся при переходах. */}
        <Route
          element={
            <ProtectedRoute>
              <AppLayout />
            </ProtectedRoute>
          }
        >
          {/* Первой всегда открываются тендеры (28.09.2026); «Что нового?» — отдельный адрес. */}
          <Route path="/" element={<Navigate to="/tenders" replace />} />
          <Route path={WHATS_NEW_PATH} element={<HomePage />} />
          <Route path="/tenders" element={<TendersPage />} />
          {/* Ответы менеджеров (раздел 197) — статичный адрес главнее `/tenders/:tenderId`. */}
          <Route
            path="/tenders/answers"
            element={<ProtectedRoute section="/tenders/answers"><AnswersPage /></ProtectedRoute>}
          />
          <Route path="/tenders/:tenderId" element={<TenderFullPage />} />
          <Route path="/account" element={<AccountPage />} />
          <Route path="/analytics" element={<ProtectedRoute section="/analytics"><AnalyticsPage /></ProtectedRoute>} />
          <Route path="/catalog" element={<ProtectedRoute section="/catalog"><CatalogPage /></ProtectedRoute>} />
          <Route
            path="/users"
            element={
              <ProtectedRoute requireRole="admin">
                <UsersPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/users/:userId"
            element={
              <ProtectedRoute requireRole="admin">
                <UserDetailPage />
              </ProtectedRoute>
            }
          />
          <Route path="/company" element={<ProtectedRoute section="/company"><CompanyPage /></ProtectedRoute>} />
          {/* «Интеграции» разделены 23.10.2026: внешние сервисы — «Приложения», ИИ — свой раздел. */}
          <Route path="/apps" element={<ProtectedRoute section="/apps"><AppsPage /></ProtectedRoute>} />
          <Route path="/apps/:appKey" element={<ProtectedRoute section="/apps"><AppDetailPage /></ProtectedRoute>} />
          <Route
            path="/ai"
            element={
              <ProtectedRoute requireRole="admin">
                <AiSettingsPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/system-update"
            element={
              <ProtectedRoute requireRole="admin">
                <SystemUpdatePage />
              </ProtectedRoute>
            }
          />
          <Route path="/integrations" element={<LegacyIntegrationsRedirect />} />
          <Route path="/logs" element={<ProtectedRoute section="/logs"><LogsPage /></ProtectedRoute>} />
          <Route path="/settings" element={<ProtectedRoute section="/settings"><SettingsPage /></ProtectedRoute>} />
          <Route path="/changelog" element={<ChangelogPage />} />
        </Route>
        <Route path="*" element={<Navigate to="/tenders" replace />} />
      </Routes>
      </Suspense>
    </AuthProvider>
  );
}
