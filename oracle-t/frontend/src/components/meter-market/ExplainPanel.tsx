import { ArrowLeft, Columns3, Download, ExternalLink, Pencil, Shuffle } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import { ApiError, api, downloadFile } from "../../api/client";
import type { MarketExplain, MarketExplainPosition, MarketModification, MarketSample } from "../../api/types";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import type { ChipColor } from "../board/Chip";
import { Drawer, DrawerBody, DrawerFooter, DrawerHeader, DrawerSection } from "../board/Drawer";
import { toast } from "../board/Feedback";
import { Checkbox, InfoTip, Input } from "../board/Field";
import { Modal, ModalBody, ModalHeader } from "../board/Modal";
import { SearchField } from "../board/SearchField";
import { Segmented } from "../board/Segmented";
import { Banner, EmptyState } from "../board/Surface";
import { Pagination, THead, TableFrame, Td, Th, Tr } from "../board/Table";
import { cx } from "../board/cx";
import { fmt } from "./format";
import { ModificationForm, NO_RIGHT } from "./ModificationForm";
import { withReason } from "./reasonPrompt";
import { bumpReport } from "./reportStore";
import { ValueEditor } from "./ValueEditor";
import type { EditField } from "./ValueEditor";
import { VariantMapper } from "./VariantMapper";

/**
 * Детализация итогового числа «Рынка ПУ» (замечания 09.11.2026, раздел 92).
 *
 * Клик по числу отчёта открывает панель: сколько учтено и исключено, по каким причинам, перечень позиций
 * (написание модификации или исполнение) с документом-основанием и применёнными правилами, сравнение нескольких
 * позиций рядом, сверка с ручным подсчётом (расхождение в пределах допуска — не ошибка алгоритма) и Excel.
 *
 * 07.12.2026 (раздел 163): та же боковая панель, что в «Приборах», и тот же порядок — перечень таблицей,
 * позиция открывается внутри панели (стрелка «назад» возвращает к перечню), интерфейс и ПП 890 правятся тем же
 * редактором `ValueEditor`, что и в «Приборах» (выбор «обозначение / модификация», причина правки). После правки
 * детализация собирается заново, а числа отчёта под панелью обновляются сами.
 */

export interface ExplainScope {
  kind: "overview" | "localization";
  title: string;
  params: Record<string, string | number | null | undefined>;
}

const PAGE_SIZE = 50;
const MAPPED_BY: Record<string, string> = {
  import: "по шаблону справочника аналитика",
  auto: "автоматически по ключу написания",
  manual: "вручную аналитиком",
  ai: "ИИ по структуре обозначения из описания типа",
};
const SMART_COLOR: Record<MarketExplainPosition["smart"]["key"], ChipColor> = { yes: "blue", no: "neutral", nodata: "amber" };

type Mode =
  | { kind: "list" }
  | { kind: "position"; key: string; variantId: number | null }
  | { kind: "value"; key: string; variantId: number; field: EditField }
  | { kind: "remap"; key: string; variantId: number }
  | { kind: "modification"; key: string; variantId: number | null; typeId: number; modificationId: number };

function query(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") search.set(key, String(value));
  }
  return search.toString();
}

function pct(value: number): string {
  return `${value.toLocaleString("ru-RU", { maximumFractionDigits: 2 })} %`;
}

export function SmartBadge({ smart }: { smart: MarketExplainPosition["smart"] }) {
  return (
    <Chip size="sm" color={SMART_COLOR[smart.key]} title={smart.reason}>
      ПП 890: {smart.status}
    </Chip>
  );
}

