import { useState } from "react";
import type { FormEvent } from "react";
import { Eye, EyeOff, KeyRound, UserPlus } from "lucide-react";

import { api } from "../../api/client";
import type { User, UserRole } from "../../api/types";
import { UserAvatar } from "../UserAvatar";
import { Button } from "../board/Button";
import { Drawer, DrawerBody, DrawerFooter, DrawerHeader } from "../board/Drawer";
import { toast } from "../board/Feedback";
import { Field, Input, Select } from "../board/Field";
import type { SelectOption } from "../board/Field";
import { Banner } from "../board/Surface";
import { ROLE_HINTS, ROLE_LABELS } from "../../utils/access";
import { errorText } from "./userMeta";

/**
 * Панели «Пользователей» (10.12.2026): добавление, правка ФИО и роли, смена пароля — общие для списка
 * и страницы пользователя (раздел 181).
 */

const ROLES: UserRole[] = ["user", "manager", "tender_specialist", "analyst", "admin"];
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

/** Пароль с кнопкой «показать»: администратор задаёт его за пользователя и должен видеть, что вводит. */
export function PasswordInput({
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
export function UserBadge({ user }: { user: User }) {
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

export function CreateUserForm({ onCreated, onClose }: { onCreated: (user: User) => void; onClose: () => void }) {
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

export function EditUserForm({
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

export function PasswordForm({ user, isSelf, onClose }: { user: User; isSelf: boolean; onClose: () => void }) {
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

export type UserPanel = { kind: "create" } | { kind: "edit"; user: User } | { kind: "password"; user: User };

const PANEL_TEXT: Record<UserPanel["kind"], [string, string]> = {
  create: ["Новый пользователь", "Учётная запись для входа в систему"],
  edit: ["Изменить пользователя", "ФИО и права доступа"],
  password: ["Смена пароля", "Новый пароль для входа"],
};

/** Боковая панель с одной из форм. Содержимое держим до конца выезда — `panel` не сбрасывается при закрытии. */
export function UserDrawer({
  panel,
  isOpen,
  onOpenChange,
  meId,
  roleLockedReason,
  onCreated,
  onSaved,
}: {
  panel: UserPanel | null;
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  meId: string | undefined;
  roleLockedReason?: (user: User) => string | undefined;
  onCreated?: (user: User) => void;
  onSaved: (user: User) => void;
}) {
  const close = () => onOpenChange(false);
  const [title, description] = panel ? PANEL_TEXT[panel.kind] : ["", ""];
  return (
    <Drawer isOpen={isOpen} onOpenChange={onOpenChange} size="md" label={title} isDismissable={false}>
      {(dismiss) =>
        panel && (
          <>
            <DrawerHeader title={title} description={description} onClose={dismiss} />
            {panel.kind === "create" ? (
              <CreateUserForm onCreated={(created) => onCreated?.(created)} onClose={close} />
            ) : panel.kind === "edit" ? (
              <EditUserForm key={panel.user.id} user={panel.user} roleLockedReason={roleLockedReason?.(panel.user)} onSaved={onSaved} onClose={close} />
            ) : (
              <PasswordForm key={panel.user.id} user={panel.user} isSelf={panel.user.id === meId} onClose={close} />
            )}
          </>
        )
      }
    </Drawer>
  );
}
