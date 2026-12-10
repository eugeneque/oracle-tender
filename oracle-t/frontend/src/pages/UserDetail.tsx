import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Ban, CheckCircle2, FileDown, KeyRound, Pencil, Trash2, UserX, Users as UsersIcon } from "lucide-react";

import { api } from "../api/client";
import type { User, UserActionsPage, UserStats } from "../api/types";
import { AppShell } from "../components/AppShell";
import { UserAvatar } from "../components/UserAvatar";
import { Breadcrumbs } from "../components/board/Breadcrumbs";
import { Button } from "../components/board/Button";
import { Chip, StatusDot } from "../components/board/Chip";
import type { ChipColor } from "../components/board/Chip";
import { ContributionsCard } from "../components/board/ContributionsCard";
import { RowMenu } from "../components/board/Menu";
import type { RowMenuItem } from "../components/board/Menu";
import { Card, EmptyState } from "../components/board/Surface";
import { Skeleton, SkeletonList, SkeletonTableRows } from "../components/board/Skeleton";
import { Pagination, TableFrame, Td, Th, THead, Tr } from "../components/board/Table";
import { NAV_ITEMS } from "../components/nav/navConfig";
import { PageHeaderPortal } from "../components/nav/PageHeaderSlot";
import { UserDrawer } from "../components/users/UserForms";
import type { UserPanel } from "../components/users/UserForms";
import { WEEKDAY_NAMES, compactNumber, percentDelta } from "../components/users/activityFormat";
import {
  ROLE_CHIP,
  deleteUserWithConfirm,
  downloadUserReport,
  formatSeen,
  isLastActiveAdmin,
  roleLockedReason,
  toggleUserActive,
} from "../components/users/userMeta";
import { useAuth } from "../context/useAuth";
import { ROLE_HINTS, ROLE_LABELS } from "../utils/access";
import { formatDate } from "../utils/format";

/**
 * Страница пользователя (10.12.2026, раздел 181 ARCHITECTURE.md): данные учётной записи, активность
 * за год (Contributions Card BoardUI) с показателями работы с моделью, обращения к модели по
 * областям, правки ответов ИИ и автозаполнения с учётом роли, лента последних действий.
 */

const PAGE_SIZE = 10;
const KIND_COLOR: Record<string, ChipColor> = {
  analysis: "blue",
  ai_review: "purple",
  export: "green",
  catalog: "amber",
  analytics: "amber",
};

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3 border-b border-white/[0.05] py-2.5 last:border-0">
      <dt className="shrink-0 text-[13px] text-zinc-500">{label}</dt>
      <dd className="min-w-0 text-right text-[13px] text-zinc-200">{children}</dd>
    </div>
  );
}