export function ExplainPanel({ scope, onClose, canEdit = false }: { scope: ExplainScope | null; onClose: () => void; canEdit?: boolean }) {
  // Панель закрывается с анимацией — пока она уезжает, показываем последний показатель.
  const [lastScope, setLastScope] = useState(scope);
  if (scope && scope !== lastScope) setLastScope(scope);
  const shown = scope ?? lastScope;
  const params = useMemo(() => (shown ? query({ kind: shown.kind, title: shown.title, ...shown.params }) : ""), [shown]);
  const [data, setData] = useState<MarketExplain | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"included" | "excluded">("included");
  const [reason, setReason] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [picked, setPicked] = useState<string[]>([]);
  const [comparing, setComparing] = useState(false);
  const [manual, setManual] = useState("");
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<Mode>({ kind: "list" });
  // Правка написания меняет состав позиций — детализация собирается заново.
  const [reload, setReload] = useState(0);

  // Новый показатель — с чистого листа.
  const [scopeSeen, setScopeSeen] = useState(scope);
  if (scope && scope !== scopeSeen) {
    setScopeSeen(scope);
    setTab("included");
    setReason(null);
    setSearch("");
    setPage(0);
    setPicked([]);
    setManual("");
    setMode({ kind: "list" });
    setData(null);
  }

  const isOpen = scope !== null;
  useEffect(() => {
    if (!isOpen || !params) return;
    let cancelled = false;
    setError(null);
    api
      .get<MarketExplain>(`/meter-market/explain?${params}`)
      .then((result) => !cancelled && setData(result))
      .catch((err) => !cancelled && setError(err instanceof ApiError ? err.message : "Не удалось собрать детализацию"));
    return () => {
      cancelled = true;
    };
  }, [params, reload, isOpen]);

  const list = useMemo(() => {
    if (!data) return [];
    const needle = search.trim().toLowerCase();
    return data.positions.filter((p) => {
      if (tab === "included" ? !p.counted : !p.excluded) return false;
      if (reason && !(p.basis === reason && p.counted) && !p.exclusions.some((e) => e.reason === reason)) return false;
      if (!needle) return true;
      return [p.manufacturer, p.mit_number, p.notation, p.modification, p.raw].some((v) => v?.toLowerCase().includes(needle));
    });
  }, [data, tab, reason, search]);
  useEffect(() => setPage(0), [tab, reason, search]);

  const togglePick = (key: string) =>
    setPicked((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : prev.length >= 4 ? prev : [...prev, key]));

  const exportXlsx = async () => {
    setBusy(true);
    try {
      await downloadFile(`/meter-market/explain.xlsx?${params}`, "Рынок ПУ — детализация.xlsx");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Не удалось выгрузить детализацию", "error");
    } finally {
      setBusy(false);
    }
  };

  const fail = (err: unknown, fallback: string) => toast(err instanceof ApiError ? err.message : fallback, "error");
  const changed = (message: string) => {
    toast(message);
    setReload((n) => n + 1);
    bumpReport();
  };

  const includedPositions = data?.positions.filter((p) => p.counted).length ?? 0;
  const excludedPositions = data?.positions.filter((p) => p.excluded).length ?? 0;
  const comparePositions = data ? (picked.map((k) => data.positions.find((p) => p.key === k)).filter(Boolean) as MarketExplainPosition[]) : [];
  // После правки ключ позиции может смениться (написание переехало к другой модификации) — ищем и по написанию.
  const position =
    mode.kind === "list" || !data
      ? null
      : (data.positions.find((p) => p.key === mode.key) ?? (mode.variantId !== null ? data.positions.find((p) => p.variant_id === mode.variantId) : undefined) ?? null);
  const editing = mode.kind === "value" || mode.kind === "remap" || mode.kind === "modification";
  const back = () => setMode(mode.kind === "position" || !position ? { kind: "list" } : { kind: "position", key: position.key, variantId: position.variant_id });

  return (
    <>
      <Drawer isOpen={scope !== null} onOpenChange={(open) => !open && onClose()} size="xl" isDismissable={!editing} label="Детализация показателя">
        {shown && (
          <>
            <DrawerHeader
              title={position ? (position.raw ?? position.modification ?? "Позиция") : shown.title}
              description={
                position
                  ? [position.mit_number, position.notation, position.manufacturer].filter(Boolean).join(" · ")
                  : `Детализация показателя · ${data?.period ?? "…"}`
              }
              onClose={onClose}
              leading={
                mode.kind !== "list" ? <Button size="sm" variant="ghost" iconOnly icon={ArrowLeft} aria-label="Назад" onClick={back} /> : undefined
              }
            />

            {mode.kind === "list" && (
              <DrawerBody>
                {error && <Banner tone="error">{error}</Banner>}
                {!data && !error && <p className="py-16 text-center text-sm text-zinc-500">Собираю позиции…</p>}
                {data && (
                  <>
                    <div className="mb-6 flex flex-wrap items-end gap-x-10 gap-y-3">
                      <div>
                        <div className="text-3xl font-semibold tabular-nums tracking-tight text-white">{fmt(data.value)}</div>
                        <p className="mt-1 text-xs text-zinc-500">учтено · позиций {fmt(includedPositions)}</p>
                      </div>
                      <div>
                        <div className="text-xl font-semibold tabular-nums text-zinc-400">{fmt(data.excluded)}</div>
                        <p className="mt-1 text-xs text-zinc-500">исключено · позиций {fmt(excludedPositions)}</p>
                      </div>
                      <ManualCheck data={data} value={manual} onChange={setManual} />
                    </div>

                    <DrawerSection title="Основания и причины" action={<InfoTip>Щелчок по строке оставляет в перечне только эти позиции.</InfoTip>}>
                      <TableFrame>
                        <tbody>
                          {data.reasons.map((r) => (
                            <Tr
                              key={`${r.included}-${r.reason}`}
                              interactive
                              selected={reason === r.reason}
                              onClick={() => {
                                setReason(reason === r.reason ? null : r.reason);
                                setTab(r.included ? "included" : "excluded");
                              }}
                            >
                              <Td className="w-28">
                                <Chip size="sm" color={r.included ? "blue" : "neutral"}>
                                  {r.included ? "учтено" : "исключено"}
                                </Chip>
                              </Td>
                              <Td className="text-zinc-300">{r.reason}</Td>
                              <Td align="right" className="text-zinc-200">
                                {fmt(r.count)}
                              </Td>
                            </Tr>
                          ))}
                        </tbody>
                      </TableFrame>
                    </DrawerSection>

                    <DrawerSection title="Позиции">
                      <div className="mb-3 flex flex-wrap items-center gap-2">
                        <Segmented
                          label="Учтено или исключено"
                          value={tab}
                          onChange={setTab}
                          items={[
                            { id: "included", label: `Учтено · ${fmt(includedPositions)}` },
                            { id: "excluded", label: `Исключено · ${fmt(excludedPositions)}` },
                          ]}
                        />
                        <SearchField className="min-w-[12rem] flex-1" label="Поиск по позициям" placeholder="ГРСИ, модификация, написание" value={search} onChange={setSearch} />
                        <Button icon={Download} busy={busy} onClick={() => void exportXlsx()}>
                          Excel
                        </Button>
                      </div>
                      {reason && (
                        <div className="mb-2 flex items-center gap-2 text-xs text-zinc-500">
                          Только «{reason}»
                          <Button size="xs" variant="ghost" onClick={() => setReason(null)}>
                            Показать все
                          </Button>
                        </div>
                      )}
                      {list.length === 0 ? (
                        <EmptyState title="Позиций нет" />
                      ) : (
                        <>
                          <TableFrame>
                            <THead>
                              <tr>
                                <Th className="w-10 !pr-0">
                                  <InfoTip label="Сравнение">Отметьте от 2 до 4 позиций и нажмите «Сравнить».</InfoTip>
                                </Th>
                                <Th>Модификация и написание</Th>
                                <Th>ПП 890</Th>
                                <Th align="right">{tab === "included" ? "Учтено" : "Исключено"}</Th>
                              </tr>
                            </THead>
                            <tbody>
                              {list.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).map((p) => (
                                <Tr key={p.key} interactive selected={picked.includes(p.key)} onClick={() => setMode({ kind: "position", key: p.key, variantId: p.variant_id })}>
                                  <Td className="w-10 !pr-0" onClick={(e) => e.stopPropagation()}>
                                    <Checkbox ariaLabel={`Сравнить ${p.raw ?? p.modification ?? p.key}`} isSelected={picked.includes(p.key)} onChange={() => togglePick(p.key)} />
                                  </Td>
                                  <Td className="max-w-[28rem]">
                                    <span className={cx("block truncate", p.modification ? "text-zinc-100" : "text-amber-300")}>
                                      {p.modification ?? "не размечено"}
                                      <span className="ml-2 text-xs text-zinc-500">
                                        {p.mit_number} · {p.manufacturer}
                                      </span>
                                    </span>
                                    {p.raw && <span className="block truncate font-mono text-xs text-zinc-500">{p.raw}</span>}
                                    <span className="block truncate text-xs text-zinc-500">
                                      {tab === "included" ? p.basis : p.exclusions.map((e) => e.reason).join("; ")}
                                    </span>
                                  </Td>
                                  <Td>
                                    <SmartBadge smart={p.smart} />
                                  </Td>
                                  <Td align="right" className="text-zinc-200">
                                    {fmt(tab === "included" ? p.counted : p.excluded)}
                                  </Td>
                                </Tr>
                              ))}
                            </tbody>
                          </TableFrame>
                          <Pagination page={page} pageSize={PAGE_SIZE} total={list.length} onPage={setPage} />
                        </>
                      )}
                    </DrawerSection>
                  </>
                )}
              </DrawerBody>
            )}
            {/* Выбор для сравнения — в подвале самой панели: всё вне панели react-aria закрывает затемнением. */}
            {mode.kind === "list" && picked.length > 0 && (
              <DrawerFooter className="justify-between">
                <span className="text-[13px] text-zinc-300">
                  Для сравнения: {picked.length} из 4{picked.length < 2 ? " — отметьте ещё одну" : ""}
                </span>
                <div className="flex gap-2">
                  <Button variant="ghost" onClick={() => setPicked([])}>
                    Снять
                  </Button>
                  <Button variant="primary" icon={Columns3} disabled={picked.length < 2} onClick={() => setComparing(true)}>
                    Сравнить
                  </Button>
                </div>
              </DrawerFooter>
            )}

            {mode.kind !== "list" && !position && (
              <DrawerBody>
                <p className="py-16 text-center text-sm text-zinc-500">{data ? "Позиция ушла из этого показателя после правки." : "Собираю позиции…"}</p>
              </DrawerBody>
            )}
            {mode.kind === "position" && position && (
              <PositionView
                position={position}
                period={typeof shown.params.period === "string" ? shown.params.period : null}
                canEdit={canEdit}
                onEdit={(field) => position.variant_id !== null && setMode({ kind: "value", key: position.key, variantId: position.variant_id, field })}
                onRemap={() => position.variant_id !== null && setMode({ kind: "remap", key: position.key, variantId: position.variant_id })}
                onEditModification={() =>
                  position.modification_id !== null &&
                  setMode({ kind: "modification", key: position.key, variantId: position.variant_id, typeId: position.type_id, modificationId: position.modification_id })
                }
              />
            )}
            {mode.kind === "value" && position && (
              <ValueEditor key={`${mode.variantId}:${mode.field}`} variantId={mode.variantId} field={mode.field} onClose={back} onDone={changed} onError={fail} />
            )}
            {mode.kind === "modification" && position && (
              <ModificationEditor
                typeId={mode.typeId}
                modificationId={mode.modificationId}
                onCancel={back}
                onSaved={(message) => {
                  changed(message);
                  back();
                }}
                fail={fail}
              />
            )}
            {mode.kind === "remap" && position && (
              <DrawerBody>
                <VariantMapper
                  typeId={position.type_id}
                  variantId={mode.variantId}
                  raw={position.raw ?? ""}
                  currentModificationId={position.modification_id}
                  canEdit={canEdit}
                  fail={fail}
                  onDone={(message) => {
                    changed(message);
                    setMode({ kind: "position", key: position.key, variantId: mode.variantId });
                  }}
                />
              </DrawerBody>
            )}
          </>
        )}
      </Drawer>

      <Modal isOpen={comparing && comparePositions.length > 1} onOpenChange={setComparing} size="full">
        <ModalHeader title={`Сравнение позиций · ${comparePositions.length}`} onClose={() => setComparing(false)} />
        <ModalBody>
          <ComparePositions positions={comparePositions} />
        </ModalBody>
      </Modal>
    </>
  );
}

