import { AlertTriangle, Check, CheckCheck, CheckCircle2, Copy, GitCompareArrows, Inbox, Pencil, PenLine, RotateCcw, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";

import { ApiError, api } from "../../api/client";
import type { MarketProposalDecision, MarketProposalGroup, MarketProposalItem, MarketProposalListing } from "../../api/types";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import { InfoTip } from "../board/Field";
import { RowMenu } from "../board/Menu";
import type { RowMenuItem } from "../board/Menu";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "../board/Modal";
import { Segmented } from "../board/Segmented";
import { Banner, EmptyState } from "../board/Surface";
import { TableFrame, Td, Th, THead, Tr } from "../board/Table";
import { cx } from "../board/cx";
import { ReasonFields } from "./EditReason";
import { fmt } from "./format";
import { closePreview, getPreviewRun, notifyProposalsChanged, subscribePreview } from "./previewStore";
import { REASON_KINDS, reasonReady } from "./reasonPrompt";
import type { EditReasonValue } from "./reasonPrompt";
import { SkeletonTable } from "../board/Skeleton";

/**
 * «Предпросмотр исправлений» (07.12.2026, раздел 161).
 *
 * Автозаполнение (ИИ-разметка, «Расшифровать заново», «Пересчитать разметку») не пишет в справочник само — оно
 * присылает предложения, а аналитик решает по каждому. Её собственные значения — истина: если она уже поставила
 * то же — предложение «совпало», если другое — её значение остаётся, а предложение забывается.
 *
 * 09.12.2026 (раздел 174, замечание заказчика «не понял, что мы на что меняем, хоть убей»): одна таблица BoardUI
 * на тип вместо карточек с чипами. В каждой строке — что правится (написание, характеристика, запись справочника),
 * тип правки с причиной в подсказке (i), «Сейчас» — красным, «Предлагается» — зелёным. У переноса написания
 * видно, какие характеристики сменятся вместе с записью; у новой модификации характеристики — текстом, как у
 * остальных строк. Действия строки — в меню «⋯» при наведении: «Согласовать» (применить сразу) и «Исправить»
 * (отметить ошибку с причиной — она уходит в журнал правок и в запросы ИИ-разметки).
 */

type Filter = "all" | "change" | "fill";
const GROUPS_STEP = 40;

/** Отмеченная ошибка: какие предложения отклоняются и почему. `anchor` — строка, под которой пишется причина;
 *  `null` — вся группа, причина под её заголовком. */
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
const COLUMNS = 6;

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

  /** Новая модификация тянет за собой привязки к ней: отклонили запись — отклонены и они (сервер делает то же). */
  const withChildren = (item: MarketProposalItem, group: MarketProposalGroup) =>
    item.kind === "mod_new" ? [item.id, ...group.items.filter((i) => i.kind === "mapping").map((i) => i.id)] : [item.id];

  const markError = (item: MarketProposalItem, group: MarketProposalGroup) => {
    if (!typeId) return;
    const ids = withChildren(item, group);
    const key = `i${item.id}`;
    setNotes((list) => [...without(list, ids), { key, ids, anchor: item.id, groupKey: group.key, typeId, value: EMPTY_REASON, done: false }]);
    setFocusNote(key);
  };
  const unmark = (item: MarketProposalItem, group: MarketProposalGroup) => {
    // Вернули привязку к новой модификации — сама модификация тоже не ошибка.
    const parent = item.kind === "mapping" ? group.items.find((i) => i.kind === "mod_new") : undefined;
    setNotes((list) => without(list, parent ? [item.id, parent.id] : [item.id]));
  };
  const markGroup = (group: MarketProposalGroup, reject: boolean) => {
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

  const send = async (accept: number[], scoped: Note[], inScope: Set<number>) => {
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
      notifyProposalsChanged();
      load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось применить решения");
    } finally {
      setBusy(false);
    }
  };

  /** Применить всё по типу или по окну: отмеченные ошибки — со своими причинами, остальное принимается. */
  const apply = (scope: "type" | "all") => {
    if (!data) return;
    const ids = scope === "type" ? items.map((i) => i.id) : allIds;
    const inScope = new Set(ids);
    setShown(GROUPS_STEP);
    void send(ids.filter((id) => !rejected.has(id)), notes.filter((n) => n.ids.some((id) => inScope.has(id))), inScope);
  };
  /** «Согласовать» в меню строки или группы — применить сразу, не дожидаясь остального. */
  const agree = (ids: number[]) => {
    const accept = ids.filter((id) => !rejected.has(id));
    if (accept.length) void send(accept, [], new Set(accept));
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
            ? `Автозаполнение предлагает ${fmt(data.total)} правок. Справочник изменится только после вашего решения; ваши значения главнее.`
            : "Автозаполнение присылает сюда предложения, а не меняет справочник само."
        }
      >
        {data && data.total > 0 && (
          <div className="mt-3">
            <Segmented<Filter>
              label="Какие правки показать"
              size="sm"
              value={filter}
              onChange={(v) => {
                setFilter(v);
                setShown(GROUPS_STEP);
              }}
              items={[
                { id: "all", label: "Все", count: counts.all },
                { id: "change", label: "Исправление", count: counts.change },
                { id: "fill", label: "Заполнение", count: counts.fill },
              ]}
            />
          </div>
        )}
      </ModalHeader>

      <ModalBody className="flex flex-col !py-3 md:flex-row md:gap-4">
        {!data ? (
          error ? <p className="m-auto text-sm text-zinc-500">{error}</p> : <SkeletonTable rows={8} columns={5} className="w-full" />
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
              // Список типов — узкий и закреплённый: место отдано таблице.
              <nav aria-label="Типы СИ" className="hidden max-h-full w-48 shrink-0 space-y-px overflow-y-auto md:sticky md:top-0 md:block md:self-start">
                {data.types.map((t) => {
                  const typeIds = new Set(t.groups.flatMap((g) => g.items.map((i) => i.id)));
                  const bad = [...typeIds].filter((id) => rejected.has(id)).length;
                  const open = notes.filter((n) => n.typeId === t.type_id && !n.done).length;
                  return (
                    <button
                      key={t.type_id}
                      type="button"
                      title={`${t.notation ?? t.mit_number} · ${t.mit_number}${t.manufacturer ? ` · ${t.manufacturer}` : ""}`}
                      onClick={() => {
                        setTypeId(t.type_id);
                        setShown(GROUPS_STEP);
                      }}
                      className={cx(
                        "flex w-full flex-col rounded-md px-2.5 py-1.5 text-left transition-colors",
                        t.type_id === typeId ? "bg-white/[0.07]" : "hover:bg-white/[0.04]",
                      )}
                    >
                      <span className="flex items-center justify-between gap-2 text-[13px] text-zinc-100">
                        <span className="truncate">{t.notation ?? t.mit_number}</span>
                        <span className="tabular-nums text-xs text-zinc-500">{t.count}</span>
                      </span>
                      <span className="truncate text-[11px] leading-4 text-zinc-500">
                        {t.mit_number}
                        {bad ? <span className="text-red-300"> · ошибок {bad}</span> : null}
                        {open ? <span className="text-amber-300"> · без причины {open}</span> : null}
                      </span>
                    </button>
                  );
                })}
              </nav>
            )}
            <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-3">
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
              <TableFrame className="min-h-0 flex-1" busy={busy}>
                <colgroup>
                  <col className="w-[26%]" />
                  <col className="w-[15%]" />
                  <col className="w-[24%]" />
                  <col className="w-[27%]" />
                  <col className="w-[6%]" />
                  <col className="w-10" />
                </colgroup>
                <THead>
                  <tr>
                    <Th>Что правится</Th>
                    <Th>Тип правки</Th>
                    <Th>Сейчас</Th>
                    <Th>Предлагается</Th>
                    <Th align="right">Поверок</Th>
                    <Th>
                      <span className="sr-only">Действия</span>
                    </Th>
                  </tr>
                </THead>
                {visibleGroups.slice(0, shown).map((group) => {
                  const full = current!.groups.find((g) => g.key === group.key) ?? group;
                  return (
                    <GroupRows
                      key={group.key}
                      group={group}
                      rejected={rejected}
                      notes={notesHere.filter((n) => n.groupKey === group.key)}
                      lastDone={lastDone}
                      canEdit={canEdit && !busy}
                      renames={renames}
                      onRename={(id, name) => setRenames((map) => ({ ...map, [id]: name }))}
                      onAgree={(item) => agree(withChildren(item, full))}
                      onMark={(item) => markError(item, full)}
                      onUnmark={(item) => unmark(item, full)}
                      onAgreeGroup={() => agree(full.items.map((i) => i.id))}
                      onMarkGroup={(reject) => markGroup(full, reject)}
                      onNoteChange={updateNote}
                      onNoteDrop={dropNote}
                    />
                  );
                })}
              </TableFrame>
              {visibleGroups.length > shown && (
                <div className="flex justify-center">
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
                Исправленные вами строки уйдут с причинами в журнал правок и в запросы ИИ. Если вы уже поставили своё значение, оно останется.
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
                onClick={() => apply("all")}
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
              onClick={() => apply("type")}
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

function ResultBanner({ result, onDismiss }: { result: MarketProposalDecision; onDismiss?: () => void }) {
  const parts = [
    result.accepted && `принято ${fmt(result.accepted)}`,
    result.agreed && `совпало с вашими значениями ${fmt(result.agreed)} — ИИ определил верно`,
    result.superseded && `оставлено ваше ${fmt(result.superseded)} — вы уже поставили другое`,
    result.rejected && `отклонено ${fmt(result.rejected)}`,
    result.dropped && `удалено записей без написаний (уборка справочника): ${fmt(result.dropped)}`,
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


/** Группа строк — одна запись справочника: всё, что к ней приводит (новая модификация, привязки, характеристики). */
function GroupRows({
  group,
  rejected,
  notes,
  lastDone,
  canEdit,
  renames,
  onRename,
  onAgree,
  onMark,
  onUnmark,
  onAgreeGroup,
  onMarkGroup,
  onNoteChange,
  onNoteDrop,
}: {
  group: MarketProposalGroup;
  rejected: Set<number>;
  notes: Note[];
  lastDone: Note | null;
  canEdit: boolean;
  renames: Record<number, string>;
  onRename: (id: number, name: string) => void;
  onAgree: (item: MarketProposalItem) => void;
  onMark: (item: MarketProposalItem) => void;
  onUnmark: (item: MarketProposalItem) => void;
  onAgreeGroup: () => void;
  onMarkGroup: (reject: boolean) => void;
  onNoteChange: (key: string, patch: Partial<Note>) => void;
  onNoteDrop: (key: string) => void;
}) {
  const created = group.items.find((i) => i.kind === "mod_new");
  const label = (created && renames[created.id]?.trim()) || group.label;
  const allRejected = group.items.every((i) => rejected.has(i.id));
  const groupNote = notes.find((n) => n.anchor === null);
  const groupMenu: RowMenuItem[] = allRejected
    ? [{ id: "unmark", label: "Это не ошибки", icon: RotateCcw, onAction: () => onMarkGroup(false) }]
    : [
        { id: "agree", label: `Согласовать все (${group.items.length})`, icon: CheckCircle2, onAction: onAgreeGroup },
        { id: "fix", label: "Исправить все", icon: PenLine, tone: "danger", onAction: () => onMarkGroup(true) },
      ];
  return (
    <tbody>
      <Tr className="bg-white/[0.025]">
        <Td colSpan={4} className="!h-9">
          <span className="flex min-w-0 items-center gap-2">
            <span className="text-xs text-zinc-500">Модификация</span>
            <span className="truncate font-medium text-zinc-100" title={label}>
              {label}
            </span>
            {group.is_new && (
              <Chip color="blue" size="sm">
                новая
              </Chip>
            )}
          </span>
        </Td>
        <Td align="right" className="!h-9 text-xs text-zinc-500">
          {group.weight > 0 ? fmt(group.weight) : ""}
        </Td>
        <Td className="!h-9">{canEdit && group.items.length > 1 && <RowMenu label="Действия с группой" items={groupMenu} />}</Td>
      </Tr>
      {groupNote && (
        <tr>
          <td colSpan={COLUMNS} className="p-0">
            <NoteEditor note={groupNote} lastDone={lastDone} onChange={onNoteChange} onDrop={onNoteDrop} />
          </td>
        </tr>
      )}
      {group.items.map((item) => {
        const note = notes.find((n) => n.anchor === item.id);
        return (
          <ProposalRows
            key={item.id}
            item={item}
            rejected={rejected.has(item.id)}
            canEdit={canEdit}
            targetName={item.kind === "mapping" && created ? label : undefined}
            name={item.kind === "mod_new" ? renames[item.id] ?? item.label : undefined}
            onRename={item.kind === "mod_new" ? (name) => onRename(item.id, name) : undefined}
            onAgree={() => onAgree(item)}
            onMark={() => onMark(item)}
            onUnmark={() => onUnmark(item)}
            note={note ? <NoteEditor note={note} lastDone={lastDone} onChange={onNoteChange} onDrop={onNoteDrop} /> : null}
          />
        );
      })}
    </tbody>
  );
}

const WHY_TITLE: Record<string, string> = {
  ai: "Решение ИИ-разметки",
  script: "Правило по описанию типа",
  rule: "Правило по коду обозначения",
  auto: "Привязка по шаблону названия",
  consequence: "Следствие новой привязки",
  import: "Из загруженного Excel",
  cleanup: "Уборка справочника",
};
const CONFIDENCE: Record<string, string> = { high: "высокая", medium: "средняя", low: "низкая" };

/** Причина правки — одна подсказка (i) у типа правки: кто решил, почему, уверенность, коды и листы описания. */
function ReasonTip({ item }: { item: MarketProposalItem }) {
  const evidence = item.evidence.filter((e) => e.code || e.quote).slice(0, 3);
  const confidence = item.why_confidence ?? item.confidence;
  return (
    <InfoTip
      icon="info"
      label="Причина правки"
      className="opacity-0 group-hover/row:opacity-100 data-[focus-visible]:opacity-100"
    >
      <span className="block space-y-1.5 whitespace-normal">
        <span className="block font-medium text-zinc-100">{WHY_TITLE[item.why_by ?? "ai"] ?? WHY_TITLE.ai}</span>
        <span className="block">{item.why ?? "Объяснение к этой правке не сохранено."}</span>
        {confidence && CONFIDENCE[confidence] && <span className="block text-zinc-400">Уверенность: {CONFIDENCE[confidence]}</span>}
        {evidence.map((e, i) => (
          <span key={i} className="block text-zinc-400">
            {[e.code && `код ${e.code}`, e.page && `лист ${e.page}`].filter(Boolean).join(", ")}
            {e.quote && e.quote !== item.why ? `${e.code || e.page ? ": " : ""}«${e.quote}»` : ""}
          </span>
        ))}
      </span>
    </InfoTip>
  );
}

/** Значение «сейчас» / «предлагается»: заголовок и строки характеристик, красным или зелёным. */
function Value({
  tone,
  title,
  lines,
  empty,
  muted,
  struck,
  extra,
}: {
  tone: "old" | "new";
  title?: string | null;
  lines?: { label: string; value: string | null }[];
  empty?: string;
  muted?: string | null;
  struck?: boolean;
  extra?: ReactNode;
}) {
  if (!title && !lines?.length && !extra) return <span className="text-xs text-zinc-600">{empty ?? "не задано"}</span>;
  return (
    <div
      className={cx(
        "min-w-0 rounded-md px-2 py-1",
        tone === "old" ? "bg-red-500/[0.08] text-red-200" : "bg-emerald-500/[0.08] text-emerald-200",
        struck && "bg-white/[0.03] text-zinc-500 line-through",
      )}
    >
      {title && <div className="break-words font-medium">{title}</div>}
      {extra}
      {lines && lines.length > 0 && (
        <dl className="mt-0.5 grid grid-cols-[auto_1fr] gap-x-2 text-xs">
          {lines.map((line) => (
            <div key={line.label} className="contents">
              <dt className={cx("first-letter:uppercase", struck ? "text-zinc-600" : tone === "old" ? "text-red-300/60" : "text-emerald-300/60")}>{line.label}</dt>
              <dd className="min-w-0 break-words">{line.value ?? "не задано"}</dd>
            </div>
          ))}
        </dl>
      )}
      {muted && <div className="mt-0.5 text-xs text-zinc-500">{muted}</div>}
    </div>
  );
}

function ProposalRows({
  item,
  rejected,
  canEdit,
  targetName,
  name,
  onRename,
  onAgree,
  onMark,
  onUnmark,
  note,
}: {
  item: MarketProposalItem;
  rejected: boolean;
  canEdit: boolean;
  targetName?: string;
  name?: string;
  onRename?: (name: string) => void;
  onAgree: () => void;
  onMark: () => void;
  onUnmark: () => void;
  note: ReactNode;
}) {
  const spelling = item.kind === "mapping" || item.kind === "variant_field";
  const subject =
    item.kind === "mod_new" ? (
      <>
        <div className="text-zinc-200">Справочник модификаций</div>
        <div className="text-xs text-zinc-500">новая запись</div>
      </>
    ) : spelling ? (
      <>
        <div className="break-all font-mono text-[12px] leading-5 text-zinc-200">{item.label}</div>
        <div className="text-xs text-zinc-500">
          {item.kind === "mapping" ? "написание из поверок" : `написание · ${item.field_label}`}
          {item.old_source && item.change === "change" ? ` · сейчас: ${item.old_source}` : ""}
        </div>
      </>
    ) : (
      <>
        <div className="text-zinc-200">{item.field_label}</div>
        <div className="text-xs text-zinc-500">характеристика модификации{item.old_source ? ` · сейчас: ${item.old_source}` : ""}</div>
      </>
    );

  let before: ReactNode;
  let after: ReactNode;
  if (item.kind === "mod_new") {
    before = <span className="text-xs text-zinc-600">записи нет</span>;
    after = (
      <Value
        tone="new"
        struck={rejected}
        extra={<NewModName name={name ?? item.label} original={item.label} editable={canEdit && !rejected && !!onRename} onChange={onRename} />}
        lines={(item.fields ?? []).map((f) => ({ label: f.label, value: f.value }))}
      />
    );
  } else if (item.kind === "mapping") {
    const diff = item.diff ?? [];
    before =
      item.change === "fill" ? (
        <span className="text-xs text-zinc-600">не размечено</span>
      ) : (
        <Value
          tone="old"
          title={item.old}
          lines={diff.map((d) => ({ label: d.label, value: d.old }))}
          muted={item.old_junk ? "не модификация — запись удалится при уборке" : null}
        />
      );
    after = (
      <Value
        tone="new"
        struck={rejected}
        title={targetName ?? item.new}
        lines={diff.map((d) => ({ label: d.label, value: d.new }))}
        muted={item.change === "change" && diff.length === 0 ? "характеристики те же" : null}
      />
    );
  } else {
    before = item.change === "fill" ? <span className="text-xs text-zinc-600">не задано</span> : <Value tone="old" title={item.old} />;
    after = <Value tone="new" struck={rejected} title={item.new} />;
  }

  const menu: RowMenuItem[] = rejected
    ? [{ id: "unmark", label: "Это не ошибка", icon: RotateCcw, onAction: onUnmark }]
    : [
        { id: "agree", label: item.kind === "mod_new" ? "Согласовать с привязками" : "Согласовать", icon: CheckCircle2, onAction: onAgree },
        { id: "fix", label: "Исправить", icon: PenLine, tone: "danger", onAction: onMark },
      ];

  return (
    <>
      <Tr className={cx("align-top hover:bg-white/[0.02]", rejected && "bg-red-500/[0.04] hover:bg-red-500/[0.05]")}>
        <Td className="!align-top">{subject}</Td>
        <Td className="!align-top">
          <span className="inline-flex items-center gap-1.5 text-zinc-300">
            {item.type_label}
            <ReasonTip item={item} />
          </span>
          {rejected && <div className="text-xs text-red-300">отмечено как ошибка</div>}
        </Td>
        <Td className="!align-top">{before}</Td>
        <Td className="!align-top">{after}</Td>
        <Td align="right" className="!align-top text-zinc-400">
          {item.weight > 0 ? fmt(item.weight) : "—"}
        </Td>
        <Td className="!align-top">{canEdit && <RowMenu items={menu} />}</Td>
      </Tr>
      {note && (
        <tr>
          <td colSpan={COLUMNS} className="p-0">
            {note}
          </td>
        </tr>
      )}
    </>
  );
}

/** Имя новой модификации: можно поправить до принятия (раздел 172) — как принято у аналитика. Ток и напряжение
 *  в имени сервер не примет: это полное обозначение, а не модификация. */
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
      <input
        autoFocus
        value={name}
        onChange={(event) => onChange(event.target.value)}
        onBlur={() => setEditing(false)}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === "Escape") setEditing(false);
        }}
        aria-label="Название новой модификации"
        className="h-8 w-full rounded-md border border-white/[0.12] bg-zinc-900 px-2 text-sm text-zinc-100 outline-none focus:border-emerald-400/60"
      />
    );
  }
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-2">
      <span className="break-words font-medium">{name}</span>
      {editable && (
        <button
          type="button"
          onClick={() => setEditing(true)}
          className="inline-flex h-6 items-center gap-1 rounded px-1 text-xs text-emerald-300/70 transition-colors hover:bg-white/[0.06] hover:text-emerald-100"
          title="Поправить название до принятия"
        >
          <Pencil size={12} aria-hidden />
          Изменить имя
        </button>
      )}
      {name !== original && <span className="w-full text-xs text-zinc-500 no-underline">предложено ИИ: {original}</span>}
    </div>
  );
}