function AiAreas({ stats }: { stats: UserStats["ai"] }) {
  const max = Math.max(1, ...stats.areas.map((area) => area.calls));
  return (
    <Card
      title="Модель ИИ по областям"
      actions={<span className="text-xs tabular-nums text-zinc-500">{stats.total_calls.toLocaleString("ru-RU")} обращений</span>}
      className="min-w-0"
    >
      {stats.areas.length === 0 ? (
        <p className="py-6 text-center text-[13px] text-zinc-500">Пока не обращался к модели</p>
      ) : (
        <ul className="space-y-3">
          {stats.areas.map((area) => (
            <li key={area.label}>
              <div className="mb-1 flex items-baseline justify-between gap-3 text-[13px]">
                <span className="truncate text-zinc-200">{area.label}</span>
                <span className="shrink-0 tabular-nums text-zinc-500">
                  {area.calls.toLocaleString("ru-RU")} · {compactNumber(area.tokens)} ток.
                </span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
                <div className="h-full rounded-full bg-accent-500" style={{ width: `${(area.calls / max) * 100}%` }} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function WorkTable({ work }: { work: UserStats["work"] }) {
  return (
    <Card title="Правки ответов ИИ и автозаполнения" padded={false} className="min-w-0">
      <TableFrame className="rounded-none rounded-b-2xl border-0 bg-transparent">
        <THead>
          <tr>
            <Th>Область</Th>
            <Th align="right">Всего</Th>
            <Th align="right">30 дней</Th>
            <Th align="right">Последняя</Th>
          </tr>
        </THead>
        <tbody>
          {work.map((row) => (
            <Tr key={row.key} className={row.available ? undefined : "text-zinc-500"}>
              <Td>
                <div className="flex min-w-0 items-center gap-2">
                  <span className={row.available ? "text-zinc-200" : undefined}>{row.label}</span>
                  {!row.available && <Chip size="sm" title="Роли этот раздел закрыт">нет доступа</Chip>}
                </div>
              </Td>
              <Td align="right">{row.total.toLocaleString("ru-RU")}</Td>
              <Td align="right">{row.month.toLocaleString("ru-RU")}</Td>
              <Td align="right" className="whitespace-nowrap text-zinc-500">
                {row.last_at ? formatDate(row.last_at) : "—"}
              </Td>
            </Tr>
          ))}
        </tbody>
      </TableFrame>
    </Card>
  );
}

function ActionsFeed({ userId }: { userId: string }) {
  const [page, setPage] = useState(0);
  const [data, setData] = useState<UserActionsPage | null>(null);

  useEffect(() => {
    let alive = true;
    api
      .get<UserActionsPage>(`/users/${userId}/actions?page=${page}&page_size=${PAGE_SIZE}`)
      .then((result) => alive && setData(result))
      .catch(() => alive && setData({ total: 0, items: [] }));
    return () => {
      alive = false;
    };
  }, [userId, page]);

  return (
    <Card title="Последние действия" padded={false}>
      <TableFrame className="rounded-none border-x-0 border-b-0 bg-transparent">
        <colgroup>
          <col className="w-[190px]" />
          <col className="w-[28%]" />
          <col className="w-[150px]" />
          <col />
        </colgroup>
        <THead>
          <tr>
            <Th>Дата и время</Th>
            <Th>Действие</Th>
            <Th>Раздел</Th>
            <Th>Закупка</Th>
          </tr>
        </THead>
        <tbody aria-busy={data === null || undefined}>
          {data === null ? (
            <SkeletonTableRows rows={PAGE_SIZE} columns={4} />
          ) : data.items.length === 0 ? (
            <tr>
              <Td colSpan={4} className="py-8 text-center text-zinc-500">
                Действий пока нет
              </Td>
            </tr>
          ) : (
            data?.items.map((item) => (
              <Tr key={item.id}>
                <Td className="whitespace-nowrap tabular-nums text-zinc-400">{formatSeen(item.created_at, true)}</Td>
                <Td className="text-zinc-100" title={item.details ?? undefined}>
                  {item.label}
                </Td>
                <Td>
                  <Chip size="sm" color={KIND_COLOR[item.kind] ?? "neutral"}>
                    {item.kind_label}
                  </Chip>
                </Td>
                <Td className="max-w-0">
                  {item.tender_id ? (
                    <Link to={`/tenders/${item.tender_id}`} className="block truncate text-zinc-300 hover:text-indigo-300">
                      {item.tender_title ?? "Закупка удалена"}
                    </Link>
                  ) : (
                    <span className="text-zinc-600">—</span>
                  )}
                </Td>
              </Tr>
            ))
          )}
        </tbody>
      </TableFrame>
      {data && data.total > 0 && (
        <div className="px-4 pb-3">
          <Pagination page={page} pageSize={PAGE_SIZE} total={data.total} onPage={setPage} />
        </div>
      )}
    </Card>
  );
}

export function UserDetailPage() {
  const { userId = "" } = useParams();
  const navigate = useNavigate();
  const { user: me } = useAuth();
  const [users, setUsers] = useState<User[] | null>(null);
  const [stats, setStats] = useState<UserStats | null>(null);
  const [statsFailed, setStatsFailed] = useState(false);
  const [reporting, setReporting] = useState(false);
  const [panel, setPanel] = useState<UserPanel | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api.get<User[]>("/users").then(setUsers).catch(() => setUsers([]));
    api.get<UserStats>(`/users/${userId}/stats`).then(setStats).catch(() => setStatsFailed(true));
  }, [userId]);
  useEffect(load, [load]);

  const user = users?.find((u) => u.id === userId) ?? null;
  const replaceUser = (updated: User) => setUsers((prev) => prev?.map((u) => (u.id === updated.id ? updated : u)) ?? prev);
  const openPanel = (next: UserPanel) => {
    setPanel(next);
    setPanelOpen(true);
  };

  const usersIcon = NAV_ITEMS.find((item) => item.to === "/users")?.icon ?? UsersIcon;
  const crumbs = [
    { id: "users", label: "Пользователи", icon: usersIcon, href: "/users" },
    ...(user ? [{ id: "user", label: user.full_name }] : []),
  ];

  if (users !== null && !user) {
    return (
      <AppShell>
        <PageHeaderPortal>
          <Breadcrumbs items={crumbs} size="lg" className="shrink-0" />
        </PageHeaderPortal>
        <EmptyState icon={UserX} title="Пользователь не найден" action={<Button onClick={() => navigate("/users")}>К списку</Button>} />
      </AppShell>
    );
  }

  const isSelf = user?.id === me?.id;
  const lastAdmin = user && users ? isLastActiveAdmin(user, users) : false;
  const locked = isSelf || lastAdmin || busy;
  const menu: RowMenuItem[] = user
    ? [
        { id: "edit", label: "Изменить данные и роль", icon: Pencil, onAction: () => openPanel({ kind: "edit", user }) },
        user.is_active
          ? { id: "block", label: "Заблокировать", icon: Ban, disabled: locked, onAction: () => void toggle(user) }
          : { id: "unblock", label: "Разблокировать", icon: CheckCircle2, disabled: busy, onAction: () => void toggle(user) },
        { id: "delete", label: "Удалить", icon: Trash2, tone: "danger", disabled: locked, onAction: () => void remove(user) },
      ]
    : [];

  async function toggle(target: User) {
    setBusy(true);
    const updated = await toggleUserActive(target);
    if (updated) replaceUser(updated);
    setBusy(false);
  }
  async function remove(target: User) {
    if (await deleteUserWithConfirm(target)) navigate("/users");
  }

  const contributions = stats?.contributions;
  const busiest = stats?.busiest_weekday;

  return (
    <AppShell>
      <div className="h-full overflow-auto px-6 pb-6 pt-4">
        <PageHeaderPortal>
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <Breadcrumbs items={crumbs} size="lg" className="min-w-0 shrink" />
            {user && (
              <>
                <Chip color={ROLE_CHIP[user.role]}>{ROLE_LABELS[user.role]}</Chip>
                <StatusDot color={user.is_active ? "green" : "red"}>{user.is_active ? "Активен" : "Заблокирован"}</StatusDot>
              </>
            )}
            {user && (
              <div className="ml-auto flex shrink-0 items-center gap-2">
                {/* Отчёт в PDF — то же, что на странице, с датой, временем и автором (раздел 185). */}
                <Button
                  size="sm"
                  icon={FileDown}
                  busy={reporting}
                  onClick={async () => {
                    setReporting(true);
                    await downloadUserReport(user);
                    setReporting(false);
                  }}
                >
                  <span className="header-label">Скачать PDF</span>
                </Button>
                {!user.is_system && (
                  <Button size="sm" icon={KeyRound} onClick={() => openPanel({ kind: "password", user })}>
                    <span className="header-label">Сменить пароль</span>
                  </Button>
                )}
                <RowMenu alwaysVisible label="Действия с пользователем" items={menu} />
              </div>
            )}
          </div>
        </PageHeaderPortal>

        <div className="grid gap-4 xl:grid-cols-[320px_minmax(0,1fr)]">
          <Card className="min-w-0">
            {user ? (
              <>
                <div className="mb-4 flex items-center gap-3">
                  <UserAvatar user={user} size="lg" />
                  <div className="min-w-0">
                    <div className="truncate text-base font-semibold text-white">{user.full_name}</div>
                    <div className="truncate text-[13px] text-zinc-500">{user.username}</div>
                  </div>
                </div>
                <dl>
                  <Row label="Логин">{user.username}</Row>
                  <Row label="Пароль">
                    {user.is_system ? (
                      <span className="text-zinc-500">в .env на сервере</span>
                    ) : (
                      <button type="button" onClick={() => openPanel({ kind: "password", user })} className="text-indigo-400 hover:text-indigo-300">
                        ••••••••  Сменить
                      </button>
                    )}
                  </Row>
                  <Row label="Роль">
                    <span title={ROLE_HINTS[user.role]}>{ROLE_LABELS[user.role]}</span>
                  </Row>
                  <Row label="Последний заход">{formatSeen(user.last_seen_at) ?? "не заходил"}</Row>
                  <Row label="Добавлен">{formatDate(user.created_at)}</Row>
                  {user.is_system && (
                    <Row label="Учётная запись">
                      <Chip size="sm" color="amber">
                        системная
                      </Chip>
                    </Row>
                  )}
                </dl>
              </>
            ) : (
              <div aria-busy>
                <div className="mb-4 flex items-center gap-3">
                  <Skeleton shape="circle" className="size-14 shrink-0" />
                  <div className="flex flex-1 flex-col gap-1.5">
                    <Skeleton shape="text" className="h-4 w-36" />
                    <Skeleton shape="text" className="h-3 w-20" />
                  </div>
                </div>
                <SkeletonList rows={5} dense />
              </div>
            )}
          </Card>

          <ContributionsCard
            loading={stats === null && !statsFailed}
            title="Действий"
            delta={contributions ? percentDelta(contributions.month_total, contributions.prev_month_total, "за месяц") : null}
            days={contributions?.days ?? []}
            stats={[
              { label: "Токенов ИИ за месяц", value: stats ? compactNumber(stats.ai.month_tokens) : "—" },
              { label: "Обращений к ИИ за месяц", value: stats ? stats.ai.month_calls.toLocaleString("ru-RU") : "—" },
              { label: "Самый активный день", value: busiest ? WEEKDAY_NAMES[busiest.weekday] : "—" },
              { label: "Лучшая серия", value: stats ? `${stats.longest_streak} дн.` : "—" },
            ]}
          />
        </div>

        {stats ? (
          <div className="mt-4 grid gap-4 xl:grid-cols-2">
            <AiAreas stats={stats.ai} />
            <WorkTable work={stats.work} />
          </div>
        ) : (
          !statsFailed && (
            <div className="mt-4 grid gap-4 xl:grid-cols-2">
              <Card title="Модель ИИ по областям" className="min-w-0">
                <SkeletonList rows={4} />
              </Card>
              <Card title="Правки ответов ИИ и автозаполнения" className="min-w-0">
                <SkeletonList rows={5} dense />
              </Card>
            </div>
          )
        )}

        {userId && (
          <div className="mt-4">
            <ActionsFeed userId={userId} />
          </div>
        )}
      </div>

      <UserDrawer
        panel={panel}
        isOpen={panelOpen}
        onOpenChange={setPanelOpen}
        meId={me?.id}
        roleLockedReason={(target) => roleLockedReason(target, me?.id, users ? isLastActiveAdmin(target, users) : false)}
        onSaved={replaceUser}
      />
    </AppShell>
  );
}