/** Сверка с ручным подсчётом: расхождение в пределах допуска — не ошибка алгоритма. */
function ManualCheck({ data, value, onChange }: { data: MarketExplain; value: string; onChange: (v: string) => void }) {
  const manual = Number(value.replace(/\s/g, "").replace(",", "."));
  const valid = value.trim() !== "" && Number.isFinite(manual) && manual > 0;
  const diff = valid ? data.value - manual : 0;
  const share = valid ? (Math.abs(diff) / manual) * 100 : 0;
  const within = share <= data.tolerance_pct;
  const excluded = data.reasons.filter((r) => !r.included).slice(0, 4);
  const nodata = data.reasons.filter((r) => r.included && r.reason.includes("не размечено"));
  return (
    <div className="ml-auto min-w-[16rem] max-w-sm">
      <div className="flex items-center gap-2">
        <div className="w-36">
          <Input inputMode="numeric" value={value} onChange={(e) => onChange(e.target.value)} placeholder="Ваше число" aria-label="Ручной подсчёт" className="tabular-nums" />
        </div>
        <InfoTip label="Откуда расхождение">
          Сверка с ручным подсчётом. Расхождение до {pct(data.tolerance_pct)} — не ошибка алгоритма. Обычные причины: {data.late_publication};
          {nodata.map((r) => ` ${fmt(r.count)} учтённых поверок без разметки написания;`)}
          {excluded.map((r) => ` исключено ${fmt(r.count)} — ${r.reason};`)} сверить по позициям — в Excel.
        </InfoTip>
      </div>
      {valid && (
        <p className={cx("mt-1 text-xs", within ? "text-zinc-400" : "text-amber-300")}>
          {diff > 0 ? "+" : ""}
          {fmt(diff)} ({pct(share)}) — {within ? "в пределах допуска" : `больше допуска ${pct(data.tolerance_pct)}`}
        </p>
      )}
    </div>
  );
}

