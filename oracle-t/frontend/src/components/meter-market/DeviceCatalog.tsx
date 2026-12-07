import { ChevronLeft, ChevronRight, MoreHorizontal, Pencil, RefreshCw, Search, Sparkles, Wand2 } from "lucide-react";
import { Fragment, memo, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api } from "../../api/client";
import type { MarketDeviceRow, MarketManufacturer, MarketType } from "../../api/types";
import { DropdownMenu } from "../DropdownMenu";
import { AttributeCell } from "./AttributeCell";
import { CatalogJobs } from "./CatalogJobs";
import { BUTTON, DESIGNS, INPUT, ModificationForm, NO_RIGHT } from "./ModificationForm";
import { Panel } from "./common";
import { fmt } from "./format";
import { useCatalogJobs } from "./useCatalogJobs";

const DESIGN_LABEL = Object.fromEntries(DESIGNS.map((d) => [d.value, d.label]));
const REVIEW_LABEL: Record<MarketType["review_status"], string> = { new: "на решении", included: "в отчёте", excluded: "не в отчёте" };
const PAGE_SIZES = [50, 100, 200] as const;
// Колонку «РПП» убрали 04.12.2026 по просьбе аналитика: вкладка — справочник приборов (фазность, исполнение,
// интерфейс, ПП 890), а «в РПП» без даты поверки путало — баллы зависят от того, была ли поверка после записи в
// реестре. РПП по-прежнему правится в карточке модификации и считается в «Локализации».
const COLUMNS = 10;

interface DevicePage {
  items: MarketDeviceRow[];
  total: number;
}

interface Props {
  canEdit: boolean;
  report: (message: string) => void;
  fail: (err: unknown, fallback: string) => void;
}

/**
 * «Производители и приборы».
 *
 * 30.11.2026: таблица грузится страницами с сервера — во «Всех производителях» ~8 тыс.
 * модификаций, и выдача целиком вешала вкладку. Строка вынесена в `memo`-компонент, чтобы
 * отметка галочки или открытие формы не перерисовывали всю страницу. Поиск — в шапке
 * таблицы и ищет внутри выбранного производителя; редкие массовые действия (синхронизация,
 * опросы ИИ) убраны в меню «⋯».
 */
