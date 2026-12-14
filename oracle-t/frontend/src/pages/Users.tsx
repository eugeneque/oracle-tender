import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Ban, CheckCircle2, FileDown, KeyRound, Pencil, SquareArrowOutUpRight, Trash2, UserPlus, Users as UsersIcon } from "lucide-react";

import { api } from "../api/client";
import type { User } from "../api/types";
import { AppShell } from "../components/AppShell";
import { UserAvatar } from "../components/UserAvatar";
import { Breadcrumbs } from "../components/board/Breadcrumbs";
import { Button } from "../components/board/Button";
import { Chip, StatusDot } from "../components/board/Chip";
import { RowMenu } from "../components/board/Menu";
import type { RowMenuItem } from "../components/board/Menu";
import { SearchField } from "../components/board/SearchField";
import { Banner, EmptyState } from "../components/board/Surface";
import { SkeletonTableRows } from "../components/board/Skeleton";
import { Pagination, TableFrame, Td, Th, THead, Tr } from "../components/board/Table";
import { NAV_ITEMS } from "../components/nav/navConfig";
import { PageHeaderPortal } from "../components/nav/PageHeaderSlot";
import { ActivityHeatmapCard } from "../components/users/ActivityHeatmapCard";
import { UserDrawer } from "../components/users/UserForms";
import type { UserPanel } from "../components/users/UserForms";
import { UserReportDialog } from "../components/users/UserReportDialog";
import {
  ROLE_CHIP,
  deleteUserWithConfirm,
  errorText,
  formatSeen,
  isLastActiveAdmin,
  roleLockedReason,
  toggleUserActive,
} from "../components/users/userMeta";
import { useAuth } from "../context/useAuth";
import { ROLE_HINTS, ROLE_LABELS } from "../utils/access";
import { plural } from "../utils/format";

/**
 * «Пользователи» на BoardUI (10.12.2026) — в одном стиле с «Тендерами»: заголовок и действие в шапке,
 * поиск над таблицей, таблица BoardUI по 10 строк со страницами. Добавление, правка и смена пароля —
 * в боковой панели, действия строки — в меню «⋯». Над таблицей — тепловая карта «когда работают»,
 * строка открывает страницу пользователя с его активностью (раздел 181).
 */

const PAGE_SIZE = 10;

