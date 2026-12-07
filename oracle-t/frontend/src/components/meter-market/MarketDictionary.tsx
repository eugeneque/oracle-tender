import { BookOpenCheck, GitCompareArrows, History, Inbox, Plus, SlidersHorizontal, Upload, Users2, X } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

import { ApiError, api, uploadFile } from "../../api/client";
import type {
  MarketGroup,
  MarketManufacturer,
  MarketProposalRun,
  MarketStatus,
  MarketUnmappedItem,
} from "../../api/types";
import { useAuth } from "../../context/useAuth";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import { Drawer, DrawerBody, DrawerHeader, DrawerSection } from "../board/Drawer";
import { InfoTip } from "../board/Field";
import { Segmented } from "../board/Segmented";
import { TableFrame, THead, Td, Th, Tr } from "../board/Table";
import { EmptyState } from "../board/Surface";
import { toast } from "../board/Feedback";
import { Tabs } from "../board/Tabs";
import { cx } from "../board/cx";
import { CodeDictionary } from "./CodeDictionary";
import { EditJournal } from "./EditJournal";
import { DeviceCatalog } from "./DeviceCatalog";
import { NewTypesTable } from "./NewTypesTable";
import { Panel } from "./common";
import { BUTTON, INPUT, NO_RIGHT, PRIMARY } from "./ModificationForm";
import { InterfaceReviewQueue } from "./InterfaceReview";
import { VariantMapper } from "./VariantMapper";
import { fmt } from "./format";
import { getProposalsVersion, openPreview, subscribeProposals } from "./previewStore";

/**
 * «Справочник рынка ПУ» (раздел 79 ARCHITECTURE.md, раздел 6 ТЗ): то, что аналитик раньше вела в Excel.
 *
 * Упрощение 07.12.2026 (раздел 162): девять вкладок в два ряда сведены в четыре по смыслу работы —
 * «Задачи» (всё, что ждёт решения: предложения ИИ, неразмеченные написания, согласование интерфейсов, новые
 * типы), «Приборы» (таблица модификаций), «Расшифровка кодов» и «Настройки» (группы, пороги, импорт, журнал).
 * Без права правки всё видно, но кнопки неактивны с подсказкой.
 */

type Tab = "tasks" | "devices" | "codes" | "settings";
type Task = "proposals" | "unmapped" | "review" | "new";
type Setting = "groups" | "thresholds" | "import" | "journal";

export function MarketDictionary({ status, onChanged }: { status: MarketStatus; onChanged: () => void }) {
  const waiting = (status.proposals_pending ?? 0) + status.unmapped_variants + status.interface_review + status.new_types;
  const [tab, setTab] = useState<Tab>(() => (waiting > 0 ? "tasks" : "devices"));
  const isAdmin = useAuth().user?.role === "admin";
  // 07.12.2026 (раздел 163): результат и ошибка — всплывающим сообщением в углу, а не баннером над таблицей,
  // который сдвигал её вниз и оставался висеть.
  const report = useCallback((message: string) => {
    toast(message);
    onChanged();
  }, [onChanged]);
  const fail = useCallback((err: unknown, fallback: string) => {
    toast(err instanceof ApiError ? err.message : fallback, "error");
  }, []);
  const props = { canEdit: status.can_edit, report, fail };
  return (
    <div className="space-y-5">
      <Tabs<Tab>
        label="Раздел справочника"
        value={tab}
        onChange={setTab}
        items={[
          { id: "tasks", label: "Задачи", count: waiting, attention: waiting > 0 },
          { id: "devices", label: "Приборы", count: status.attribute_review || null },
          { id: "codes", label: "Расшифровка кодов" },
          { id: "settings", label: "Настройки" },
        ]}
      />
      {!status.can_edit && <p className="text-[13px] text-zinc-500">{NO_RIGHT} — у вас просмотр.</p>}
      {tab === "tasks" && <Tasks status={status} {...props} />}
      {tab === "devices" && <DeviceCatalog {...props} />}
      {tab === "codes" && <CodeDictionary {...props} />}
      {tab === "settings" && <SettingsPane status={status} isAdmin={isAdmin} {...props} />}
    </div>
  );
}

