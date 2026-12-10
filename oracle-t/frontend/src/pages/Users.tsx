import { useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Ban, CheckCircle2, Eye, EyeOff, KeyRound, Pencil, Trash2, UserPlus, Users as UsersIcon } from "lucide-react";

import { ApiError, api } from "../api/client";
import type { User, UserRole } from "../api/types";
import { AppShell } from "../components/AppShell";
import { UserAvatar } from "../components/UserAvatar";
import { Breadcrumbs } from "../components/board/Breadcrumbs";
import { Button } from "../components/board/Button";
import { Chip, StatusDot } from "../components/board/Chip";
import { Drawer, DrawerBody, DrawerFooter, DrawerHeader } from "../components/board/Drawer";
import { confirmAction, toast } from "../components/board/Feedback";
import { Field, Input, Select } from "../components/board/Field";
import type { SelectOption } from "../components/board/Field";
import { RowMenu } from "../components/board/Menu";
import type { RowMenuItem } from "../components/board/Menu";
import { SearchField } from "../components/board/SearchField";
import { Banner, EmptyState } from "../components/board/Surface";
import { Pagination, TableFrame, Td, Th, THead, Tr } from "../components/board/Table";
import { NAV_ITEMS } from "../components/nav/navConfig";
import { PageHeaderPortal } from "../components/nav/PageHeaderSlot";
import { useAuth } from "../context/useAuth";
import { ROLE_HINTS, ROLE_LABELS } from "../utils/access";
import { formatDate, plural } from "../utils/format";

/**
 * «Пользователи» на BoardUI (10.12.2026) — в одном стиле с «Тендерами»: заголовок и действие в шапке,
 * поиск над таблицей, таблица BoardUI по 10 строк со страницами. Добавление, правка и смена пароля —
 * в боковой панели (таблица остаётся перед глазами), действия строки — в меню «⋯» со значками, а не
 * рядом кнопок в каждой строке.
 */

const PAGE_SIZE = 10;
const ROLES: UserRole[] = ["user", "analyst", "admin"];
// Подсказка роли — под полем, а не в пунктах: `Select` BoardUI показывает выбранный пункт целиком, и
// с подсказкой кнопка становилась двухэтажной.
const ROLE_OPTIONS: SelectOption<UserRole>[] = ROLES.map((role) => ({ id: role, label: ROLE_LABELS[role] }));

function RoleSelect({ value, onChange, lockedReason }: { value: UserRole; onChange: (role: UserRole) => void; lockedReason?: string }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Select label="Роль" value={value} onChange={onChange} options={ROLE_OPTIONS} isDisabled={Boolean(lockedReason)} />
      <span className="text-xs text-zinc-500">{lockedReason ?? `Доступ: ${ROLE_HINTS[value]}`}</span>
    </div>
  );
}
const ROLE_CHIP: Record<UserRole, "purple" | "blue" | "neutral"> = { admin: "purple", analyst: "blue", user: "neutral" };

const errorText = (err: unknown, fallback: string) => (err instanceof ApiError ? err.message : fallback);

type Panel = { kind: "create" } | { kind: "edit"; user: User } | { kind: "password"; user: User } | null;

/** Пароль с кнопкой «показать»: администратор задаёт его за пользователя и должен видеть, что вводит. */
function PasswordInput({
  value,
  onChange,
  autoFocus,
  placeholder = "Не меньше 8 символов",
}: {
  value: string;
  onChange: (value: string) => void;
  autoFocus?: boolean;
  placeholder?: string;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="relative">
      <Input
        type={visible ? "text" : "password"}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        minLength={8}
        required
        autoFocus={autoFocus}
        autoComplete="new-password"
        className="pr-10"
      />
      <button
        type="button"
        onClick={() => setVisible((v) => !v)}
        aria-label={visible ? "Скрыть пароль" : "Показать пароль"}
        className="absolute right-1.5 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-zinc-500 transition-colors hover:bg-white/[0.06] hover:text-zinc-200"
      >
        {visible ? <EyeOff size={15} /> : <Eye size={15} />}
      </button>
    </div>
  );
}