export function DeviceCatalog({ canEdit, report, fail }: Props) {
  const [manufacturers, setManufacturers] = useState<MarketManufacturer[]>([]);
  const [manufacturerId, setManufacturerId] = useState<number | null>(null);
  const [manufacturerSearch, setManufacturerSearch] = useState("");
  const [draftSearch, setDraftSearch] = useState("");
  const [search, setSearch] = useState("");
  const [review, setReview] = useState("");
  // Записи справочника без единой поверки (04.12.2026, «что обозначает „В Аршине нет“?») — на отчёт не влияют,
  // по умолчанию скрыты.
  const [showEmpty, setShowEmpty] = useState(false);
  const [pageSize, setPageSize] = useState<number>(100);
  const [page, setPage] = useState(0);
  const [data, setData] = useState<DevicePage | null>(null);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [editing, setEditing] = useState<string | null>(null);
  const requestRef = useRef(0);
  const tableRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  // Поиск — по мере ввода, с паузой: запрос на каждую букву по 8 тыс. строк не нужен.
  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(draftSearch.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [draftSearch]);
  // Любая смена фильтра возвращает на первую страницу.
  useEffect(() => {
    setPage(0);
  }, [manufacturerId, search, review, pageSize, showEmpty]);

  const load = useCallback(() => {
    const params = new URLSearchParams({ limit: String(pageSize), offset: String(page * pageSize) });
    if (manufacturerId !== null) params.set("manufacturer_id", String(manufacturerId));
    if (search) params.set("search", search);
    if (review) params.set("review", review);
    if (!showEmpty) params.set("hide_empty", "true");
    const request = ++requestRef.current;
    setLoading(true);
    api
      .get<DevicePage>(`/meter-market/devices?${params}`)
      .then((result) => {
        if (request === requestRef.current) setData(result);
      })
      .catch((err) => fail(err, "Не удалось загрузить таблицу приборов"))
      .finally(() => {
        if (request === requestRef.current) setLoading(false);
      });
  }, [manufacturerId, search, review, page, pageSize, showEmpty, fail]);
  const loadManufacturers = useCallback(() => {
    api.get<MarketManufacturer[]>("/meter-market/manufacturers").then(setManufacturers).catch(() => undefined);
  }, []);
  useEffect(load, [load]);
  useEffect(loadManufacturers, [loadManufacturers]);
  const refresh = useCallback(() => {
    load();
    loadManufacturers();
  }, [load, loadManufacturers]);
  const { jobs, startJob, cancelJob, hasRunning } = useCatalogJobs(refresh, fail);

  const rows = data?.items ?? null;
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const selectedManufacturer = manufacturers.find((item) => item.id === manufacturerId) ?? null;
  const visibleManufacturers = useMemo(() => {
    const query = manufacturerSearch.trim().toLowerCase();
    return query ? manufacturers.filter((item) => item.name.toLowerCase().includes(query)) : manufacturers;
  }, [manufacturers, manufacturerSearch]);
  const typeIds = useMemo(() => [...new Set((rows ?? []).map((row) => row.type_id))], [rows]);
  const allVisibleSelected = typeIds.length > 0 && typeIds.every((id) => selected.has(id));
  const toggleAll = () => {
    setSelected((current) => {
      const next = new Set(current);
      if (allVisibleSelected) typeIds.forEach((id) => next.delete(id));
      else typeIds.forEach((id) => next.add(id));
      return next;
    });
  };
  const toggleType = useCallback((typeId: number) => {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(typeId)) next.delete(typeId);
      else next.add(typeId);
      return next;
    });
  }, []);
  const toggleEditing = useCallback((key: string) => setEditing((current) => (current === key ? null : key)), []);
  const openEditing = useCallback((key: string) => setEditing(key), []);
  const cellDone = useCallback(
    (message: string) => {
      report(message);
      load();
    },
    [report, load],
  );
  const goTo = (next: number) => {
    setPage(Math.min(Math.max(next, 0), pages - 1));
    tableRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    scrollRef.current?.scrollTo({ top: 0 });
  };

  const markupAll = () => {
    const scope = selectedManufacturer ? `у производителя «${selectedManufacturer.name}»` : "по всему справочнику";
    if (window.confirm(`Запустить полный опрос ${scope}? Ручные значения сохранятся, но расход токенов будет выше.`)) {
      void startJob("/meter-market/types/markup", { type_ids: null, manufacturer_id: manufacturerId, only_missing: false, cell_mode: false });
    }
  };
  const markupMissing = () => {
    const scope = selectedManufacturer ? `только у производителя «${selectedManufacturer.name}»` : "по всему справочнику";
    if (window.confirm(`Опросить недостающие ячейки ${scope}? Сначала сработает скрипт, затем ИИ. Ручные значения сохранятся.`)) {
      void startJob("/meter-market/types/markup", { type_ids: null, manufacturer_id: manufacturerId, only_missing: true, cell_mode: true });
    }
  };
  const markupSelected = () => {
    void startJob("/meter-market/types/markup", { type_ids: [...selected] });
  };
  const busy = !canEdit || hasRunning;
  const scopeLabel = selectedManufacturer ? selectedManufacturer.name : "Все производители";
  const from = total === 0 ? 0 : page * pageSize + 1;
  const to = Math.min(total, (page + 1) * pageSize);

  return (
    <Panel
      title="Производители и приборы"
      subtitle="Каждая строка — обозначение прибора, как в Аршине; характеристики — по коду в обозначении, иначе по модификации. «Опрос недостающих данных» вызывает ИИ только по пустым ячейкам; «Полный опрос» использует полную схему строки. Ручные значения сохраняются."
    >
      <div className="grid items-start gap-4 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <aside className="flex flex-col rounded-xl border border-white/[0.06] p-2 lg:sticky lg:top-4 lg:max-h-[calc(100vh-2rem)]">
          <label className="relative mb-2 block">
            <Search size={13} className="absolute left-2.5 top-2.5 text-zinc-500" />
            <input className={`${INPUT} w-full pl-7`} placeholder="Производитель" value={manufacturerSearch} onChange={(e) => setManufacturerSearch(e.target.value)} />
          </label>
          <button type="button" className={`mb-1 w-full rounded-lg px-2 py-1.5 text-left text-sm ${manufacturerId === null ? "bg-indigo-500/15 text-indigo-200" : "text-zinc-400 hover:bg-white/5"}`} onClick={() => setManufacturerId(null)}>
            Все производители
          </button>
          <div className="max-h-[32rem] min-h-0 flex-1 space-y-0.5 overflow-y-auto lg:max-h-none">
            {visibleManufacturers.map((item) => (
              <button key={item.id} type="button" className={`w-full rounded-lg px-2 py-1.5 text-left text-sm ${manufacturerId === item.id ? "bg-indigo-500/15 text-indigo-200" : "text-zinc-400 hover:bg-white/5"}`} onClick={() => setManufacturerId(item.id)}>
                <span className="block truncate">{item.name}</span>
                <span className="block text-xs text-zinc-600">
                  типов {item.types} · модификаций {item.modifications}
                  {item.attribute_review > 0 && <span className="text-amber-400"> · проверить {item.attribute_review}</span>}
                </span>
              </button>
            ))}
            {visibleManufacturers.length === 0 && <p className="px-2 py-3 text-xs text-zinc-600">Не найдено</p>}
          </div>
        </aside>

        <div ref={tableRef} className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-white/[0.06] p-2.5">
            <label className="relative min-w-[14rem] flex-1">
              <Search size={13} className="absolute left-2.5 top-2.5 text-zinc-500" />
              <input
                className={`${INPUT} w-full pl-7`}
                placeholder={selectedManufacturer ? `Поиск: ${selectedManufacturer.name} — ГРСИ, тип, модификация, обозначение` : "ГРСИ, тип, модификация, обозначение, производитель"}
                value={draftSearch}
                onChange={(e) => setDraftSearch(e.target.value)}
                aria-label="Поиск по таблице приборов"
              />
            </label>
            <select className={INPUT} value={review} onChange={(e) => setReview(e.target.value)} aria-label="Статус характеристик">
              <option value="" className="bg-zinc-900">Все статусы</option>
              <option value="pending" className="bg-zinc-900">Требует проверки</option>
              <option value="unresolved" className="bg-zinc-900">Не определено</option>
            </select>
            <label
              className="flex items-center gap-1.5 text-xs text-zinc-400"
              title="Модификации справочника, к которым не привязано ни одно обозначение из поверок Аршина. В отчёт не входят: отчёт считает только поверки."
            >
              <input type="checkbox" className="accent-indigo-500" checked={showEmpty} onChange={(e) => setShowEmpty(e.target.checked)} />
              модификации без поверок
            </label>
            {selected.size > 0 && (
              <button type="button" className={BUTTON} disabled={busy} title="Разметить только типы, отмеченные в таблице" onClick={markupSelected}>
                <Sparkles size={12} /> Разметить выбранные ({selected.size})
              </button>
            )}
            <DropdownMenu
              title="Действия со справочником"
              trigger={<MoreHorizontal size={15} />}
              buttonClassName="flex h-[34px] w-[34px] items-center justify-center rounded-lg border border-white/10 text-zinc-400 hover:bg-white/5 hover:text-zinc-200"
              items={[
                ...(selectedManufacturer
                  ? [{ key: "sync", label: "Синхронизировать с ФГИС", icon: <RefreshCw size={13} />, disabled: busy, onSelect: () => void startJob(`/meter-market/manufacturers/${selectedManufacturer.id}/sync`) }]
                  : []),
                { key: "missing", label: "Опрос недостающих данных", icon: <Wand2 size={13} />, hint: "ИИ опрашивается только по пустым ячейкам", disabled: busy, onSelect: markupMissing },
                { key: "full", label: "Полный опрос", icon: <Sparkles size={13} />, hint: "Полная схема строки; расход токенов выше", disabled: busy, onSelect: markupAll },
              ]}
            />
          </div>

          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-xs text-zinc-500">
            <span className="text-zinc-300">{scopeLabel}</span>
            <span>{data ? `найдено ${fmt(total)}` : "…"}</span>
            {selected.size > 0 && (
              <span>
                выбрано типов {selected.size} ·{" "}
                <button type="button" className="text-zinc-400 underline-offset-2 hover:text-zinc-200 hover:underline" onClick={() => setSelected(new Set())}>
                  снять выбор
                </button>
              </span>
            )}
            {loading && data && <span className="text-zinc-600">обновляю…</span>}
          </div>

          <CatalogJobs jobs={jobs} onCancel={cancelJob} />
          {!canEdit && <p className="text-xs text-zinc-500">{NO_RIGHT} — у вас просмотр.</p>}

          {!rows ? (
            <div className="py-12 text-center text-sm text-zinc-600">Загружаю таблицу…</div>
          ) : rows.length === 0 ? (
            <p className="py-8 text-center text-sm text-zinc-500">По текущим фильтрам приборов нет</p>
          ) : (
            // 03.12.2026: таблица — своя область прокрутки высотой с экран. Раньше горизонтальная
            // полоса была под последней из 100–200 строк, и правые колонки («Статус») выглядели
            // обрезанными; теперь обе полосы под рукой, а шапка закреплена при прокрутке вниз.
            <div
              ref={scrollRef}
              className={`max-h-[calc(100vh-6rem)] overflow-auto rounded-xl border border-white/[0.06] transition-opacity ${loading ? "opacity-60" : ""}`}
            >
              <table className="w-full min-w-[1500px] text-sm">
                <thead className="sticky top-0 z-10 whitespace-nowrap bg-zinc-950 text-zinc-500 shadow-[0_1px_0_rgba(255,255,255,0.06)]">
                  <tr>
                    <th className="w-8 px-2 py-2"><input type="checkbox" className="accent-indigo-500" checked={allVisibleSelected} onChange={toggleAll} aria-label="Выбрать все типы на странице" /></th>
                    <th className="px-4 py-3 text-left font-medium">ГРСИ / тип</th>
                    <th className="min-w-[320px] px-4 py-3 text-left font-medium">Обозначение в Аршине</th>
                    <th className="px-4 py-3 text-left font-medium">Тип ПУ</th>
                    <th className="px-4 py-3 text-left font-medium">Исполнение</th>
                    <th className="px-4 py-3 text-left font-medium">Интерфейс</th>
                    <th className="px-4 py-3 text-left font-medium">МПИ</th>
                    <th className="px-4 py-3 text-left font-medium">ПП 890</th>
                    <th className="px-4 py-3 text-right font-medium">Поверок</th>
                    <th className="px-4 py-3 text-left font-medium">Статус</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <Fragment key={row.key}>
                      <DeviceRow
                        row={row}
                        checked={selected.has(row.type_id)}
                        showManufacturer={manufacturerId === null}
                        canEdit={canEdit}
                        onToggle={toggleType}
                        onEdit={openEditing}
                        onToggleEdit={toggleEditing}
                        onDone={cellDone}
                        onError={fail}
                      />
                      {editing === row.key && row.modification && (
                        <tr>
                          <td colSpan={COLUMNS} className="px-3 pb-3">
                            <p className="mt-2 text-xs text-zinc-500">
                              Правка модификации «{row.modification.name}» — изменится у всех её обозначений, кроме значений, заданных по коду в самом обозначении.
                            </p>
                            <ModificationForm initial={row.modification} submitLabel="Сохранить" onCancel={() => setEditing(null)} onSubmit={async (values) => {
                              const modificationId = row.modification!.id;
                              try {
                                await api.patch(`/meter-market/modifications/${modificationId}`, values);
                                setEditing(null);
                                report(`«${values.name}» сохранена`);
                                load();
                              } catch (err) {
                                fail(err, "Не удалось сохранить модификацию");
                              }
                            }} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {data && total > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-zinc-500">
              <span className="tabular-nums">
                {fmt(from)}–{fmt(to)} из {fmt(total)}
              </span>
              <div className="flex items-center gap-2">
                <label className="flex items-center gap-1.5">
                  по
                  <select className={`${INPUT} py-1 text-xs`} value={pageSize} onChange={(e) => setPageSize(Number(e.target.value))} aria-label="Строк на странице">
                    {PAGE_SIZES.map((size) => (
                      <option key={size} value={size} className="bg-zinc-900">{size}</option>
                    ))}
                  </select>
                </label>
                <button type="button" className={BUTTON} disabled={page === 0} onClick={() => goTo(page - 1)} aria-label="Предыдущая страница">
                  <ChevronLeft size={13} />
                </button>
                <span className="tabular-nums text-zinc-400">
                  {page + 1} / {pages}
                </span>
                <button type="button" className={BUTTON} disabled={page >= pages - 1} onClick={() => goTo(page + 1)} aria-label="Следующая страница">
                  <ChevronRight size={13} />
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </Panel>
  );
}

/** Значение, заданное у самого обозначения (по коду в нём или решением аналитика), — не правится из строки модификации. */
function VariantValue({ value, label, note, edit }: { value: string; label: string; note?: string | null; edit?: () => void }) {
  return (
    <div className="group min-w-[7rem] px-1.5 py-1" title={note ?? undefined}>
      <span>{value}</span> <span className="text-[10px] text-zinc-600">{label}</span>
      {edit && (
        <button type="button" className="ml-1 text-zinc-600 opacity-60 hover:text-zinc-300 group-hover:opacity-100" onClick={edit} aria-label="Исправить у этого обозначения" title="Исправить у этого обозначения">
          <Pencil size={11} />
        </button>
      )}
    </div>
  );
}

/**
 * Правка ПП 890 или интерфейса у одного обозначения (04.12.2026). Значение «по коду» главнее модификации,
 * поэтому правка в карточке модификации его не меняла — аналитик: «пыталась внести изменения вручную, но они
 * не сохраняются». Решение аналитика у обозначения главнее и кода, и модификации; «по коду» — снять его.
 */
function VariantEditor({
  field,
  row,
  onClose,
  onDone,
  onError,
}: {
  field: "smart_890" | "interface";
  row: MarketDeviceRow;
  onClose: () => void;
  onDone: (message: string) => void;
  onError: (err: unknown, fallback: string) => void;
}) {
  const [value, setValue] = useState(
    field === "smart_890" ? (row.smart_890 ? "yes" : "no") : row.interface ?? "",
  );
  const [busy, setBusy] = useState(false);
  const save = async (reset: boolean) => {
    setBusy(true);
    try {
      if (field === "smart_890") {
        const next = reset ? null : value === "yes";
        await api.put(`/meter-market/variants/${row.variant_id}/smart`, { smart_890: next });
        onDone(next === null ? `ПП 890 «${row.raw}» — снова по коду` : `ПП 890 «${row.raw}» — ${next ? "да" : "нет"} (вручную)`);
      } else {
        const next = reset ? null : value.trim() || null;
        await api.put(`/meter-market/variants/${row.variant_id}/interface`, { interface: next });
        onDone(next === null ? `Интерфейс «${row.raw}» — снова по коду` : `Интерфейс «${row.raw}» — ${next} (вручную)`);
      }
      onClose();
    } catch (err) {
      onError(err, "Не удалось сохранить значение обозначения");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="flex min-w-[9rem] flex-col gap-1 px-1.5 py-1">
      {field === "smart_890" ? (
        <select className={`${INPUT} py-1 text-xs`} value={value} onChange={(e) => setValue(e.target.value)} aria-label="ПП 890 обозначения">
          <option value="yes" className="bg-zinc-900">да</option>
          <option value="no" className="bg-zinc-900">нет</option>
        </select>
      ) : (
        <input className={`${INPUT} py-1 text-xs`} value={value} placeholder="RS, ZigBee или н/д" onChange={(e) => setValue(e.target.value)} aria-label="Интерфейс обозначения" />
      )}
      <div className="flex gap-1">
        <button type="button" className={`${BUTTON} py-0.5`} disabled={busy} onClick={() => void save(false)}>Сохранить</button>
        <button type="button" className={`${BUTTON} py-0.5`} disabled={busy} onClick={() => void save(true)} title="Снять ручное решение — значение снова по коду в обозначении">по коду</button>
        <button type="button" className={`${BUTTON} py-0.5`} onClick={onClose}>✕</button>
      </div>
    </div>
  );
}

const DeviceRow = memo(function DeviceRow({
  row,
  checked,
  showManufacturer,
  canEdit,
  onToggle,
  onEdit,
  onToggleEdit,
  onDone,
  onError,
}: {
  row: MarketDeviceRow;
  checked: boolean;
  showManufacturer: boolean;
  canEdit: boolean;
  onToggle: (typeId: number) => void;
  onEdit: (key: string) => void;
  onToggleEdit: (key: string) => void;
  onDone: (message: string) => void;
  onError: (err: unknown, fallback: string) => void;
}) {
  const mod = row.modification;
  const [variantEdit, setVariantEdit] = useState<"smart_890" | "interface" | null>(null);
  const editVariant = (field: "smart_890" | "interface") => (canEdit && row.variant_id !== null ? () => setVariantEdit(field) : undefined);
  // Без своего значения у обозначения — значение модификации с её проверкой (ИИ/скрипт/вручную).
  const cell = (field: string, value: string) =>
    mod ? (
      <AttributeCell modificationId={mod.id} field={field} value={value} metadata={mod.attributes[field]} canEdit={canEdit} onEdit={() => onEdit(row.key)} onDone={onDone} onError={onError} />
    ) : (
      <div className="min-w-[7rem] px-1.5 py-1 text-zinc-500">{value}</div>
    );
  // Значение пришло от модификации: карандаш ячейки правит модификацию (все её обозначения), поэтому рядом —
  // правка только этого обозначения (аналитик 07.12.2026: «пытаюсь исправить вручную — тянет „нет“ для всех W9»).
  const inherited = (field: "smart_890" | "interface", value: string) => {
    const onlyThis = editVariant(field);
    return (
      <div>
        {cell(field, value)}
        {onlyThis && (
          <button type="button" className="px-1.5 text-[10px] text-zinc-600 hover:text-zinc-300" onClick={onlyThis} title={`Решение только для «${row.raw}»; карандаш выше меняет модификацию «${mod?.name ?? ""}» — все её обозначения`}>
            только это обозначение
          </button>
        )}
      </div>
    );
  };
  const yesNo = (value: boolean | null) => (value === null ? "нет данных" : value ? "да" : "нет");
  const design = row.design === null ? "нет данных" : DESIGN_LABEL[row.design] ?? row.design;
  return (
    <tr className={`border-t border-white/[0.05] ${row.excluded_reason ? "text-zinc-500" : "text-zinc-300"}`}>
      <td className="px-2 py-3">
        <input type="checkbox" className="accent-indigo-500" checked={checked} onChange={() => onToggle(row.type_id)} aria-label={`Выбрать ${row.mit_number}`} />
      </td>
      <td className="px-4 py-3">
        <div className="whitespace-nowrap font-mono text-zinc-200">{row.mit_number}</div>
        <div className="text-zinc-500">{row.notation}</div>
        {showManufacturer && <div className="text-xs text-zinc-600">{row.manufacturer ?? "производитель не указан"}</div>}
        <div className="text-xs text-zinc-600">{REVIEW_LABEL[row.review_status]}</div>
      </td>
      <td className="min-w-[320px] max-w-[440px] px-4 py-3">
        {row.raw ? (
          <div className="break-all font-mono text-zinc-100">{row.raw}</div>
        ) : (
          <div className="text-zinc-500" title="Модификация заведена в справочнике, но ни одна поверка из Аршина к ней не относится. Отчёт считает только поверки, поэтому эта строка на него не влияет. Если поверки с таким прибором должны быть — привяжите их обозначения к этой модификации во вкладке «Разметить».">
            Поверок этой модификации нет
            <div className="text-xs text-zinc-600">есть только в справочнике, в Аршине не встречается — на отчёт не влияет</div>
          </div>
        )}
        <div className="text-xs text-zinc-500">{mod ? `модификация: ${mod.name}` : "не привязано к модификации"}</div>
        {row.excluded_reason && <div className="text-xs text-amber-300/80">не в отчёте: {row.excluded_reason}</div>}
      </td>
      <td className="px-4 py-3">
        {row.phase_by_variant ? <VariantValue value={row.phase ?? "нет данных"} label="по коду" note={row.phase_note} /> : cell("phase", row.phase ?? "нет данных")}
      </td>
      <td className="px-4 py-3">
        {row.design_by_variant ? <VariantValue value={design} label="по коду" note={row.design_note} /> : cell("design", design)}
      </td>
      <td className="px-4 py-3">
        {variantEdit === "interface" ? (
          <VariantEditor field="interface" row={row} onClose={() => setVariantEdit(null)} onDone={onDone} onError={onError} />
        ) : row.interface_by_variant ? (
          <VariantValue value={row.interface ?? "нет данных"} label={row.interface_source === "manual" ? "вручную" : "по коду"} note={row.interface_note} edit={editVariant("interface")} />
        ) : (
          inherited("interface", row.interface ?? "нет данных")
        )}
        {row.interface_review && (
          <div className="px-1.5 text-[10px] text-amber-300" title={row.interface_review}>
            на согласовании{row.interface_suggested ? `: ${row.interface_suggested}` : ""}
          </div>
        )}
      </td>
      <td className="px-4 py-3">{cell("mpi_years", mod?.mpi_years == null ? "нет данных" : `${mod.mpi_years} лет`)}</td>
      <td className="px-4 py-3">
        {variantEdit === "smart_890" ? (
          <VariantEditor field="smart_890" row={row} onClose={() => setVariantEdit(null)} onDone={onDone} onError={onError} />
        ) : row.smart_by_variant ? (
          <VariantValue value={yesNo(row.smart_890)} label={row.variant_smart_source === "manual" ? "вручную" : "по коду"} note={row.variant_smart_note} edit={editVariant("smart_890")} />
        ) : (
          inherited("smart_890", yesNo(row.smart_890))
        )}
      </td>
      <td className="px-4 py-3 text-right tabular-nums">{fmt(row.count)}</td>
      <td className="px-4 py-3">
        {mod && (
          <button type="button" className={`${BUTTON} whitespace-nowrap`} disabled={!canEdit} title={canEdit ? `Изменить модификацию «${mod.name}»` : NO_RIGHT} onClick={() => onToggleEdit(row.key)}>
            <Pencil size={12} /> Изменить
          </button>
        )}
      </td>
    </tr>
  );
});