interface EditProps {
  canEdit: boolean;
  report: (message: string) => void;
  fail: (err: unknown, fallback: string) => void;
}

// ── Задачи ─────────────────────────────────────────────────────────────────────────────────

function Tasks({ status, ...props }: EditProps & { status: MarketStatus }) {
  const counts: Record<Task, number> = {
    proposals: status.proposals_pending ?? 0,
    unmapped: status.unmapped_variants,
    review: status.interface_review,
    new: status.new_types,
  };
  const [task, setTask] = useState<Task>(() => (["proposals", "unmapped", "review", "new"] as Task[]).find((t) => counts[t] > 0) ?? "unmapped");
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Segmented<Task>
          label="Что разобрать"
          value={task}
          onChange={setTask}
          items={[
            { id: "proposals", label: "Предложения ИИ", count: counts.proposals },
            { id: "unmapped", label: "Неразмеченные", count: counts.unmapped },
            { id: "review", label: "Интерфейс на согласовании", count: counts.review },
            { id: "new", label: "Новые типы", count: counts.new },
          ]}
        />
        <InfoTip label="Что это за очередь">{TASK_HINTS[task]}</InfoTip>
      </div>
      {task === "proposals" && <ProposalRuns />}
      {task === "unmapped" && <UnmappedQueue {...props} />}
      {task === "review" && <InterfaceReviewQueue {...props} />}
      {task === "new" && <NewTypesTable {...props} />}
    </div>
  );
}

const TASK_HINTS: Record<Task, string> = {
  proposals: "Автозаполнение (ИИ-разметка, «Расшифровать заново», «Пересчитать разметку») не меняет справочник само: здесь его предложения ждут решения — принять или отметить ошибки.",
  unmapped: "Написания из поверок, которые Сова не свела ни с одной модификацией. Щёлкните строку, чтобы привязать или завести модификацию.",
  review: "Код интерфейса в обозначении говорит одно, модификация — другое, или канал зависит от модуля. Пока решения нет, в отчёте — интерфейс модификации.",
  new: "Типы СИ, впервые встреченные в поверках. Разметьте характеристики и решите, включать ли тип в отчёт.",
};

