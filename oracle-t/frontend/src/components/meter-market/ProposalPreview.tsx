import { AlertTriangle, ArrowRight, Check, CheckCheck, Copy, GitCompareArrows, Inbox, Pencil, Sparkles, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";

import { ApiError, api } from "../../api/client";
import type { MarketProposalDecision, MarketProposalGroup, MarketProposalItem, MarketProposalListing } from "../../api/types";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import { Hint } from "../board/Field";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "../board/Modal";
import { Segmented } from "../board/Segmented";
import { Banner, EmptyState } from "../board/Surface";
import { cx } from "../board/cx";
import { ReasonFields } from "./EditReason";
import { fmt } from "./format";
import { closePreview, getPreviewRun, notifyProposalsChanged, subscribePreview } from "./previewStore";
import { REASON_KINDS, reasonReady } from "./reasonPrompt";
import type { EditReasonValue } from "./reasonPrompt";

/**
 * «Предпросмотр исправлений» (07.12.2026, раздел 161).
 *
 * Автозаполнение (ИИ-разметка, «Расшифровать заново», «Пересчитать разметку») больше не пишет в справочник —
 * оно присылает предложения, и аналитик видит их как дифф в GitHub: красным зачёркнуто то, что было, зелёным —
 * что станет, синим — что заполнится впервые. Каждую строку можно отметить «Ошибка ИИ»; отклонение уходит
 * с причиной в журнал правок и в запросы ИИ-разметки. Её собственные значения — истина: если она уже
 * поставила то же — предложение «совпало», если другое — её значение остаётся, а предложение забывается.
 *
 * 08.12.2026 (замечания аналитика): у каждой отмеченной ошибки — своя причина, она пишется прямо под строкой
 * (или под заголовком таблицы для «Всё — ошибка») и закрепляется кнопкой «Готово». Раньше одна причина внизу
 * окна шла на все ошибки из разных таблиц, а следующий шаг был только «Применить к этому типу». Кнопки
 * применения называют, что произойдёт: «Принять 126 · отклонить 1». Окно — почти во весь экран.
 */

type Filter = "all" | "change" | "fill";
const GROUPS_STEP = 40;

/** Отмеченная ошибка: какие предложения отклоняются и почему. `anchor` — строка, под которой пишется причина;
 *  `null` — «Всё — ошибка» у таблицы, причина под её заголовком. */
interface Note {
  key: string;
  ids: number[];
  anchor: number | null;
  groupKey: string;
  typeId: number;
  value: EditReasonValue;
  done: boolean;
}

const EMPTY_REASON: EditReasonValue = { reason: "", reason_kind: "ai_wrong" };
const kindLabel = (kind: string | null) => REASON_KINDS.find((item) => item.kind === kind)?.label ?? "Причина";

export function ProposalPreviewHost({ canEdit }: { canEdit: boolean }) {
  const run = useSyncExternalStore(subscribePreview, getPreviewRun);
  if (run === undefined) return null;
  return <ProposalPreview runId={run} canEdit={canEdit} onClose={closePreview} />;
}

function ProposalPreview({ runId, canEdit, onClose }: { runId: number | null; canEdit: boolean; onClose: () => void }) {
  const [data, setData] = useState<MarketProposalListing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [typeId, setTypeId] = useState<number | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [notes, setNotes] = useState<Note[]>([]);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<MarketProposalDecision | null>(null);
  const [shown, setShown] = useState(GROUPS_STEP);
  const [focusNote, setFocusNote] = useState<string | null>(null);
  // Имя новой модификации, поправленное до принятия (раздел 172): id предложения «завести» → имя.
  const [renames, setRenames] = useState<Record<number, string>>({});

  const load = useCallback(() => {
    const query = runId === null ? "" : `?run_id=${runId}`;
    api
      .get<MarketProposalListing>(`/meter-market/proposals${query}`)
      .then((next) => {
        setData(next);
        setTypeId((prev) => (prev !== null && next.types.some((t) => t.type_id === prev) ? prev : next.types[0]?.type_id ?? null));
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Не удалось загрузить предложения"));
  }, [runId]);
  useEffect(load, [load]);

  const rejected = useMemo(() => new Set(notes.flatMap((n) => n.ids)), [notes]);
  const current = data?.types.find((t) => t.type_id === typeId) ?? null;
  const items = useMemo(() => current?.groups.flatMap((g) => g.items) ?? [], [current]);
  const visibleGroups = useMemo(() => {
    if (!current) return [];
    if (filter === "all") return current.groups;
    return current.groups
      .map((g) => ({ ...g, items: g.items.filter((i) => i.change === filter) }))
      .filter((g) => g.items.length > 0);
  }, [current, filter]);
  const counts = useMemo(
    () => ({ all: items.length, change: items.filter((i) => i.change === "change").length, fill: items.filter((i) => i.change === "fill").length }),
    [items],
  );
  const allIds = useMemo(() => data?.types.flatMap((t) => t.groups.flatMap((g) => g.items.map((i) => i.id))) ?? [], [data]);
  const rejectedHere = items.filter((i) => rejected.has(i.id)).length;
  const rejectedAll = allIds.filter((id) => rejected.has(id)).length;
  const notesHere = notes.filter((n) => n.typeId === typeId);
  const unfinishedHere = notesHere.filter((n) => !n.done);
  const unfinishedAll = notes.filter((n) => !n.done);
  const lastDone = [...notes].reverse().find((n) => n.done) ?? null;

  /** Снять предложения с прежних отметок (отметка без предложений исчезает). */
  const without = (list: Note[], ids: number[]) =>
    list.map((n) => ({ ...n, ids: n.ids.filter((id) => !ids.includes(id)) })).filter((n) => n.ids.length > 0);

  const toggle = (item: MarketProposalItem, group: MarketProposalGroup) => {
    if (!typeId) return;
    if (rejected.has(item.id)) {
      // Вернули привязку к новой модификации — модификация тоже не ошибка (сервер делает то же).
      const parent = item.kind === "mapping" ? group.items.find((i) => i.kind === "mod_new") : undefined;
      setNotes((list) => without(list, parent ? [item.id, parent.id] : [item.id]));
      return;
    }
    // Новая модификация отклонена — и привязки к ней.
    const ids = item.kind === "mod_new" ? [item.id, ...group.items.filter((i) => i.kind === "mapping").map((i) => i.id)] : [item.id];
    const key = `i${item.id}`;
    setNotes((list) => [...without(list, ids), { key, ids, anchor: item.id, groupKey: group.key, typeId, value: EMPTY_REASON, done: false }]);
    setFocusNote(key);
  };
  const toggleGroup = (group: MarketProposalGroup, reject: boolean) => {
    if (!typeId) return;
    const ids = group.items.map((i) => i.id);
    if (!reject) {
      setNotes((list) => without(list, ids));
      return;
    }
    const key = `g${group.key}`;
    setNotes((list) => [...without(list, ids), { key, ids, anchor: null, groupKey: group.key, typeId, value: EMPTY_REASON, done: false }]);
    setFocusNote(key);
  };
  const updateNote = (key: string, patch: Partial<Note>) => setNotes((list) => list.map((n) => (n.key === key ? { ...n, ...patch } : n)));
  const dropNote = (key: string) => setNotes((list) => list.filter((n) => n.key !== key));

  /** «Показать» — к первой отметке без причины, даже если она в другом типе. */
  const showUnfinished = () => {
    const note = unfinishedHere[0] ?? unfinishedAll[0];
    if (!note) return;
    if (note.typeId !== typeId) setTypeId(note.typeId);
    setFilter("all");
    setShown(Number.MAX_SAFE_INTEGER);
    setFocusNote(note.key);
  };
  useEffect(() => {
    if (!focusNote) return;
    const timer = window.setTimeout(() => {
      document.getElementById(`note-${focusNote}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
      setFocusNote(null);
    }, 60);
    return () => window.clearTimeout(timer);
  }, [focusNote, typeId]);

  const apply = async (scope: "type" | "all") => {
    if (!data) return;
    const ids = scope === "type" ? items.map((i) => i.id) : allIds;
    const inScope = new Set(ids);
    const scoped = notes.filter((n) => n.ids.some((id) => inScope.has(id)));
    const accept = ids.filter((id) => !rejected.has(id));
    setBusy(true);
    setError(null);
    try {
      const decision = await api.post<MarketProposalDecision>("/meter-market/proposals/decide", {
        accept,
        rejections: scoped.map((n) => ({ ids: n.ids, reason: n.value.reason.trim(), reason_kind: n.value.reason_kind })),
        renames: Object.fromEntries(
          Object.entries(renames).filter(([id, name]) => inScope.has(Number(id)) && !rejected.has(Number(id)) && name.trim()),
        ),
      });
      setResult(decision);
      setNotes((list) => list.filter((n) => !scoped.includes(n)));
      setRenames((map) => Object.fromEntries(Object.entries(map).filter(([id]) => !inScope.has(Number(id)))));
      setShown(GROUPS_STEP);
      notifyProposalsChanged();
      load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось применить решения");
    } finally {
      setBusy(false);
    }
  };

  const multi = (data?.types.length ?? 0) > 1;
  const acceptHere = items.length - rejectedHere;
  const acceptAll = allIds.length - rejectedAll;
  const decisionLabel = (accept: number, reject: number) => (reject > 0 ? `Принять ${fmt(accept)} · отклонить ${fmt(reject)}` : `Принять ${fmt(accept)}`);

  return (
    <Modal
      isOpen
      onOpenChange={(open) => !open && !busy && onClose()}
      size="screen"
      isDismissable={!busy && notes.length === 0}
      className="h-[calc(100vh-3rem)]"
    >
      <ModalHeader
        icon={GitCompareArrows}
        title="Предпросмотр исправлений"
        onClose={busy ? undefined : onClose}
        description={
          data && data.total > 0
            ? `Автозаполнение предлагает ${fmt(data.total)} изменений. Справочник не изменится, пока вы их не примете; ваши значения всегда главнее.`
            : "Автозаполнение присылает сюда предложения, а не меняет справочник само."
        }
      >
        {data && data.total > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">
            <Segmented<Filter>
              label="Какие изменения показать"
              size="sm"
              value={filter}
              onChange={(v) => {
                setFilter(v);
                setShown(GROUPS_STEP);
              }}
              items={[
                { id: "all", label: "Все", count: counts.all },
                { id: "change", label: "Перезапись", count: counts.change },
                { id: "fill", label: "Новые значения", count: counts.fill },
              ]}
            />
            <Legend />
          </div>
        )}
      </ModalHeader>

      <ModalBody className="flex flex-col !py-3 md:flex-row md:gap-5">
        {!data ? (
          <p className="m-auto text-sm text-zinc-500">{error ?? "Загружаю предложения…"}</p>
        ) : data.total === 0 ? (
          <div className="m-auto">
            {result && <ResultBanner result={result} />}
            <EmptyState
              icon={Inbox}
              title="Предложений нет"
              description="Всё разобрано. Новые предложения появятся после ИИ-разметки или пересчёта разметки."
              action={<Button onClick={onClose}>Закрыть</Button>}
            />
          </div>
        ) : (
          <>
            {multi && (
              // На узком экране боковой список типов скрыт — вместо него выпадающий список (раздел 162).
              <select
                aria-label="Тип СИ"
                className="mb-3 h-9 w-full shrink-0 rounded-[10px] border border-white/10 bg-zinc-900 px-3 text-sm text-zinc-100 md:hidden"
                value={typeId ?? ""}
                onChange={(e) => {
                  setTypeId(Number(e.target.value));
                  setShown(GROUPS_STEP);
                }}
              >
                {data.types.map((t) => (
                  <option key={t.type_id} value={t.type_id}>
                    {t.notation ?? t.mit_number} · {t.count}
                  </option>
                ))}
              </select>
            )}
            {multi && (
              // Список типов закреплён: при прокрутке длинного типа он не уезжает и колонка слева не пустеет.
              <nav aria-label="Типы СИ" className="hidden max-h-full w-64 shrink-0 space-y-0.5 overflow-y-auto md:sticky md:top-0 md:block md:self-start">

                {data.types.map((t) => {
                  const typeIds = new Set(t.groups.flatMap((g) => g.items.map((i) => i.id)));
                  const bad = [...typeIds].filter((id) => rejected.has(id)).length;
                  const open = notes.filter((n) => n.typeId === t.type_id && !n.done).length;
                  return (
                    <button
                      key={t.type_id}
                      type="button"
                      onClick={() => {
                        setTypeId(t.type_id);
                        setShown(GROUPS_STEP);
                      }}
                      className={cx(
                        "flex w-full flex-col rounded-lg px-3 py-2 text-left transition-colors",
                        t.type_id === typeId ? "bg-white/[0.07]" : "hover:bg-white/[0.04]",
                      )}
                    >
                      <span className="flex items-center justify-between gap-2 text-sm text-zinc-100">
                        <span className="truncate">{t.notation ?? t.mit_number}</span>
                        <span className="tabular-nums text-xs text-zinc-500">{t.count}</span>
                      </span>
                      <span className="text-xs leading-5 text-zinc-500">
                        {t.mit_number}
                        {t.manufacturer ? ` · ${t.manufacturer}` : ""}
                        {bad ? <span className="text-red-300"> · ошибок {bad}</span> : null}
                        {open ? <span className="text-amber-300"> · без причины {open}</span> : null}
                      </span>
                    </button>
                  );
                })}
              </nav>
            )}
            <div className="min-w-0 flex-1 space-y-3">
              {result && <ResultBanner result={result} onDismiss={() => setResult(null)} />}
              {error && <Banner tone="error">{error}</Banner>}
              {current && (
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <p className="text-sm text-zinc-300">
                    <span className="font-medium text-white">{current.notation ?? current.mit_number}</span>
                    <span className="text-zinc-500"> · {current.mit_number}{current.manufacturer ? ` · ${current.manufacturer}` : ""}</span>
                  </p>
                  <p className="text-xs text-zinc-500">
                    затрагивает {fmt(current.weight)} поверок · отмечено ошибок: {rejectedHere}
                  </p>
                </div>
              )}
              {visibleGroups.slice(0, shown).map((group) => (
                <GroupCard
                  key={group.key}
                  group={group}
                  rejected={rejected}
                  notes={notesHere.filter((n) => n.groupKey === group.key)}
                  lastDone={lastDone}
                  canEdit={canEdit}
                  onToggle={(item) => toggle(item, current!.groups.find((g) => g.key === group.key) ?? group)}
                  onToggleGroup={(reject) => toggleGroup(current!.groups.find((g) => g.key === group.key) ?? group, reject)}
                  onNoteChange={updateNote}
                  onNoteDrop={dropNote}
                  renames={renames}
                  onRename={(id, name) => setRenames((map) => ({ ...map, [id]: name }))}
                />
              ))}
              {visibleGroups.length > shown && (
                <div className="flex justify-center pt-1">
                  <Button variant="ghost" size="sm" onClick={() => setShown(shown + GROUPS_STEP)}>
                    Показать ещё {Math.min(GROUPS_STEP, visibleGroups.length - shown)} из {visibleGroups.length - shown}
                  </Button>
                </div>
              )}
            </div>
          </>
        )}
      </ModalBody>

      {data && data.total > 0 && (
        <ModalFooter className="!flex-col !items-stretch gap-2 lg:!flex-row lg:!items-center lg:!justify-between">
          <div className="min-w-0 text-xs">
            {!canEdit ? (
              <p className="text-zinc-500">Решения принимают аналитик и администратор — у вас просмотр.</p>
            ) : unfinishedAll.length > 0 ? (
              <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-amber-200">
                <AlertTriangle size={14} className="shrink-0" aria-hidden />
                Допишите причину у отмеченных ошибок ({unfinishedAll.length}) и нажмите «Готово» под каждой.
                <Button variant="ghost" size="xs" onClick={showUnfinished}>
                  Показать
                </Button>
              </p>
            ) : (
              <p className="text-zinc-500">
                Отклонённые уйдут с причинами в журнал правок и в запросы ИИ. Если вы уже поставили своё значение, оно останется.
              </p>
            )}
          </div>
          <div className="flex shrink-0 flex-col-reverse gap-2 md:flex-row md:justify-end">
            <Button variant="ghost" onClick={onClose} disabled={busy}>
              Решить позже
            </Button>
            {multi && (
              <Button
                variant="secondary"
                icon={CheckCheck}
                disabled={!canEdit || unfinishedAll.length > 0}
                busy={busy}
                onClick={() => void apply("all")}
                title="Все типы в окне: отмеченные ошибки отклоняются со своими причинами, остальное принимается"
              >
                Все типы: {decisionLabel(acceptAll, rejectedAll)}
              </Button>
            )}
            <Button
              variant="primary"
              icon={Check}
              disabled={!canEdit || unfinishedHere.length > 0}
              busy={busy}
              onClick={() => void apply("type")}
              title={multi ? "Только этот тип: отмеченные ошибки отклоняются со своими причинами, остальное принимается" : undefined}
            >
              {multi ? `${current?.notation ?? current?.mit_number ?? "Тип"}: ` : ""}
              {decisionLabel(acceptHere, rejectedHere)}
            </Button>
          </div>
        </ModalFooter>
      )}
    </Modal>
  );
}

function Legend() {
  return (
    <div className="flex flex-wrap items-center gap-3 text-xs text-zinc-500" aria-label="Обозначения">
      <span className="inline-flex items-center gap-1.5">
        <span className="rounded bg-red-500/15 px-1 font-mono text-red-300">−</span> было
      </span>
      <span className="inline-flex items-center gap-1.5">
        <span className="rounded bg-emerald-500/15 px-1 font-mono text-emerald-300">+</span> станет
      </span>
      <span className="inline-flex items-center gap-1.5">
        <span className="rounded bg-sky-500/15 px-1 font-mono text-sky-300">+</span> заполнится впервые
      </span>
    </div>
  );
}

function ResultBanner({ result, onDismiss }: { result: MarketProposalDecision; onDismiss?: () => void }) {
  const parts = [
    result.accepted && `принято ${fmt(result.accepted)}`,
    result.agreed && `совпало с вашими значениями ${fmt(result.agreed)} — ИИ определил верно`,
    result.superseded && `оставлено ваше ${fmt(result.superseded)} — вы уже поставили другое`,
    result.rejected && `отклонено ${fmt(result.rejected)}`,
    result.dropped && `удалено полных обозначений без написаний: ${fmt(result.dropped)}`,
  ].filter(Boolean);
  return (
    <Banner tone="success" icon={Check} title="Решения применены" onDismiss={onDismiss}>
      {parts.join(" · ") || "изменений нет"}
    </Banner>
  );
}

/**
 * Причина отмеченной ошибки — прямо под строкой (или под заголовком таблицы). Пока не нажато «Готово» — поля;
 * после — одна строка «вид — текст» с «Изменить». «Как у предыдущей» — когда несколько ошибок по одному поводу.
 */
function NoteEditor({
  note,
  lastDone,
  onChange,
  onDrop,
}: {
  note: Note;
  lastDone: Note | null;
  onChange: (key: string, patch: Partial<Note>) => void;
  onDrop: (key: string) => void;
}) {
  const many = note.ids.length > 1;
  if (note.done)
    return (
      <div id={`note-${note.key}`} className="flex items-start gap-3 border-t border-red-400/10 bg-red-500/[0.04] px-4 py-2 text-xs">
        <X size={13} className="mt-0.5 shrink-0 text-red-300" aria-hidden />
        <p className="min-w-0 flex-1 text-zinc-300">
          <span className="text-zinc-500">{many ? `Ошибка (${note.ids.length}): ` : "Ошибка: "}</span>
          <span className="font-medium text-zinc-200">{kindLabel(note.value.reason_kind)}</span> — {note.value.reason.trim()}
        </p>
        <Button variant="ghost" size="xs" icon={Pencil} onClick={() => onChange(note.key, { done: false })}>
          Изменить
        </Button>
      </div>
    );
  const copyable = lastDone && lastDone.key !== note.key ? lastDone : null;
  return (
    <div id={`note-${note.key}`} className="border-t border-red-400/15 bg-red-500/[0.05] px-4 py-3">
      <p className="mb-2 text-xs font-medium text-red-200">
        {note.anchor === null ? `Почему вся таблица — ошибка (${note.ids.length})?` : many ? `Почему это ошибка? Вместе с привязками: ${note.ids.length}` : "Почему это ошибка?"}
      </p>
      <ReasonFields value={note.value} onChange={(value) => onChange(note.key, { value })} required compact />
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          {copyable && (
            <Button
              variant="ghost"
              size="xs"
              icon={Copy}
              onClick={() => onChange(note.key, { value: { ...copyable.value } })}
              title={`${kindLabel(copyable.value.reason_kind)} — ${copyable.value.reason}`}
            >
              Как у предыдущей: «{copyable.value.reason.trim().slice(0, 40)}{copyable.value.reason.trim().length > 40 ? "…" : ""}»
            </Button>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button variant="ghost" size="sm" onClick={() => onDrop(note.key)}>
            Это не ошибка
          </Button>
          <Button variant="primary" size="sm" icon={Check} disabled={!reasonReady(note.value)} onClick={() => onChange(note.key, { done: true })}>
            Готово
          </Button>
        </div>
      </div>
    </div>
  );
}

function GroupCard({
  group,
  rejected,
  notes,
  lastDone,
  canEdit,
  onToggle,
  onToggleGroup,
  onNoteChange,
  onNoteDrop,
  renames,
  onRename,
}: {
  group: MarketProposalGroup;
  rejected: Set<number>;
  notes: Note[];
  lastDone: Note | null;
  canEdit: boolean;
  onToggle: (item: MarketProposalItem) => void;
  onToggleGroup: (reject: boolean) => void;
  onNoteChange: (key: string, patch: Partial<Note>) => void;
  onNoteDrop: (key: string) => void;
  renames: Record<number, string>;
  onRename: (id: number, name: string) => void;
}) {
  const created = group.items.find((i) => i.kind === "mod_new");
  const label = (created && renames[created.id]?.trim()) || group.label;
  const allRejected = group.items.every((i) => rejected.has(i.id));
  const groupNote = notes.find((n) => n.anchor === null);
  return (
    <section className="overflow-hidden rounded-xl border border-white/[0.08]">
      <header className="flex items-center justify-between gap-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate text-sm font-medium text-zinc-100" title={label}>
            {label}
          </span>
          {group.is_new && <Chip color="blue" size="sm">новая модификация</Chip>}
          {group.weight > 0 && <span className="shrink-0 text-xs tabular-nums text-zinc-500">{fmt(group.weight)} поверок</span>}
        </div>
        {canEdit && group.items.length > 1 && (
          <Button variant="ghost" size="xs" onClick={() => onToggleGroup(!allRejected)}>
            {allRejected ? "Вернуть всё" : "Всё — ошибка"}
          </Button>
        )}
      </header>
      {groupNote && <NoteEditor note={groupNote} lastDone={lastDone} onChange={onNoteChange} onDrop={onNoteDrop} />}
      <ul className="divide-y divide-white/[0.05]">
        {group.items.map((item) => {
          const note = notes.find((n) => n.anchor === item.id);
          return (
            <li key={item.id}>
              <DiffRow
                item={item}
                rejected={rejected.has(item.id)}
                canEdit={canEdit}
                onToggle={() => onToggle(item)}
                name={item.kind === "mod_new" ? renames[item.id] ?? item.label : item.kind === "mapping" && created ? label : undefined}
                onRename={item.kind === "mod_new" ? (name) => onRename(item.id, name) : undefined}
              />
              {note && <NoteEditor note={note} lastDone={lastDone} onChange={onNoteChange} onDrop={onNoteDrop} />}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

const WHY_TITLE: Record<string, string> = {
  ai: "Почему так решил ИИ",
  script: "Правило по описанию типа",
  rule: "Правило по коду обозначения",
  auto: "Автопривязка по шаблону",
  consequence: "Следствие новой привязки",
  import: "Из загруженного Excel",
  cleanup: "Уборка справочника",
};
const CONFIDENCE: Record<string, string> = { high: "высокая", medium: "средняя", low: "низкая" };

/** «Почему» у предложения (08.12.2026): короткое объяснение модели или правила — подсказкой, чтобы не
 *  раздувать дифф. Аналитик спросил про «МИРТЕК-12-РУ D17-2 → …-MOD-P2-B-D»: «Зачем она додумывает?» —
 *  теперь видно, на какие коды сослалась модель. */
function WhyTip({ item, className }: { item: MarketProposalItem; className?: string }) {
  if (!item.why) return null;
  const evidence = item.evidence.filter((e) => e.code || e.quote).slice(0, 3);
  const confidence = item.why_confidence ?? item.confidence;
  return (
    <span className={cx("inline-flex", className)}>
      <Hint
        content={
          <span className="block space-y-1.5 whitespace-normal">
            <span className="block font-medium text-zinc-100">{WHY_TITLE[item.why_by ?? "ai"] ?? WHY_TITLE.ai}</span>
            <span className="block">{item.why}</span>
            {confidence && CONFIDENCE[confidence] && (
              <span className="block text-zinc-400">Уверенность: {CONFIDENCE[confidence]}</span>
            )}
            {evidence.map((e, i) => (
              <span key={i} className="block text-zinc-400">
                {[e.code && `код ${e.code}`, e.page && `лист ${e.page}`].filter(Boolean).join(", ")}
                {e.quote && e.quote !== item.why ? `${e.code || e.page ? ": " : ""}«${e.quote}»` : ""}
              </span>
            ))}
          </span>
        }
      >
        <span className="inline-flex h-6 items-center gap-1 rounded-md px-1.5 text-xs text-zinc-500 transition-colors hover:bg-white/[0.06] hover:text-zinc-200">
          <Sparkles size={12} aria-hidden />
          Почему?
        </span>
      </Hint>
    </span>
  );
}

/** Имя новой модификации: можно поправить до принятия (раздел 172) — «НАРТИС-И100-W113-2 (шкафное)» →
 *  как принято у аналитика. Ток и напряжение в имени сервер не примет: это полное обозначение, а не модификация. */
function NewModName({
  name,
  original,
  editable,
  onChange,
}: {
  name: string;
  original: string;
  editable: boolean;
  onChange?: (name: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  if (editing && onChange) {
    return (
      <div className="space-y-1">
        <span className="text-xs text-zinc-500">Название новой модификации</span>
        <input
          autoFocus
          value={name}
          onChange={(event) => onChange(event.target.value)}
          onBlur={() => setEditing(false)}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === "Escape") setEditing(false);
          }}
          aria-label="Название новой модификации"
          className="h-8 w-full rounded-md border border-white/[0.12] bg-white/[0.04] px-2 text-sm text-zinc-100 outline-none focus:border-sky-400/60"
        />
      </div>
    );
  }
  return (
    <div className="min-w-0">
      <span className="text-zinc-300">Завести модификацию</span>
      <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
        <span className="break-all text-sm text-zinc-100">{name}</span>
        {name !== original && <span className="text-xs text-zinc-500">было: {original}</span>}
        {editable && (
          <button
            type="button"
            onClick={() => setEditing(true)}
            className="inline-flex h-6 items-center gap-1 rounded-md px-1.5 text-xs text-zinc-500 transition-colors hover:bg-white/[0.06] hover:text-zinc-200"
            title="Поправить название до принятия"
          >
            <Pencil size={12} aria-hidden />
            Изменить имя
          </button>
        )}
      </div>
    </div>
  );
}

function DiffRow({
  item,
  rejected,
  canEdit,
  onToggle,
  name,
  onRename,
}: {
  item: MarketProposalItem;
  rejected: boolean;
  canEdit: boolean;
  onToggle: () => void;
  name?: string;
  onRename?: (name: string) => void;
}) {
  const subject =
    item.kind === "mapping" || item.kind === "variant_field" ? (
      <span className="break-all font-mono text-[12px] text-zinc-200">{item.label}</span>
    ) : item.kind === "mod_new" ? (
      <NewModName name={name ?? item.label} original={item.label} editable={canEdit && !rejected && !!onRename} onChange={onRename} />
    ) : (
      <span className="text-zinc-300">{item.field_label}</span>
    );
  const what = item.kind === "mapping" ? "модификация" : item.kind === "variant_field" ? item.field_label : null;
  const fill = item.change === "fill";
  return (
    <div className={cx("grid grid-cols-1 gap-x-4 gap-y-1.5 px-4 py-2.5 text-sm md:grid-cols-[minmax(0,1.1fr)_minmax(0,1.6fr)_auto]", rejected && "bg-red-500/[0.04]")}>
      <div className="min-w-0">
        {subject}
        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-zinc-500">
          {what && <span>{what}</span>}
          {item.kind !== "mod_new" && item.kind !== "mod_field" && item.weight > 0 && <span className="tabular-nums">{fmt(item.weight)} поверок</span>}
          {item.old_source && !fill && <span>сейчас: {item.old_source}</span>}
        </div>
      </div>
      <div className="min-w-0">
        {item.kind === "mod_new" ? (
          <div className="flex flex-wrap gap-1.5">
            {(item.fields ?? []).length === 0 ? (
              <span className="text-xs text-zinc-500">характеристики заполнятся позже</span>
            ) : (
              item.fields!.map((f) => (
                <span
                  key={f.field}
                  title={f.why ?? undefined}
                  className={cx("rounded-md px-1.5 py-0.5 text-xs", rejected ? "bg-white/[0.04] text-zinc-500 line-through" : "bg-sky-500/10 text-sky-200")}
                >
                  {f.label}: {f.value}
                </span>
              ))
            )}
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-1.5">
            {fill ? (
              <span className="text-xs text-zinc-600">{item.kind === "mapping" ? "не размечено" : "пусто"}</span>
            ) : rejected ? (
              <span className="rounded-md bg-white/[0.06] px-1.5 py-0.5 text-zinc-200" title="Останется как есть">
                {item.old}
              </span>
            ) : (
              <del className="rounded-md bg-red-500/10 px-1.5 py-0.5 text-red-200 decoration-red-300/50">
                <span className="mr-1 select-none font-mono text-red-300/80" aria-hidden>−</span>
                {item.old}
              </del>
            )}
            <ArrowRight size={13} className="shrink-0 text-zinc-600" aria-hidden />
            <ins
              className={cx(
                "rounded-md px-1.5 py-0.5 no-underline",
                rejected ? "bg-white/[0.04] text-zinc-500 line-through" : fill ? "bg-sky-500/10 text-sky-200" : "bg-emerald-500/10 text-emerald-200",
              )}
            >
              <span className={cx("mr-1 select-none font-mono", fill ? "text-sky-300/80" : "text-emerald-300/80")} aria-hidden>+</span>
              {item.kind === "mapping" && name ? name : item.new}
            </ins>
            <WhyTip item={item} />
          </div>
        )}
        {item.kind === "mod_new" && <WhyTip item={item} className="mt-1.5" />}
      </div>
      <div className="flex items-start md:justify-end">
        {canEdit && (
          <button
            type="button"
            onClick={onToggle}
            aria-pressed={rejected}
            className={cx(
              "inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs transition-colors",
              rejected ? "bg-red-500/15 text-red-200 hover:bg-red-500/20" : "text-zinc-500 hover:bg-white/[0.06] hover:text-zinc-200",
            )}
            title={rejected ? "Вернуть: принять предложение" : "Отметить как ошибку ИИ — под строкой появится поле для причины"}
          >
            <X size={13} />
            {rejected ? "Ошибка ИИ" : "Ошибка?"}
          </button>
        )}
      </div>
    </div>
  );
}