/** Строка «кто это» в шапке панели правки — чтобы не перепутать, чью запись меняешь. */
function UserBadge({ user }: { user: User }) {
  return (
    <div className="mb-5 flex items-center gap-3 rounded-xl border border-white/[0.06] bg-white/[0.02] p-3">
      <UserAvatar user={user} size="sm" />
      <div className="min-w-0">
        <div className="truncate text-sm text-zinc-100">{user.full_name}</div>
        <div className="truncate text-xs text-zinc-500">{user.username}</div>
      </div>
    </div>
  );
}

function CreateUserForm({ onCreated, onClose }: { onCreated: (user: User) => void; onClose: () => void }) {
  const [username, setUsername] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<UserRole>("user");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const created = await api.post<User>("/users", { username: username.trim(), password, full_name: fullName.trim(), role });
      onCreated(created);
      toast(`Пользователь «${created.full_name}» добавлен`);
      onClose();
    } catch (err) {
      setError(errorText(err, "Не удалось создать пользователя"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-1 flex-col">
      <DrawerBody className="space-y-4">
        {error && <Banner tone="error">{error}</Banner>}
        <Field label="ФИО">
          <Input value={fullName} onChange={(e) => setFullName(e.target.value)} placeholder="Иванов Иван Иванович" required autoFocus />
        </Field>
        <Field label="Логин" hint="Не меньше 3 символов — с ним пользователь входит в систему">
          <Input value={username} onChange={(e) => setUsername(e.target.value)} minLength={3} required autoComplete="off" />
        </Field>
        <Field label="Пароль" hint="Передайте его пользователю — позже пароль можно сменить в меню «⋯»">
          <PasswordInput value={password} onChange={setPassword} />
        </Field>
        <RoleSelect value={role} onChange={setRole} />
      </DrawerBody>
      <DrawerFooter>
        <Button variant="ghost" onClick={onClose} disabled={busy}>
          Отмена
        </Button>
        <Button type="submit" variant="primary" icon={UserPlus} busy={busy}>
          Добавить
        </Button>
      </DrawerFooter>
    </form>
  );
}

function EditUserForm({
  user,
  roleLockedReason,
  onSaved,
  onClose,
}: {
  user: User;
  roleLockedReason?: string;
  onSaved: (user: User) => void;
  onClose: () => void;
}) {
  const [fullName, setFullName] = useState(user.full_name);
  const [role, setRole] = useState<UserRole>(user.role);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const changed = fullName.trim() !== user.full_name || role !== user.role;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!changed) return onClose();
    setError(null);
    setBusy(true);
    try {
      const payload: { full_name?: string; role?: UserRole } = {};
      if (fullName.trim() !== user.full_name) payload.full_name = fullName.trim();
      if (role !== user.role) payload.role = role;
      onSaved(await api.patch<User>(`/users/${user.id}`, payload));
      toast("Изменения сохранены");
      onClose();
    } catch (err) {
      setError(errorText(err, "Не удалось сохранить изменения"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-1 flex-col">
      <DrawerBody className="space-y-4">
        <UserBadge user={user} />
        {error && <Banner tone="error">{error}</Banner>}
        <Field label="ФИО">
          <Input value={fullName} onChange={(e) => setFullName(e.target.value)} required autoFocus />
        </Field>
        <Field label="Логин" hint="Логин не меняется: под ним записаны действия в журнале">
          <Input value={user.username} disabled readOnly />
        </Field>
        <RoleSelect value={role} onChange={setRole} lockedReason={roleLockedReason} />
      </DrawerBody>
      <DrawerFooter>
        <Button variant="ghost" onClick={onClose} disabled={busy}>
          Отмена
        </Button>
        <Button type="submit" variant="primary" busy={busy} disabled={!changed || !fullName.trim()}>
          Сохранить
        </Button>
      </DrawerFooter>
    </form>
  );
}

function PasswordForm({ user, isSelf, onClose }: { user: User; isSelf: boolean; onClose: () => void }) {
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mismatch = repeat.length > 0 && repeat !== password;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (password !== repeat) return setError("Пароли не совпадают");
    setError(null);
    setBusy(true);
    try {
      await api.post<User>(`/users/${user.id}/password`, { password });
      toast(`Пароль пользователя «${user.full_name}» изменён`);
      onClose();
    } catch (err) {
      setError(errorText(err, "Не удалось сменить пароль"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-1 flex-col">
      <DrawerBody className="space-y-4">
        <UserBadge user={user} />
        {error && <Banner tone="error">{error}</Banner>}
        <Field label="Новый пароль">
          <PasswordInput value={password} onChange={setPassword} autoFocus />
        </Field>
        <Field label="Повторите пароль" error={mismatch ? "Пароли не совпадают" : undefined}>
          <PasswordInput value={repeat} onChange={setRepeat} placeholder="Ещё раз" />
        </Field>
        <p className="text-xs text-zinc-500">
          {isSelf
            ? "Это ваша учётная запись: после смены входите с новым паролем."
            : "Старый пароль перестанет подходить сразу. Сообщите новый пользователю."}
        </p>
      </DrawerBody>
      <DrawerFooter>
        <Button variant="ghost" onClick={onClose} disabled={busy}>
          Отмена
        </Button>
        <Button type="submit" variant="primary" icon={KeyRound} busy={busy} disabled={password.length < 8 || password !== repeat}>
          Сменить пароль
        </Button>
      </DrawerFooter>
    </form>
  );
}

export function UsersPage() {
  const { user: me } = useAuth();
  const [users, setUsers] = useState<User[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  // id строки, по которой идёт запрос, — чтобы не нажать дважды.
  const [busyId, setBusyId] = useState<string | null>(null);
  const [panel, setPanel] = useState<Panel>(null);
  // Панель закрывается с анимацией: содержимое держим до конца выезда, иначе она опустеет на глазах.
  const [panelOpen, setPanelOpen] = useState(false);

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

  // Последнего активного администратора нельзя понизить, заблокировать или удалить — иначе
  // доступ к этому разделу вернёт только `reset_admin.py` на сервере. Бэкенд проверяет то же.
  const activeAdmins = users.filter((u) => u.role === "admin" && u.is_active).length;
  const isLastAdmin = (user: User) => user.role === "admin" && user.is_active && activeAdmins <= 1;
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

  const openPanel = (next: Exclude<Panel, null>) => {
    setPanel(next);
    setPanelOpen(true);
  };
  const closePanel = () => setPanelOpen(false);

  const replaceUser = (updated: User) => setUsers((prev) => prev.map((u) => (u.id === updated.id ? updated : u)));

  const toggleActive = async (user: User) => {
    setBusyId(user.id);
    try {
      const action = user.is_active ? "block" : "unblock";
      replaceUser(await api.post<User>(`/users/${user.id}/${action}`));
      toast(user.is_active ? `«${user.full_name}» заблокирован` : `«${user.full_name}» снова может войти`);
    } catch (err) {
      toast(errorText(err, "Не удалось изменить статус пользователя"), "error");
    } finally {
      setBusyId(null);
    }
  };

  /** Удаление необратимо и освобождает логин (замечание 28.10.2026) — поэтому окно с объяснением,
   * что останется в системе, а не `window.confirm`. */
  const deleteUser = async (user: User) => {
    const ok = await confirmAction({
      title: `Удалить «${user.full_name}»?`,
      tone: "danger",
      confirmLabel: "Удалить навсегда",
      description: (
        <ul className="space-y-1.5">
          <li>• Учётная запись и логин «{user.username}» удаляются, войти под ним больше нельзя.</li>
          <li>• Логин освободится — его можно будет выдать заново.</li>
          <li>• Журнал, история тендеров и личные профили отбора останутся, но без подписи автора.</li>
          <li>• Действие нельзя отменить. Чтобы просто закрыть доступ — заблокируйте.</li>
        </ul>
      ),
    });
    if (!ok) return;
    setBusyId(user.id);
    try {
      await api.delete<void>(`/users/${user.id}`);
      setUsers((prev) => prev.filter((u) => u.id !== user.id));
      toast(`Пользователь «${user.full_name}» удалён`);
    } catch (err) {
      toast(errorText(err, "Не удалось удалить пользователя"), "error");
    } finally {
      setBusyId(null);
    }
  };

  const menuItems = (user: User): RowMenuItem[] => {
    const isSelf = user.id === me?.id;
    const locked = isSelf || isLastAdmin(user) || busyId === user.id;
    const items: RowMenuItem[] = [{ id: "edit", label: "Изменить данные и роль", icon: Pencil, onAction: () => openPanel({ kind: "edit", user }) }];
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

  const roleLockedReason = (user: User) =>
    user.id === me?.id
      ? "Свою роль администратор не меняет — попросите другого администратора"
      : isLastAdmin(user)
        ? "Последний активный администратор — сначала назначьте другого"
        : undefined;

  const panelTitle = panel?.kind === "create" ? "Новый пользователь" : panel?.kind === "edit" ? "Изменить пользователя" : "Смена пароля";

  return (
    <AppShell>
      <div className="flex h-full flex-col px-6 pb-4 pt-4">
        <PageHeaderPortal>
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <Breadcrumbs
              items={[
                { id: "users", label: "Пользователи", icon: NAV_ITEMS.find((item) => item.to === "/users")?.icon ?? UsersIcon },
              ]}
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

        <div className="mb-3 flex shrink-0 items-center gap-2">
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

        {/* Не `flex-1`: при коротком списке страницы прижаты к таблице, а не к низу окна. */}
        <div className="min-h-0 shrink overflow-auto">
          <TableFrame busy={isLoading && users.length > 0}>
            <colgroup>
              <col />
              <col className="w-[30%]" />
              <col className="w-[14%]" />
              <col className="w-[12%]" />
              <col className="w-12" />
            </colgroup>
            <THead>
              <tr>
                <Th>Пользователь</Th>
                <Th>Роль</Th>
                <Th>Статус</Th>
                <Th>Добавлен</Th>
                <Th aria-label="Действия" />
              </tr>
            </THead>
            <tbody>
              {isLoading && users.length === 0 ? (
                <tr>
                  <Td colSpan={5} className="text-zinc-500">
                    Загрузка…
                  </Td>
                </tr>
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
                    <Tr key={user.id} className={busyId === user.id ? "opacity-60" : undefined}>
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
                          <span className="hidden truncate text-[11px] text-zinc-500 xl:inline">{ROLE_HINTS[user.role]}</span>
                        </div>
                      </Td>
                      <Td>
                        <StatusDot color={user.is_active ? "green" : "red"}>{user.is_active ? "Активен" : "Заблокирован"}</StatusDot>
                      </Td>
                      <Td className="whitespace-nowrap tabular-nums text-zinc-500">{formatDate(user.created_at)}</Td>
                      <Td align="right">
                        <RowMenu label={`Действия: ${user.full_name}`} items={menuItems(user)} />
                      </Td>
                    </Tr>
                  );
                })
              )}
            </tbody>
          </TableFrame>
        </div>

        {!isLoading && filtered.length > 0 && (
          <div className="shrink-0 px-2">
            <Pagination page={currentPage} pageSize={PAGE_SIZE} total={filtered.length} onPage={setPage} />
          </div>
        )}
      </div>

      <Drawer isOpen={panelOpen} onOpenChange={setPanelOpen} size="md" label={panelTitle} isDismissable={false}>
        {(close) =>
          panel && (
            <>
              <DrawerHeader
                title={panelTitle}
                description={
                  panel.kind === "create"
                    ? "Учётная запись для входа в систему"
                    : panel.kind === "edit"
                      ? "ФИО и права доступа"
                      : "Новый пароль для входа"
                }
                onClose={close}
              />
              {panel.kind === "create" ? (
                <CreateUserForm onCreated={(created) => setUsers((prev) => [...prev, created])} onClose={closePanel} />
              ) : panel.kind === "edit" ? (
                <EditUserForm key={panel.user.id} user={panel.user} roleLockedReason={roleLockedReason(panel.user)} onSaved={replaceUser} onClose={closePanel} />
              ) : (
                <PasswordForm key={panel.user.id} user={panel.user} isSelf={panel.user.id === me?.id} onClose={closePanel} />
              )}
            </>
          )
        }
      </Drawer>
    </AppShell>
  );
}
