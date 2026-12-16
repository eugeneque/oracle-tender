import { ApiError, api, downloadFile } from "../../api/client";
import type { User, UserRole } from "../../api/types";
import { confirmAction, toast } from "../board/Feedback";

/** Общее для «Пользователей» и страницы пользователя (10.12.2026, раздел 181). */

export const ROLE_CHIP: Record<UserRole, "purple" | "blue" | "neutral" | "green" | "amber"> = {
  admin: "purple",
  analyst: "blue",
  user: "neutral",
  manager: "green",
  tender_specialist: "amber",
};

export const errorText = (err: unknown, fallback: string) => (err instanceof ApiError ? err.message : fallback);

const TZ = "Europe/Moscow";
const dayKey = (date: Date) => date.toLocaleDateString("sv-SE", { timeZone: TZ });
const time = (date: Date, seconds = false) =>
  date.toLocaleTimeString("ru-RU", { timeZone: TZ, hour: "2-digit", minute: "2-digit", ...(seconds ? { second: "2-digit" } : {}) });

/** «сегодня, 14:05» / «вчера, 09:12» / «12.11.2026, 14:05» — по Москве. */
export function formatSeen(value: string | null | undefined, seconds = false): string | null {
  if (!value) return null;
  const date = new Date(value);
  const now = new Date();
  const yesterday = new Date(now.getTime() - 86_400_000);
  if (dayKey(date) === dayKey(now)) return `сегодня, ${time(date, seconds)}`;
  if (dayKey(date) === dayKey(yesterday)) return `вчера, ${time(date, seconds)}`;
  return `${date.toLocaleDateString("ru-RU", { timeZone: TZ })}, ${time(date, seconds)}`;
}

/** Последнего активного администратора нельзя понизить, заблокировать или удалить (бэкенд проверяет то же). */
export function isLastActiveAdmin(user: User, users: User[]): boolean {
  const activeAdmins = users.filter((u) => u.role === "admin" && u.is_active).length;
  return user.role === "admin" && user.is_active && activeAdmins <= 1;
}

export function roleLockedReason(user: User, meId: string | undefined, lastAdmin: boolean): string | undefined {
  if (user.id === meId) return "Свою роль администратор не меняет — попросите другого администратора";
  if (lastAdmin) return "Последний активный администратор — сначала назначьте другого";
  return undefined;
}

export async function toggleUserActive(user: User): Promise<User | null> {
  try {
    const updated = await api.post<User>(`/users/${user.id}/${user.is_active ? "block" : "unblock"}`);
    toast(user.is_active ? `«${user.full_name}» заблокирован` : `«${user.full_name}» снова может войти`);
    return updated;
  } catch (err) {
    toast(errorText(err, "Не удалось изменить статус пользователя"), "error");
    return null;
  }
}

/** Удаление необратимо и освобождает логин (замечание 28.10.2026) — окно с объяснением, а не `window.confirm`. */
export async function deleteUserWithConfirm(user: User): Promise<boolean> {
  const ok = await confirmAction({
    title: `Удалить «${user.full_name}»?`,
    tone: "danger",
    confirmLabel: "Удалить навсегда",
    description: [
      `Учётная запись и логин «${user.username}» удаляются, войти под ним больше нельзя; логин освободится.`,
      "Журнал, история тендеров и личные профили отбора останутся без подписи автора.",
      "Отменить нельзя. Чтобы просто закрыть доступ — заблокируйте.",
    ].join(" "),
  });
  if (!ok) return false;
  try {
    await api.delete<void>(`/users/${user.id}`);
    toast(`Пользователь «${user.full_name}» удалён`);
    return true;
  } catch (err) {
    toast(errorText(err, "Не удалось удалить пользователя"), "error");
    return false;
  }
}

/**
 * Статистика пользователя в PDF (раздел 185): файл собирает сервер — тот же набор, что на странице
 * пользователя, в шапке — дата, время и кто сформировал; действия — все за период (`null` — за всё
 * время, 14.12.2026). Возвращает false, если не получилось.
 */
export async function downloadUserReport(user: User, period: { start: string; end: string } | null): Promise<boolean> {
  const query = new URLSearchParams();
  if (period?.start) query.set("date_from", period.start);
  if (period?.end) query.set("date_to", period.end);
  const suffix = query.toString() ? `?${query.toString()}` : "";
  try {
    await downloadFile(`/users/${user.id}/report.pdf${suffix}`, `Активность — ${user.full_name}.pdf`);
    return true;
  } catch (err) {
    toast(errorText(err, "Не удалось сформировать отчёт"), "error");
    return false;
  }
}
