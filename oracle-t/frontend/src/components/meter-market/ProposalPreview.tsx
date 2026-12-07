import { ArrowRight, Check, CheckCheck, GitCompareArrows, Inbox, Sparkles, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";

import { ApiError, api } from "../../api/client";
import type { MarketProposalDecision, MarketProposalGroup, MarketProposalItem, MarketProposalListing } from "../../api/types";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "../board/Modal";
import { Segmented } from "../board/Segmented";
import { Banner, EmptyState } from "../board/Surface";
import { cx } from "../board/cx";
import { ReasonFields } from "./EditReason";
import { fmt } from "./format";
import { closePreview, getPreviewRun, notifyProposalsChanged, subscribePreview } from "./previewStore";
import { reasonReady } from "./reasonPrompt";
import type { EditReasonValue } from "./reasonPrompt";

/**
 * «Предпросмотр исправлений» (07.12.2026, раздел 161).
 *
 * Автозаполнение (ИИ-разметка, «Расшифровать заново», «Пересчитать разметку») больше не пишет в справочник —
 * оно присылает предложения, и аналитик видит их как дифф в GitHub: красным зачёркнуто то, что было, зелёным —
 * что станет, синим — что заполнится впервые. Каждую строку можно отметить «Ошибка ИИ»; отклонение уходит
 * с причиной в журнал правок и в запросы ИИ-разметки. Её собственные значения — истина: если она уже
 * поставила то же — предложение «совпало», если другое — её значение остаётся, а предложение забывается.
 */

type Filter = "all" | "change" | "fill";
const GROUPS_STEP = 40;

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
  const [rejected, setRejected] = useState<Set<number>>(new Set());
  const [reason, setReason] = useState<EditReasonValue>({ reason: "", reason_kind: "ai_wrong" });
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<MarketProposalDecision | null>(null);
  const [shown, setShown] = useState(GROUPS_STEP);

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
  const rejectedHere = items.filter((i) => rejected.has(i.id)).length;
  const allIds = data?.types.flatMap((t) => t.groups.flatMap((g) => g.items.map((i) => i.id))) ?? [];
  const rejectedAll = allIds.filter((id) => rejected.has(id)).length;

  const toggle = (item: MarketProposalItem, group: MarketProposalGroup) => {
    setRejected((prev) => {
      const next = new Set(prev);
      const reject = !next.has(item.id);
      // Новая модификация отклонена — и привязки к ней (сервер делает то же).
      const ids = item.kind === "mod_new" ? group.items.filter((i) => i.kind === "mapping").map((i) => i.id).concat(item.id) : [item.id];
      ids.forEach((id) => (reject ? next.add(id) : next.delete(id)));
      if (!reject && item.kind === "mapping") {
        const parent = group.items.find((i) => i.kind === "mod_new");
        if (parent) next.delete(parent.id);
      }
      return next;
    });
  };
  const toggleGroup = (group: MarketProposalGroup, reject: boolean) =>
    setRejected((prev) => {
      const next = new Set(prev);
      group.items.forEach((i) => (reject ? next.add(i.id) : next.delete(i.id)));
      return next;
    });

  const apply = async (scope: "type" | "all") => {
    if (!data) return;
    const ids = scope === "type" ? items.map((i) => i.id) : allIds;
    const reject = ids.filter((id) => rejected.has(id));
    const accept = ids.filter((id) => !rejected.has(id));
    setBusy(true);
    setError(null);
    try {
      const decision = await api.post<MarketProposalDecision>("/meter-market/proposals/decide", {
        accept,
        reject,
        ...(reject.length ? { reason: reason.reason.trim(), reason_kind: reason.reason_kind } : {}),
      });
      setResult(decision);
      setRejected((prev) => new Set([...prev].filter((id) => !ids.includes(id))));
      setShown(GROUPS_STEP);
      notifyProposalsChanged();
      load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось применить решения");
    } finally {
      setBusy(false);
    }
  };

  const needReason = rejectedHere > 0 && !reasonReady(reason);
  const multi = (data?.types.length ?? 0) > 1;

  return (
    <Modal
      isOpen
      onOpenChange={(open) => !open && !busy && onClose()}
      size="full"
      isDismissable={!busy && rejected.size === 0}
      className="h-[min(880px,calc(100vh-3rem))]"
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
              <nav aria-label="Типы СИ" className="hidden w-60 shrink-0 space-y-0.5 overflow-y-auto md:block">
                {data.types.map((t) => {
                  const bad = t.groups.reduce((n, g) => n + g.items.filter((i) => rejected.has(i.id)).length, 0);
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
                      <span className="truncate text-xs text-zinc-500">
                        {t.mit_number}
                        {t.manufacturer ? ` · ${t.manufacturer}` : ""}
                        {bad ? <span className="text-red-300"> · ошибок {bad}</span> : null}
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
                  canEdit={canEdit}
                  onToggle={(item) => toggle(item, current!.groups.find((g) => g.key === group.key) ?? group)}
                  onToggleGroup={(reject) => toggleGroup(group, reject)}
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
        <ModalFooter className="!flex-col !items-stretch gap-3">
          {rejectedHere > 0 && (
            <div className="max-h-[40vh] overflow-y-auto rounded-xl border border-red-400/15 bg-red-500/[0.04] p-3">
              <ReasonFields
                value={reason}
                onChange={setReason}
                required
                compact
                hint={`Отмечено ошибок: ${rejectedHere}. Одна причина на все отмеченные — она попадёт в журнал правок и в запросы ИИ при разметке этого типа и производителя.`}
              />
            </div>
          )}
          <div className="flex flex-col-reverse gap-2 lg:flex-row lg:items-center lg:justify-between">
            <p className="min-w-0 text-xs text-zinc-500">
              {canEdit ? (
                <>
                  Примется <span className="text-emerald-300">{items.length - rejectedHere}</span> · отклонится{" "}
                  <span className="text-red-300">{rejectedHere}</span>. Если вы уже поставили своё значение, оно останется.
                </>
              ) : (
                "Решения принимают аналитик и администратор — у вас просмотр."
              )}
            </p>
            <div className="flex shrink-0 flex-col-reverse gap-2 md:flex-row md:justify-end">
              <Button variant="ghost" onClick={onClose} disabled={busy}>
                Решить позже
              </Button>
              {multi && (
                <Button
                  variant="secondary"
                  icon={CheckCheck}
                  disabled={!canEdit || (rejectedAll > 0 && !reasonReady(reason))}
                  busy={busy}
                  onClick={() => void apply("all")}
                  title="Все типы в окне: отмеченные ошибки отклоняются, остальное принимается"
                >
                  Применить по всем типам · {fmt(allIds.length)}
                </Button>
              )}
              <Button variant="primary" icon={Check} disabled={!canEdit || needReason} busy={busy} onClick={() => void apply("type")}>
                {multi ? "Применить к этому типу" : "Применить"} · {fmt(items.length)}
              </Button>
            </div>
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
  ].filter(Boolean);
  return (
    <Banner tone="success" icon={Check} title="Решения применены" onDismiss={onDismiss}>
      {parts.join(" · ") || "изменений нет"}
    </Banner>
  );
}

function GroupCard({
  group,
  rejected,
  canEdit,
  onToggle,
  onToggleGroup,
}: {
  group: MarketProposalGroup;
  rejected: Set<number>;
  canEdit: boolean;
  onToggle: (item: MarketProposalItem) => void;
  onToggleGroup: (reject: boolean) => void;
}) {
  const allRejected = group.items.every((i) => rejected.has(i.id));
  return (
    <section className="overflow-hidden rounded-xl border border-white/[0.08]">
      <header className="flex items-center justify-between gap-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate text-sm font-medium text-zinc-100" title={group.label}>
            {group.label}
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
      <ul className="divide-y divide-white/[0.05]">
        {group.items.map((item) => (
          <DiffRow key={item.id} item={item} rejected={rejected.has(item.id)} canEdit={canEdit} onToggle={() => onToggle(item)} />
        ))}
      </ul>
    </section>
  );
}

function DiffRow({ item, rejected, canEdit, onToggle }: { item: MarketProposalItem; rejected: boolean; canEdit: boolean; onToggle: () => void }) {
  const subject =
    item.kind === "mapping" || item.kind === "variant_field" ? (
      <span className="break-all font-mono text-[12px] text-zinc-200">{item.label}</span>
    ) : (
      <span className="text-zinc-300">{item.kind === "mod_new" ? "Завести модификацию" : item.field_label}</span>
    );
  const what = item.kind === "mapping" ? "модификация" : item.kind === "variant_field" ? item.field_label : null;
  const fill = item.change === "fill";
  return (
    <li className={cx("grid grid-cols-1 gap-x-4 gap-y-1.5 px-4 py-2.5 text-sm md:grid-cols-[minmax(0,1.1fr)_minmax(0,1.6fr)_auto]", rejected && "bg-red-500/[0.04]")}>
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
            ) : (
              rejected ? (
                <span className="rounded-md bg-white/[0.06] px-1.5 py-0.5 text-zinc-200" title="Останется как есть">
                  {item.old}
                </span>
              ) : (
                <del className="rounded-md bg-red-500/10 px-1.5 py-0.5 text-red-200 decoration-red-300/50">
                  <span className="mr-1 select-none font-mono text-red-300/80" aria-hidden>−</span>
                  {item.old}
                </del>
              )
            )}
            <ArrowRight size={13} className="shrink-0 text-zinc-600" aria-hidden />
            <ins
              className={cx(
                "rounded-md px-1.5 py-0.5 no-underline",
                rejected ? "bg-white/[0.04] text-zinc-500 line-through" : fill ? "bg-sky-500/10 text-sky-200" : "bg-emerald-500/10 text-emerald-200",
              )}
            >
              <span className={cx("mr-1 select-none font-mono", fill ? "text-sky-300/80" : "text-emerald-300/80")} aria-hidden>+</span>
              {item.new}
            </ins>
          </div>
        )}
        {item.why && (
          <p className="mt-1 line-clamp-2 text-xs text-zinc-500" title={item.why}>
            <Sparkles size={11} className="mr-1 inline text-zinc-600" aria-hidden />
            {item.why}
          </p>
        )}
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
            title={rejected ? "Вернуть: принять предложение" : "Отметить как ошибку ИИ — отклонится с причиной"}
          >
            <X size={13} />
            {rejected ? "Ошибка ИИ" : "Ошибка?"}
          </button>
        )}
      </div>
    </li>
  );
}