function ProposalRuns() {
  const version = useSyncExternalStore(subscribeProposals, getProposalsVersion);
  const [runs, setRuns] = useState<MarketProposalRun[] | null>(null);
  useEffect(() => {
    api.get<{ runs: MarketProposalRun[] }>("/meter-market/proposals/summary").then((r) => setRuns(r.runs)).catch(() => setRuns([]));
  }, [version]);
  if (!runs) return <p className="py-12 text-center text-sm text-zinc-500">Загружаю…</p>;
  if (runs.length === 0)
    return (
      <EmptyState
        icon={Inbox}
        title="Предложений нет"
        description="Запустите ИИ-разметку или «Пересчитать разметку» — изменения придут сюда на проверку, справочник сам не поменяется."
      />
    );
  const pending = runs.reduce((sum, run) => sum + run.pending, 0);
  return (
    <>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <p className="text-[13px] text-zinc-400">
          Ждут решения: <span className="font-medium text-zinc-100">{fmt(pending)}</span> в {fmt(runs.length)} запусках
        </p>
        <Button variant="primary" icon={GitCompareArrows} onClick={() => openPreview(null)}>
          Разобрать все
        </Button>
      </div>
      <TableFrame>
        <THead>
          <tr>
            <Th>Запуск</Th>
            <Th>Когда</Th>
            <Th align="right">Ждут решения</Th>
            <Th align="right">Затрагивают поверок</Th>
            <Th className="w-32" />
          </tr>
        </THead>
        <tbody>
          {runs.map((run) => (
            <Tr key={run.id} interactive onClick={() => openPreview(run.id)}>
              <Td className="text-zinc-100">
                {run.label}
                {run.state === "running" && <span className="ml-2 text-xs text-amber-300">идёт</span>}
              </Td>
              <Td className="text-zinc-400">{new Date(run.created_at).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" })}</Td>
              <Td align="right">{fmt(run.pending)}</Td>
              <Td align="right" className="text-zinc-400">{fmt(run.weight)}</Td>
              <Td align="right">
                <Button size="sm" onClick={(e) => { e.stopPropagation(); openPreview(run.id); }}>
                  Посмотреть
                </Button>
              </Td>
            </Tr>
          ))}
        </tbody>
      </TableFrame>
    </>
  );
}

// ── Настройки ──────────────────────────────────────────────────────────────────────────────

function SettingsPane({ status, isAdmin, ...props }: EditProps & { status: MarketStatus; isAdmin: boolean }) {
  const [section, setSection] = useState<Setting>("groups");
  const sections: { id: Setting; label: string; icon: LucideIcon; hint: string }[] = [
    { id: "groups", label: "Группы компаний", icon: Users2, hint: "Кто в какой группе по годам" },
    { id: "thresholds", label: "Пороги баллов", icon: SlidersHorizontal, hint: "ПП 719 по годам" },
    { id: "import", label: "Импорт из Excel", icon: Upload, hint: "Справочник аналитика" },
    ...(isAdmin ? [{ id: "journal" as Setting, label: "Журнал правок", icon: History, hint: "Причины правок для обучения ИИ" }] : []),
  ];
  return (
    <div className="grid gap-5 lg:grid-cols-[220px_minmax(0,1fr)]">
      <nav aria-label="Настройки справочника" className="flex gap-1 overflow-x-auto lg:flex-col">
        {sections.map((s) => (
          <button
            key={s.id}
            type="button"
            onClick={() => setSection(s.id)}
            aria-current={section === s.id ? "page" : undefined}
            className={cx(
              "flex shrink-0 items-start gap-2.5 rounded-lg px-3 py-2 text-left transition-colors",
              section === s.id ? "bg-white/[0.07] text-white" : "text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-200",
            )}
          >
            <s.icon size={15} className="mt-0.5 shrink-0" aria-hidden />
            <span>
              <span className="block text-sm">{s.label}</span>
              <span className="hidden text-xs text-zinc-500 lg:block">{s.hint}</span>
            </span>
          </button>
        ))}
      </nav>
      <div className="min-w-0">
        {section === "groups" && <Groups {...props} />}
        {section === "thresholds" && <Thresholds {...props} status={status} />}
        {section === "import" && <Import {...props} />}
        {section === "journal" && isAdmin && <EditJournal fail={props.fail} />}
      </div>
    </div>
  );
}

// ── Разметить ──────────────────────────────────────────────────────────────────────────────

function UnmappedQueue({ canEdit, report, fail }: EditProps) {
  const [data, setData] = useState<{ items: MarketUnmappedItem[]; variants: number; verifications: number } | null>(null);
  const [openId, setOpenId] = useState<number | null>(null);
  const [lastOpen, setLastOpen] = useState<MarketUnmappedItem | null>(null);
  const load = useCallback(() => {
    api.get<typeof data>("/meter-market/unmapped").then(setData).catch((err) => fail(err, "Не удалось загрузить очередь"));
  }, [fail]);
  useEffect(load, [load]);
  const version = useSyncExternalStore(subscribeProposals, getProposalsVersion);
  useEffect(() => {
    if (version) load();
  }, [version, load]);
  const [remapping, setRemapping] = useState(false);
  const open = data?.items.find((item) => item.id === openId) ?? null;
  if (open && open !== lastOpen) setLastOpen(open);
  const remap = async () => {
    setRemapping(true);
    try {
      const result = await api.post<{ remapped: number; run_id: number; proposals: number }>("/meter-market/remap", {});
      if (result.proposals > 0) {
        report(`Шаблоны предлагают привязать ${fmt(result.proposals)} написаний — проверьте в предпросмотре`);
        openPreview(result.run_id);
      } else {
        report("Пересчёт разметки: новых привязок шаблоны не нашли");
      }
    } catch (err) {
      fail(err, "Не удалось пересчитать разметку");
    } finally {
      setRemapping(false);
    }
  };
  if (!data) return <div className="py-16 text-center text-sm text-zinc-500">Загружаю очередь…</div>;
  return (
    <>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <p className="text-[13px] text-zinc-400">
          <span className="font-medium text-zinc-100">{fmt(data.variants)}</span> неразмеченных написаний ·{" "}
          <span className="font-medium text-zinc-100">{fmt(data.verifications)}</span> поверок
        </p>
        <Button
          icon={BookOpenCheck}
          busy={remapping}
          disabled={!canEdit}
          title={canEdit ? "Сова попробует привязать написания по шаблонам — результат придёт в предпросмотр" : NO_RIGHT}
          onClick={() => void remap()}
        >
          Пересчитать разметку
        </Button>
      </div>
      {data.items.length === 0 ? (
        <EmptyState icon={BookOpenCheck} title="Всё размечено" description="Новые написания появятся после ночной загрузки поверок." />
      ) : (
        <TableFrame className="max-h-[calc(100vh-16rem)]">
          <THead>
            <tr>
              <Th>Обозначение в Аршине</Th>
              <Th>Тип</Th>
              <Th>Производитель</Th>
              <Th align="right">Поверок</Th>
            </tr>
          </THead>
          <tbody>
            {data.items.map((item) => (
              <Tr key={item.id} interactive selected={item.id === openId} onClick={() => setOpenId(item.id)}>
                <Td className="max-w-[26rem]">
                  <button type="button" className="block w-full truncate text-left text-zinc-100 outline-none focus-visible:ring-2 focus-visible:ring-indigo-400/70" onClick={(e) => { e.stopPropagation(); setOpenId(item.id); }}>
                    {item.raw}
                  </button>
                </Td>
                <Td className="max-w-[18rem] truncate text-zinc-400">
                  {item.notation ?? item.mit_number} <span className="text-zinc-600">{item.mit_number}</span>
                </Td>
                <Td className="text-zinc-400">{item.manufacturer ?? "не указан"}</Td>
                <Td align="right">{fmt(item.count)}</Td>
              </Tr>
            ))}
          </tbody>
        </TableFrame>
      )}
      <Drawer isOpen={open !== null} onOpenChange={(v) => !v && setOpenId(null)} label="Разметить написание">
        {lastOpen && (
          <>
            <DrawerHeader
              title={lastOpen.raw}
              description={[lastOpen.mit_number, lastOpen.notation, lastOpen.manufacturer].filter(Boolean).join(" · ")}
              onClose={() => setOpenId(null)}
            >
              <Chip>поверок {fmt(lastOpen.count)}</Chip>
            </DrawerHeader>
            <DrawerBody>
              {(lastOpen.orgs.length > 0 || lastOpen.mi_numbers.length > 0) && (
                <DrawerSection title="Из поверок">
                  <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-2 text-[13px]">
                    {lastOpen.orgs.length > 0 && (
                      <>
                        <dt className="text-zinc-500">Поверители</dt>
                        <dd className="text-zinc-300">{lastOpen.orgs.join("; ")}</dd>
                      </>
                    )}
                    {lastOpen.mi_numbers.length > 0 && (
                      <>
                        <dt className="text-zinc-500">Заводские №</dt>
                        <dd className="break-all text-zinc-300">{lastOpen.mi_numbers.join(", ")}</dd>
                      </>
                    )}
                  </dl>
                </DrawerSection>
              )}
              <DrawerSection title="Разметить">
                <VariantMapper
                  key={lastOpen.id}
                  typeId={lastOpen.type_id}
                  variantId={lastOpen.id}
                  raw={lastOpen.raw}
                  canEdit={canEdit}
                  fail={fail}
                  onDone={(m) => {
                    report(m);
                    setOpenId(null);
                    load();
                  }}
                />
              </DrawerSection>
            </DrawerBody>
          </>
        )}
      </Drawer>
    </>
  );
}

// ── Группы компаний ────────────────────────────────────────────────────────────────────────

function Groups({ canEdit, report, fail }: EditProps) {
  const [groups, setGroups] = useState<MarketGroup[] | null>(null);
  const [manufacturers, setManufacturers] = useState<MarketManufacturer[]>([]);
  const [draft, setDraft] = useState<MarketGroup | null>(null);
  const load = useCallback(() => {
    api.get<MarketGroup[]>("/meter-market/company-groups").then(setGroups).catch((err) => fail(err, "Не удалось загрузить группы"));
  }, [fail]);
  useEffect(load, [load]);
  useEffect(() => {
    api.get<MarketManufacturer[]>("/meter-market/manufacturers").then(setManufacturers).catch(() => undefined);
  }, []);

  const save = async () => {
    if (!draft) return;
    try {
      const body = { name: draft.name, members: draft.members.map(({ manufacturer_id, year_from, year_to }) => ({ manufacturer_id, year_from, year_to })) };
      if (draft.id) await api.put(`/meter-market/company-groups/${draft.id}`, body);
      else await api.post("/meter-market/company-groups", body);
      setDraft(null);
      report(`Группа «${draft.name}» сохранена`);
      load();
    } catch (err) {
      fail(err, "Не удалось сохранить группу");
    }
  };
  const yearInput = (value: number | null, onChange: (v: number | null) => void, placeholder: string) => (
    <input className={`${INPUT} w-20 py-1`} type="number" placeholder={placeholder} value={value ?? ""} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)} />
  );

  return (
    <Panel
      title="Группы компаний"
      subtitle="Компания в группе с годами участия; производитель без группы показывается группой из одной компании"
      actions={
        <button type="button" className={BUTTON} disabled={!canEdit} title={canEdit ? undefined : NO_RIGHT} onClick={() => setDraft({ id: 0, name: "", members: [] })}>
          <Plus size={13} /> Группа
        </button>
      }
    >
      {draft && (
        <div className="mb-4 space-y-2 rounded-xl border border-white/[0.08] bg-white/[0.02] p-3">
          <input className={`${INPUT} w-full`} placeholder="Название группы" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
          {draft.members.map((member, index) => (
            <div key={index} className="flex flex-wrap items-center gap-2">
              <select className={`${INPUT} py-1`} value={member.manufacturer_id} onChange={(e) => {
                const members = [...draft.members];
                members[index] = { ...member, manufacturer_id: Number(e.target.value) };
                setDraft({ ...draft, members });
              }}>
                {manufacturers.map((m) => (
                  <option key={m.id} value={m.id} className="bg-zinc-900">{m.name}</option>
                ))}
              </select>
              {yearInput(member.year_from, (v) => { const members = [...draft.members]; members[index] = { ...member, year_from: v }; setDraft({ ...draft, members }); }, "с года")}
              {yearInput(member.year_to, (v) => { const members = [...draft.members]; members[index] = { ...member, year_to: v }; setDraft({ ...draft, members }); }, "по год")}
              <button type="button" className="text-zinc-500 hover:text-red-400" onClick={() => setDraft({ ...draft, members: draft.members.filter((_, i) => i !== index) })}>
                <X size={14} />
              </button>
            </div>
          ))}
          <div className="flex justify-between">
            <button type="button" className={BUTTON} disabled={manufacturers.length === 0}
              onClick={() => setDraft({ ...draft, members: [...draft.members, { manufacturer_id: manufacturers[0].id, name: null, year_from: null, year_to: null }] })}>
              <Plus size={13} /> Компания
            </button>
            <div className="flex gap-2">
              <button type="button" className={BUTTON} onClick={() => setDraft(null)}>Отмена</button>
              <button type="button" className={PRIMARY} disabled={!draft.name.trim()} onClick={() => void save()}>Сохранить</button>
            </div>
          </div>
        </div>
      )}
      {!groups ? (
        <div className="py-12 text-center text-sm text-zinc-600">Загружаю…</div>
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
          {groups.map((group) => (
            <div key={group.id} className="rounded-xl border border-white/[0.06] p-3">
              <div className="flex items-center justify-between">
                <span className="text-sm font-semibold text-zinc-100">{group.name}</span>
                <div className="flex gap-2">
                  <button type="button" className="text-xs text-zinc-500 hover:text-zinc-200 disabled:opacity-40" disabled={!canEdit} onClick={() => setDraft(group)}>изменить</button>
                  <button type="button" className="text-xs text-zinc-500 hover:text-red-400 disabled:opacity-40" disabled={!canEdit}
                    onClick={async () => {
                      try {
                        await api.delete(`/meter-market/company-groups/${group.id}`);
                        report(`Группа «${group.name}» удалена`);
                        load();
                      } catch (err) {
                        fail(err, "Не удалось удалить группу");
                      }
                    }}>удалить</button>
                </div>
              </div>
              <ul className="mt-2 space-y-1 text-sm text-zinc-400">
                {group.members.map((m) => (
                  <li key={`${m.manufacturer_id}-${m.year_from}`}>
                    {m.name}
                    {(m.year_from || m.year_to) && (
                      <span className="text-zinc-600"> · {m.year_from ? `с ${m.year_from}` : ""}{m.year_from && m.year_to ? " " : ""}{m.year_to ? `по ${m.year_to}` : ""}</span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </Panel>
  );
}

// ── Пороги и импорт ────────────────────────────────────────────────────────────────────────

function Thresholds({ canEdit, report, fail, status }: EditProps & { status: MarketStatus }) {
  const [rows, setRows] = useState(status.thresholds);
  return (
    <Panel
      title="Пороги баллов ПП 719"
      subtitle="«Соответствие требованиям года» — наибольший год, чей минимум не выше баллов исполнения. Нижняя граница 2024 и порог 2026 у аналитика не подтверждены."
    >
      <div className="space-y-2">
        {rows.map((row, index) => (
          <div key={index} className="flex items-center gap-2 text-sm text-zinc-400">
            требования
            <input className={`${INPUT} w-24`} type="number" value={row.year} disabled={!canEdit}
              onChange={(e) => setRows(rows.map((r, i) => (i === index ? { ...r, year: Number(e.target.value) } : r)))} />
            года — от
            <input className={`${INPUT} w-24`} type="number" value={row.min_score} disabled={!canEdit}
              onChange={(e) => setRows(rows.map((r, i) => (i === index ? { ...r, min_score: Number(e.target.value) } : r)))} />
            баллов
            <button type="button" className="text-zinc-500 hover:text-red-400 disabled:opacity-40" disabled={!canEdit || rows.length === 1}
              onClick={() => setRows(rows.filter((_, i) => i !== index))}>
              <X size={14} />
            </button>
          </div>
        ))}
        <div className="flex gap-2 pt-2">
          <button type="button" className={BUTTON} disabled={!canEdit}
            onClick={() => setRows([...rows, { year: (rows[rows.length - 1]?.year ?? 2025) + 1, min_score: rows[rows.length - 1]?.min_score ?? 113 }])}>
            <Plus size={13} /> Год
          </button>
          <button type="button" className={PRIMARY} disabled={!canEdit}
            onClick={async () => {
              try {
                await api.put("/meter-market/thresholds", { thresholds: rows });
                report("Пороги сохранены");
              } catch (err) {
                fail(err, "Не удалось сохранить пороги");
              }
            }}>
            Сохранить
          </button>
        </div>
      </div>
    </Panel>
  );
}

function Import({ canEdit, report, fail }: EditProps) {
  const [busy, setBusy] = useState(false);
  return (
    <Panel
      title="Импорт справочника из Excel"
      subtitle="Лист «Лист1» с колонками файла «3 кв 2026.xlsx»: производитель, номер ГРСИ, тип ПУ, исполнение, интерфейс, модификация, локализация. Ручная разметка и ручная локализация не перезаписываются."
    >
      <label className={`${PRIMARY} cursor-pointer ${!canEdit || busy ? "pointer-events-none opacity-40" : ""}`}>
        <Upload size={13} />
        {busy ? "Загружаю…" : "Выбрать файл .xlsx"}
        <input
          type="file"
          accept=".xlsx"
          className="hidden"
          disabled={!canEdit || busy}
          onChange={async (e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (!file) return;
            setBusy(true);
            try {
              const stats = await uploadFile<{ rows: number; types: number; modifications: number; variants: number; remapped: number }>(
                "/meter-market/import",
                file,
              );
              report(
                `Строк ${fmt(stats.rows)}: новых типов ${stats.types}, модификаций ${stats.modifications}, написаний ${stats.variants}; пересведено ${stats.remapped}`,
              );
            } catch (err) {
              fail(err, "Не удалось импортировать файл");
            } finally {
              setBusy(false);
            }
          }}
        />
      </label>
    </Panel>
  );
}
