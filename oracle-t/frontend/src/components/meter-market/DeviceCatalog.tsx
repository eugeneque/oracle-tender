import { ChevronLeft, ChevronRight, MoreHorizontal, Pencil, RefreshCw, Search, Sparkles, Wand2 } from "lucide-react";
import { Fragment, memo, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api } from "../../api/client";
import type { MarketDeviceRow, MarketManufacturer, MarketSpelling, MarketType } from "../../api/types";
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
const COLUMNS = 11;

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
  const [pageSize, setPageSize] = useState<number>(100);
  const [page, setPage] = useState(0);
  const [data, setData] = useState<DevicePage | null>(null);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [editing, setEditing] = useState<number | null>(null);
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
  }, [manufacturerId, search, review, pageSize]);

  const load = useCallback(() => {
    const params = new URLSearchParams({ limit: String(pageSize), offset: String(page * pageSize) });
    if (manufacturerId !== null) params.set("manufacturer_id", String(manufacturerId));
    if (search) params.set("search", search);
    if (review) params.set("review", review);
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
  }, [manufacturerId, search, review, page, pageSize, fail]);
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
  const toggleEditing = useCallback((id: number) => setEditing((current) => (current === id ? null : id)), []);
  const openEditing = useCallback((id: number) => setEditing(id), []);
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
      subtitle="Каждая строка — модификация прибора. «Опрос недостающих данных» вызывает ИИ только по пустым ячейкам; «Полный опрос» использует полную схему строки. Ручные значения сохраняются."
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
                  типов {item.types} · приборов {item.modifications}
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
                    <th className="min-w-[320px] px-4 py-3 text-left font-medium">Модификация</th>
                    <th className="px-4 py-3 text-left font-medium">Тип ПУ</th>
                    <th className="px-4 py-3 text-left font-medium">Исполнение</th>
                    <th className="px-4 py-3 text-left font-medium">Интерфейс</th>
                    <th className="px-4 py-3 text-left font-medium">МПИ</th>
                    <th className="px-4 py-3 text-left font-medium">ПП 890</th>
                    <th className="px-4 py-3 text-left font-medium">РПП</th>
                    <th className="px-4 py-3 text-right font-medium">Поверок</th>
                    <th className="px-4 py-3 text-left font-medium">Статус</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <Fragment key={row.id}>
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
                      {editing === row.id && (
                        <tr>
                          <td colSpan={COLUMNS} className="px-3 pb-3">
                            <ModificationForm initial={row} submitLabel="Сохранить" onCancel={() => setEditing(null)} onSubmit={async (values) => {
                              try {
                                await api.patch(`/meter-market/modifications/${row.id}`, values);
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

/**
 * Полное обозначение модификации, как в Аршине, и её имя в справочнике (03.12.2026).
 *
 * Главное — самое частое написание из поверок («МИРТЕК-12-РУ-SP1-A1R1-230-5-60A-S-RF433/1-P1-…»):
 * так прибор записан в Аршине, аналитик сверяет по нему. Имя записи справочника («МИРТЕК-12-РУ D1») —
 * наша группировка, под ней собраны все написания; оно ниже, мелко. Отображение только: имя
 * по-прежнему ключ модификации (форма «Изменить», привязка написаний, РПП), а расшифровки кодов
 * разбирают сами написания (`variants.raw`), не эту ячейку.
 */
function ModificationName({ row, onError }: { row: MarketDeviceRow; onError: (err: unknown, fallback: string) => void }) {
  const [all, setAll] = useState<MarketSpelling[] | null>(null);
  const [open, setOpen] = useState(false);
  const spellings = open && all ? all : row.spellings;
  const [main, ...others] = spellings;
  const rest = row.variants - row.spellings.length;
  const toggle = async () => {
    if (open) return setOpen(false);
    if (!all) {
      try {
        setAll(await api.get<MarketSpelling[]>(`/meter-market/modifications/${row.id}/variants`));
      } catch (err) {
        return onError(err, "Не удалось загрузить написания модификации");
      }
    }
    setOpen(true);
  };
  if (!main) {
    return (
      <div>
        <div className="text-zinc-100">{row.name}</div>
        <div className="text-xs text-zinc-600">в Аршине написаний нет</div>
      </div>
    );
  }
  return (
    <div>
      <div className="flex items-baseline gap-2">
        <span className="break-all font-mono text-zinc-100" title="Обозначение, как в Аршине (самое частое)">{main.raw}</span>
        <span className="shrink-0 text-xs tabular-nums text-zinc-500">{fmt(main.count)}</span>
      </div>
      <div className="text-xs text-zinc-500" title="Имя модификации в справочнике — под ним собраны все написания">
        в справочнике: {row.name}
      </div>
      {others.length > 0 && (
        <ul className="mt-1 space-y-0.5">
          {others.map((s) => (
            <li key={s.id} className="flex items-baseline gap-2 text-xs">
              <span className="break-all font-mono text-zinc-400" title="Обозначение, как в Аршине">{s.raw}</span>
              <span className="shrink-0 tabular-nums text-zinc-600">{fmt(s.count)}</span>
            </li>
          ))}
        </ul>
      )}
      {rest > 0 && (
        <button type="button" className="mt-1 text-xs text-indigo-400 hover:text-indigo-300" onClick={toggle}>
          {open ? "свернуть" : `ещё ${fmt(rest)} ${plural(rest)}`}
        </button>
      )}
    </div>
  );
}

function plural(n: number): string {
  const d = n % 10;
  const h = n % 100;
  if (d === 1 && h !== 11) return "написание";
  if (d >= 2 && d <= 4 && (h < 12 || h > 14)) return "написания";
  return "написаний";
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
  onEdit: (id: number) => void;
  onToggleEdit: (id: number) => void;
  onDone: (message: string) => void;
  onError: (err: unknown, fallback: string) => void;
}) {
  const cell = (field: string, value: string) => (
    <AttributeCell modificationId={row.id} field={field} value={value} metadata={row.attributes[field]} canEdit={canEdit} onEdit={() => onEdit(row.id)} onDone={onDone} onError={onError} />
  );
  return (
    <tr className="border-t border-white/[0.05] text-zinc-300">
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
        <ModificationName row={row} onError={onError} />
      </td>
      <td className="px-4 py-3">{cell("phase", row.phase ?? "нет данных")}</td>
      <td className="px-4 py-3">{cell("design", DESIGN_LABEL[row.design] ?? row.design)}</td>
      <td className="px-4 py-3">{cell("interface", row.interface ?? "нет данных")}</td>
      <td className="px-4 py-3">{cell("mpi_years", row.mpi_years === null ? "нет данных" : `${row.mpi_years} лет`)}</td>
      <td className="px-4 py-3">{cell("smart_890", row.smart_890 === null ? "нет данных" : row.smart_890 ? "да" : "нет")}</td>
      <td className="whitespace-nowrap px-4 py-3">{row.in_rpp ? `${row.score ?? "?"} б.${row.rpp_included_at ? ` с ${row.rpp_included_at.split("-").reverse().join(".")}` : ""}` : "нет"}</td>
      <td className="px-4 py-3 text-right tabular-nums">{fmt(row.count)}</td>
      <td className="px-4 py-3">
        <button type="button" className={`${BUTTON} whitespace-nowrap`} disabled={!canEdit} title={canEdit ? undefined : NO_RIGHT} onClick={() => onToggleEdit(row.id)}>
          <Pencil size={12} /> Изменить
        </button>
      </td>
    </tr>
  );
});