function PositionView({
  position: p,
  period,
  canEdit,
  onEdit,
  onRemap,
  onEditModification,
}: {
  position: MarketExplainPosition;
  period: string | null;
  canEdit: boolean;
  onEdit: (field: EditField) => void;
  onRemap: () => void;
  onEditModification: () => void;
}) {
  const [samples, setSamples] = useState<MarketSample[] | null>(null);
  const [loading, setLoading] = useState(false);
  const canSample = p.variant_id !== null || p.modification_id !== null;
  const hasVariant = p.variant_id !== null;
  const lastKey = useRef(p.key);
  if (lastKey.current !== p.key) {
    lastKey.current = p.key;
    setSamples(null);
  }
  const loadSamples = async () => {
    setLoading(true);
    try {
      const path = p.variant_id !== null ? `/meter-market/variants/${p.variant_id}/samples` : `/meter-market/modifications/${p.modification_id}/samples`;
      setSamples(await api.get<MarketSample[]>(`${path}?${query({ period })}`));
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Не удалось загрузить записи поверок", "error");
    } finally {
      setLoading(false);
    }
  };
  const editButton = (field: EditField, label: string) =>
    hasVariant && (
      <Button size="sm" variant="ghost" icon={Pencil} disabled={!canEdit} title={canEdit ? undefined : NO_RIGHT} aria-label={label} onClick={() => onEdit(field)}>
        Изменить
      </Button>
    );
  const rpp =
    p.rpp.in_rpp === null
      ? "нет данных"
      : p.rpp.in_rpp
        ? `${p.rpp.score ?? "?"} баллов${p.rpp.requirement_year ? ` · требования ${p.rpp.requirement_year} г.` : ""}`
        : "не внесено";

  return (
    <DrawerBody>
      <div className="mb-6 flex flex-wrap gap-1.5">
        <Chip>учтено {fmt(p.counted)}</Chip>
        {p.excluded > 0 && <Chip color="amber">исключено {fmt(p.excluded)}</Chip>}
        <SmartBadge smart={p.smart} />
      </div>
      {p.variant_interface?.review && (
        <div className="mb-6">
          <Banner tone="warn" title="Интерфейс на согласовании">
            {p.variant_interface.review}. До решения — интерфейс модификации.
          </Banner>
        </div>
      )}

      <DrawerSection title="Значения">
        <dl className="divide-y divide-white/[0.05] rounded-xl border border-white/[0.08]">
          <FactRow
            label="Модификация"
            value={p.modification ?? <span className="text-amber-300">не размечено</span>}
            note={p.mapped_by ? MAPPED_BY[p.mapped_by] ?? p.mapped_by : undefined}
            action={
              hasVariant && (
                <Button size="sm" variant="ghost" icon={Shuffle} disabled={!canEdit} title={canEdit ? undefined : NO_RIGHT} onClick={onRemap}>
                  Переразметить
                </Button>
              )
            }
          />
          <FactRow
            label="Тип ПУ · исп."
            value={`${p.phase} · ${p.design}`}
            note={p.modification_id !== null ? "у модификации — для всех её написаний" : undefined}
            action={
              p.modification_id !== null && (
                <Button size="sm" variant="ghost" icon={Pencil} disabled={!canEdit} title={canEdit ? undefined : NO_RIGHT} aria-label="Изменить модификацию" onClick={onEditModification}>
                  Изменить
                </Button>
              )
            }
          />
          <FactRow
            label="Интерфейс"
            value={p.interface}
            note={p.variant_interface?.source === "manual" ? "решение аналитика по обозначению" : p.variant_interface?.note ?? undefined}
            action={editButton("interface", "Изменить интерфейс")}
          />
          <FactRow label="ПП 890" value={p.smart.status} note={p.smart.reason} action={editButton("smart_890", "Изменить ПП 890")} />
          <FactRow label="РПП" value={rpp} />
          {p.exclusions.length > 0 && <FactRow label="Исключено" value={p.exclusions.map((e) => `${fmt(e.count)} — ${e.reason}`).join("; ")} />}
        </dl>
        {!hasVariant && <p className="mt-2 text-xs text-zinc-500">Позиция — исполнение целиком, без написания: правьте его в «Приборах».</p>}
      </DrawerSection>

      {p.decoding && (
        <DrawerSection title="Расшифровка обозначения">
          <ul className="space-y-0.5 text-[13px] text-zinc-400">
            {p.decoding.split("\n").map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </DrawerSection>
      )}

      <DrawerSection title="Применённые правила">
        <ul className="list-disc space-y-0.5 pl-4 text-[13px] text-zinc-400">
          {p.rules.map((rule) => (
            <li key={rule}>{rule}</li>
          ))}
        </ul>
      </DrawerSection>

      <DrawerSection title="Документ-основание">
        <ul className="list-disc space-y-0.5 pl-4 text-[13px] text-zinc-400">
          {p.documents.map((d) => (
            <li key={d.label}>
              {d.url ? (
                <a href={d.url} target="_blank" rel="noreferrer" className="text-indigo-300 hover:text-indigo-200">
                  {d.label}
                </a>
              ) : (
                d.label
              )}
            </li>
          ))}
        </ul>
      </DrawerSection>

      {canSample && (
        <DrawerSection
          title="Записи поверок ФГИС «Аршин»"
          action={
            !samples && (
              <Button size="sm" variant="ghost" busy={loading} onClick={() => void loadSamples()}>
                Показать
              </Button>
            )
          }
        >
          {samples &&
            (samples.length === 0 ? (
              <p className="text-[13px] text-zinc-500">Записей за период нет</p>
            ) : (
              <TableFrame className="max-h-80">
                <THead>
                  <tr>
                    <Th>Дата</Th>
                    <Th>Поверитель</Th>
                    <Th>Номер СИ</Th>
                    <Th align="right">Запись</Th>
                  </tr>
                </THead>
                <tbody>
                  {samples.map((s) => (
                    <Tr key={s.global_id} className={s.annulled || !s.applicable ? "text-zinc-500 line-through" : "text-zinc-300"}>
                      <Td className="whitespace-nowrap">{s.verification_date.split("-").reverse().join(".")}</Td>
                      <Td>{s.org}</Td>
                      <Td className="font-mono">{s.mi_number}</Td>
                      <Td align="right">
                        {s.url && (
                          <a href={s.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-indigo-300 hover:text-indigo-200">
                            {s.global_id} <ExternalLink size={11} />
                          </a>
                        )}
                      </Td>
                    </Tr>
                  ))}
                </tbody>
              </TableFrame>
            ))}
        </DrawerSection>
      )}
    </DrawerBody>
  );
}

function FactRow({ label, value, note, action }: { label: string; value: ReactNode; note?: string; action?: ReactNode }) {
  return (
    <div className="flex min-h-[2.75rem] items-center gap-3 px-3 py-2">
      <dt className="w-28 shrink-0 text-[13px] text-zinc-500">{label}</dt>
      <dd className="min-w-0 flex-1 text-[13px] text-zinc-100">
        {value}
        {note && <span className="block text-xs text-zinc-500">{note}</span>}
      </dd>
      {action}
    </div>
  );
}

/**
 * Правка модификации из детализации — та же форма, что в «Приборах» (тип ПУ, исполнение, МПИ, РПП, комментарий,
 * ПП 890 модификации). Модификацию берём из списка типа: в позиции детализации только её имя.
 */
function ModificationEditor({
  typeId,
  modificationId,
  onCancel,
  onSaved,
  fail,
}: {
  typeId: number;
  modificationId: number;
  onCancel: () => void;
  onSaved: (message: string) => void;
  fail: (err: unknown, fallback: string) => void;
}) {
  const [mod, setMod] = useState<MarketModification | null>(null);
  const failRef = useRef(fail);
  failRef.current = fail;
  useEffect(() => {
    let alive = true;
    api
      .get<MarketModification[]>(`/meter-market/types/${typeId}/modifications`)
      .then((list) => {
        if (!alive) return;
        const found = list.find((m) => m.id === modificationId);
        if (found) setMod(found);
        else failRef.current(null, "Модификация не найдена — возможно, её уже удалили");
      })
      .catch((err) => failRef.current(err, "Не удалось загрузить модификацию"));
    return () => {
      alive = false;
    };
  }, [typeId, modificationId]);
  if (!mod) return <DrawerBody><p className="py-10 text-center text-sm text-zinc-500">Загружаю модификацию…</p></DrawerBody>;
  return (
    <ModificationForm
      layout="drawer"
      initial={mod}
      submitLabel="Сохранить"
      note={`«${mod.name}» — для всех её написаний, кроме значений по коду`}
      onCancel={onCancel}
      onSubmit={async (values) => {
        try {
          const done = await withReason(`Почему меняете модификацию «${values.name ?? mod.name}»?`, (reason) =>
            api.patch(`/meter-market/modifications/${mod.id}`, { ...values, ...reason }),
          );
          if (done !== null) onSaved(`«${values.name ?? mod.name}» сохранена`);
        } catch (err) {
          fail(err, "Не удалось сохранить модификацию");
        }
      }}
    />
  );
}

/** Несколько позиций рядом: исходные данные, результат сопоставления, правила, документ. */
function ComparePositions({ positions }: { positions: MarketExplainPosition[] }) {
  return (
    <div className="grid gap-4 overflow-x-auto pb-2" style={{ gridTemplateColumns: `repeat(${positions.length}, minmax(240px, 1fr))` }}>
      {positions.map((p) => (
        <div key={p.key} className="space-y-3 rounded-xl border border-white/[0.08] bg-white/[0.02] p-3 text-xs">
          <div>
            <p className="text-sm font-medium text-zinc-100">{p.modification ?? "не размечено"}</p>
            <p className="text-zinc-500">
              {p.mit_number} · {p.manufacturer}
            </p>
          </div>
          <section>
            <p className="mb-1 font-medium text-zinc-400">Исходные данные</p>
            <p className="font-mono text-zinc-300">{p.raw ? `«${p.raw}»` : "—"}</p>
            <p className="text-zinc-500">{p.type_title ?? p.notation ?? ""}</p>
          </section>
          {p.decoding && (
            <section>
              <p className="mb-1 font-medium text-zinc-400">Расшифровка обозначения</p>
              {p.decoding.split("\n").map((line) => (
                <p key={line} className="text-zinc-400">
                  · {line}
                </p>
              ))}
            </section>
          )}
          <section>
            <p className="mb-1 font-medium text-zinc-400">Результат сопоставления</p>
            <p className="text-zinc-300">
              {p.phase} · {p.design} · {p.interface}
            </p>
            <div className="mt-1">
              <SmartBadge smart={p.smart} />
            </div>
            <p className="mt-1 text-zinc-500">{p.smart.reason}</p>
            <p className="mt-1 text-zinc-300">
              учтено {fmt(p.counted)}
              {p.excluded ? ` · исключено ${fmt(p.excluded)}` : ""}
            </p>
            {p.exclusions.map((e) => (
              <p key={e.reason} className="text-zinc-500">
                {fmt(e.count)} — {e.reason}
              </p>
            ))}
          </section>
          <section>
            <p className="mb-1 font-medium text-zinc-400">Применённые правила</p>
            {p.rules.map((rule) => (
              <p key={rule} className="text-zinc-400">
                · {rule}
              </p>
            ))}
          </section>
          <section>
            <p className="mb-1 font-medium text-zinc-400">Документ-основание</p>
            {p.documents.map((d) => (
              <p key={d.label} className="text-zinc-400">
                · {d.label}
              </p>
            ))}
          </section>
        </div>
      ))}
    </div>
  );
}