export function UsersPage() {
  const { user: me } = useAuth();
  const navigate = useNavigate();
  const [users, setUsers] = useState<User[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  // id строки, по которой идёт запрос, — чтобы не нажать дважды.
  const [busyId, setBusyId] = useState<string | null>(null);
  const [panel, setPanel] = useState<UserPanel | null>(null);
  // Панель закрывается с анимацией: содержимое держим до конца выезда, иначе она опустеет на глазах.
  const [panelOpen, setPanelOpen] = useState(false);
  const [reportFor, setReportFor] = useState<User | null>(null);

  const loadUsers = async () => {
    setIsLoading(true);
    try {
      setUsers(await api.get<User[]>("/users"));
      setLoadError(null);
    } catch (err) {
      setLoadError(errorText(err, "Не удалось загрузить пользователей"));
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    void loadUsers();
  }, []);

  const blockedCount = users.filter((u) => !u.is_active).length;

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return users;
    return users.filter((u) => u.full_name.toLowerCase().includes(q) || u.username.toLowerCase().includes(q));
  }, [users, query]);

  // Удалили последнего на странице или сузили поиск — страница не должна остаться пустой.
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount - 1);
  const pageRows = filtered.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE);

  const openPanel = (next: UserPanel) => {
    setPanel(next);
    setPanelOpen(true);
  };

  const replaceUser = (updated: User) => setUsers((prev) => prev.map((u) => (u.id === updated.id ? updated : u)));

  const toggleActive = async (user: User) => {
    setBusyId(user.id);
    const updated = await toggleUserActive(user);
    if (updated) replaceUser(updated);
    setBusyId(null);
  };

  const deleteUser = async (user: User) => {
    setBusyId(user.id);
    if (await deleteUserWithConfirm(user)) setUsers((prev) => prev.filter((u) => u.id !== user.id));
    setBusyId(null);
  };

  const menuItems = (user: User): RowMenuItem[] => {
    const isSelf = user.id === me?.id;
    const locked = isSelf || isLastActiveAdmin(user, users) || busyId === user.id;
    const items: RowMenuItem[] = [
      { id: "open", label: "Открыть профиль", icon: SquareArrowOutUpRight, onAction: () => navigate(`/users/${user.id}`) },
      { id: "report", label: "Скачать отчёт PDF", icon: FileDown, onAction: () => setReportFor(user) },
      { id: "edit", label: "Изменить данные и роль", icon: Pencil, onAction: () => openPanel({ kind: "edit", user }) },
    ];
    // Пароль системного администратора — только в `.env` и `reset_admin.py`: пункта нет вовсе.
    if (!user.is_system) {
      items.push({ id: "password", label: "Сменить пароль", icon: KeyRound, onAction: () => openPanel({ kind: "password", user }) });
    }
    items.push(
      user.is_active
        ? { id: "block", label: "Заблокировать", icon: Ban, disabled: locked, onAction: () => void toggleActive(user) }
        : { id: "unblock", label: "Разблокировать", icon: CheckCircle2, disabled: busyId === user.id, onAction: () => void toggleActive(user) },
      { id: "delete", label: "Удалить", icon: Trash2, tone: "danger", disabled: locked, onAction: () => void deleteUser(user) },
    );
    return items;
  };

  return (
    <AppShell>
      <div className="h-full overflow-auto px-6 pb-4 pt-4">
        <PageHeaderPortal>
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <Breadcrumbs
              items={[{ id: "users", label: "Пользователи", icon: NAV_ITEMS.find((item) => item.to === "/users")?.icon ?? UsersIcon }]}
              size="lg"
              className="shrink-0"
            />
            {/* Счётчик — как «N закупок» у «Тендеров»; заблокированные — красной меткой, как скрытые отбором. */}
            {!isLoading && (
              <span className="flex min-w-0 items-center gap-2 text-sm text-zinc-400">
                <span className="flex items-baseline gap-1.5">
                  <span className="font-medium tabular-nums text-zinc-100">{users.length}</span>
                  {plural(users.length, "пользователь", "пользователя", "пользователей")}
                </span>
                {blockedCount > 0 && (
                  <Chip color="red" title="Заблокированы — войти не могут">
                    <Ban size={11} aria-hidden />
                    {blockedCount} заблок.
                  </Chip>
                )}
              </span>
            )}
            <div className="ml-auto flex shrink-0 items-center gap-2">
              <Button size="sm" variant="primary" icon={UserPlus} onClick={() => openPanel({ kind: "create" })}>
                <span className="header-label">Добавить пользователя</span>
              </Button>
            </div>
          </div>
        </PageHeaderPortal>

        <div className="mb-4">
          <ActivityHeatmapCard />
        </div>

        <div className="mb-3 flex items-center gap-2">
          <SearchField
            label="Поиск пользователей"
            value={query}
            onChange={(value) => {
              setQuery(value);
              setPage(0);
            }}
            placeholder="Имя или логин"
            className="min-w-0 flex-1"
          />
        </div>

        {loadError && (
          <div className="mb-3">
            <Banner
              tone="error"
              action={
                <Button size="sm" onClick={() => void loadUsers()}>
                  Повторить
                </Button>
              }
            >
              {loadError}
            </Banner>
          </div>
        )}

        <TableFrame busy={isLoading && users.length > 0}>
          <colgroup>
            <col />
            <col className="w-[30%]" />
            <col className="w-[12%]" />
            <col className="w-[15%]" />
            <col className="w-12" />
          </colgroup>
          <THead>
            <tr>
              <Th>Пользователь</Th>
              <Th>Роль</Th>
              <Th>Статус</Th>
              <Th>Последний заход</Th>
              <Th aria-label="Действия" />
            </tr>
          </THead>
          <tbody>
            {isLoading && users.length === 0 ? (
              <SkeletonTableRows rows={10} columns={5} avatar />
            ) : pageRows.length === 0 ? (
              <tr>
                <td colSpan={5}>
                  <EmptyState
                    icon={UsersIcon}
                    title={query ? "Никого не нашлось" : "Пользователей нет"}
                    description={query ? "Проверьте написание имени или логина" : undefined}
                  />
                </td>
              </tr>
            ) : (
              pageRows.map((user) => {
                const isSelf = user.id === me?.id;
                return (
                  <Tr
                    key={user.id}
                    interactive
                    onClick={() => navigate(`/users/${user.id}`)}
                    className={busyId === user.id ? "opacity-60" : undefined}
                  >
                    <Td>
                      <div className="flex min-w-0 items-center gap-2.5">
                        <UserAvatar user={user} size="xs" />
                        <div className="min-w-0">
                          <div className="flex min-w-0 items-center gap-1.5">
                            <span className="truncate font-medium text-zinc-100">{user.full_name}</span>
                            {isSelf && <Chip size="sm">вы</Chip>}
                            {user.is_system && (
                              <Chip size="sm" color="amber" title="Создан при установке; пароль — в .env на сервере">
                                системный
                              </Chip>
                            )}
                          </div>
                          <div className="truncate text-[11px] text-zinc-500">{user.username}</div>
                        </div>
                      </div>
                    </Td>
                    <Td>
                      <div className="flex min-w-0 items-center gap-2" title={ROLE_HINTS[user.role]}>
                        <Chip color={ROLE_CHIP[user.role]}>{ROLE_LABELS[user.role]}</Chip>
                        <span className="hidden truncate text-[11px] text-zinc-500 2xl:inline">{ROLE_HINTS[user.role]}</span>
                      </div>
                    </Td>
                    <Td>
                      <StatusDot color={user.is_active ? "green" : "red"}>{user.is_active ? "Активен" : "Заблокирован"}</StatusDot>
                    </Td>
                    <Td className="whitespace-nowrap tabular-nums text-zinc-400">
                      {formatSeen(user.last_seen_at) ?? <span className="text-zinc-600">не заходил</span>}
                    </Td>
                    {/* Щелчок по меню не открывает страницу пользователя. */}
                    <Td align="right" onClick={(event) => event.stopPropagation()}>
                      <RowMenu label={`Действия: ${user.full_name}`} items={menuItems(user)} />
                    </Td>
                  </Tr>
                );
              })
            )}
          </tbody>
        </TableFrame>

        {!isLoading && filtered.length > 0 && (
          <div className="px-2">
            <Pagination page={currentPage} pageSize={PAGE_SIZE} total={filtered.length} onPage={setPage} />
          </div>
        )}
      </div>

      <UserReportDialog user={reportFor} onClose={() => setReportFor(null)} />
      <UserDrawer
        panel={panel}
        isOpen={panelOpen}
        onOpenChange={setPanelOpen}
        meId={me?.id}
        roleLockedReason={(user) => roleLockedReason(user, me?.id, isLastActiveAdmin(user, users))}
        onCreated={(created) => setUsers((prev) => [...prev, created])}
        onSaved={replaceUser}
      />
    </AppShell>
  );
}
