import { MoreHorizontal, RefreshCw, Sparkles, Wand2 } from "lucide-react";
import { Fragment, memo, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api } from "../../api/client";
import type { MarketAttributeMetadata, MarketDeviceRow, MarketManufacturer, MarketType } from "../../api/types";
import { DropdownMenu } from "../DropdownMenu";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import type { ChipColor } from "../board/Chip";
import { confirmAction } from "../board/Feedback";
import { Checkbox, InfoTip, Select } from "../board/Field";
import { SearchField } from "../board/SearchField";
import { Segmented } from "../board/Segmented";
import { EmptyState } from "../board/Surface";
import { Pagination, SelectionBar, TableFrame, THead, Td, Th, Tr } from "../board/Table";
import { cx } from "../board/cx";
import { CatalogJobs } from "./CatalogJobs";
import { DeviceDrawer } from "./DeviceDrawer";
import { DESIGNS } from "./ModificationForm";
import { fmt } from "./format";
import { useCatalogJobs } from "./useCatalogJobs";
import { SkeletonTable } from "../board/Skeleton";

const DESIGN_LABEL = Object.fromEntries(DESIGNS.map((d) => [d.value, d.label]));
const REVIEW_LABEL: Record<MarketType["review_status"], string> = { new: "на решении", included: "в отчёте", excluded: "не в отчёте" };
const REVIEW_COLOR: Record<MarketType["review_status"], ChipColor> = { new: "amber", included: "green", excluded: "neutral" };
// 07.12.2026 (раздел 163): одна величина страницы — выбор «50/100/200» никто не трогал, а место занимал.
const PAGE_SIZE = 50;
const COLUMNS = 7;
const ALL = "all";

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
 * «Приборы» — таблица и карточка (раздел 163).
 *
 * 30.11.2026: таблица грузится страницами с сервера — во «Всех производителях» ~8 тыс. модификаций.
 * 07.12.2026: таблица — только чтение и выбор. Производитель — фильтр над таблицей (а не колонка слева, которая
 * отнимала центр экрана); в ячейке только значение, жёлтая точка — «ИИ, ждёт проверки», подробности и правка —
 * в боковой панели по щелчку на строку (`DeviceDrawer`). Выбор типов для ИИ-разметки — полоса действий снизу.
 */
export function DeviceCatalog({ canEdit, report, fail }: Props) {
  const [manufacturers, setManufacturers] = useState<MarketManufacturer[]>([]);
  const [manufacturerId, setManufacturerId] = useState<number | null>(null);
  const [draftSearch, setDraftSearch] = useState("");
  const [search, setSearch] = useState("");
  const [review, setReview] = useState("");
  // Записи справочника без единой поверки (04.12.2026) — на отчёт не влияют, по умолчанию скрыты.
  const [showEmpty, setShowEmpty] = useState(false);
  const [page, setPage] = useState(0);
  const [data, setData] = useState<DevicePage | null>(null);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [openKey, setOpenKey] = useState<string | null>(null);
  const requestRef = useRef(0);
  const scrollRef = useRef<HTMLDivElement>(null);

  // Поиск — по мере ввода, с паузой: запрос на каждую букву по 8 тыс. строк не нужен.
  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(draftSearch.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [draftSearch]);
  // Любая смена фильтра возвращает на первую страницу.
  useEffect(() => {
    setPage(0);
  }, [manufacturerId, search, review, showEmpty]);

  const load = useCallback(() => {
    const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) });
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
  }, [manufacturerId, search, review, page, showEmpty, fail]);
  const loadManufacturers = useCallback(() => {
    api.get<MarketManufacturer[]>("/meter-market/manufacturers").then(setManufacturers).catch(() => undefined);
  }, []);
  useEffect(load, [load]);
  useEffect(loadManufacturers, [loadManufacturers]);
  const refresh = useCallback(() => {
    load();
    loadManufacturers();
  }, [load, loadManufacturers]);
  const { visible: jobs, startJob, cancelJob, dismiss: dismissJob, hasRunning } = useCatalogJobs(refresh, fail);

  const rows = data?.items ?? null;
  const total = data?.total ?? 0;
  const selectedManufacturer = manufacturers.find((item) => item.id === manufacturerId) ?? null;
  // Открытая карточка берёт строку из свежей выдачи — после правки панель показывает новые значения.
  const openRow = useMemo(() => rows?.find((row) => row.key === openKey) ?? null, [rows, openKey]);
  const typeIds = useMemo(() => [...new Set((rows ?? []).map((row) => row.type_id))], [rows]);
  const allVisibleSelected = typeIds.length > 0 && typeIds.every((id) => selected.has(id));
  const someVisibleSelected = typeIds.some((id) => selected.has(id));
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
  const changed = useCallback(
    (message: string) => {
      report(message);
      refresh();
    },
    [report, refresh],
  );
  const goTo = (next: number) => {
    setPage(next);
    scrollRef.current?.scrollIntoView({ block: "start", behavior: "smooth" });
  };

  const scope = selectedManufacturer ? `у «${selectedManufacturer.name}»` : "по всему справочнику";
  const markupAll = async () => {
    const ok = await confirmAction({
      title: `Полная ИИ-разметка ${scope}?`,
      description: "Справочник не изменится сразу: результат придёт в «Предпросмотр исправлений». Расход токенов выше, чем у заполнения пустых.",
      confirmLabel: "Запустить",
    });
    if (ok) void startJob("/meter-market/types/markup", { type_ids: null, manufacturer_id: manufacturerId, only_missing: false, cell_mode: false });
  };
  const markupMissing = async () => {
    const ok = await confirmAction({
      title: `Заполнить пустые ячейки ${scope}?`,
      description: "Сначала скрипт, затем ИИ. Результат придёт в «Предпросмотр исправлений».",
      confirmLabel: "Заполнить",
    });
    if (ok) void startJob("/meter-market/types/markup", { type_ids: null, manufacturer_id: manufacturerId, only_missing: true, cell_mode: true });
  };
  const markupTypes = (ids: number[]) => void startJob("/meter-market/types/markup", { type_ids: ids });
  const busy = !canEdit || hasRunning;

  const manufacturerOptions = useMemo(
    () => [
      { id: ALL, label: "Все производители" },
      ...manufacturers.map((item) => ({
        id: String(item.id),
        label: item.name,
        hint: item.attribute_review > 0 ? `проверить: ${fmt(item.attribute_review)}` : `модификаций: ${fmt(item.modifications)}`,
      })),
    ],
    [manufacturers],
  );

  return (
    <div ref={scrollRef} className="scroll-mt-4">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <SearchField
          className="min-w-[16rem] flex-1"
          label="Поиск по таблице приборов"
          placeholder="Обозначение, модификация, ГРСИ, тип"
          value={draftSearch}
          onChange={setDraftSearch}
        />
        <Select
          ariaLabel="Производитель"
          className="w-60"
          value={manufacturerId === null ? ALL : String(manufacturerId)}
          onChange={(v) => setManufacturerId(v === ALL ? null : Number(v))}
          options={manufacturerOptions}
        />
        <Segmented
          label="Статус характеристик"
          value={review || "all"}
          onChange={(v) => setReview(v === "all" ? "" : v)}
          items={[
            { id: "all", label: "Все" },
            { id: "pending", label: "Проверить" },
            { id: "unresolved", label: "Не определено" },
          ]}
        />
        <span className="flex h-9 items-center gap-1 px-1">
          <Checkbox isSelected={showEmpty} onChange={setShowEmpty}>
            Без поверок
          </Checkbox>
          <InfoTip>Модификации справочника без единой поверки из Аршина. В отчёт не входят.</InfoTip>
        </span>
        <DropdownMenu
          title="Действия со справочником"
          trigger={<MoreHorizontal size={16} />}
          buttonClassName="flex h-9 w-9 items-center justify-center rounded-[10px] border border-white/10 bg-white/[0.04] text-zinc-400 hover:bg-white/[0.08] hover:text-zinc-200"
          items={[
            ...(selectedManufacturer
              ? [{ key: "sync", label: "Синхронизировать с ФГИС", icon: <RefreshCw size={14} />, disabled: busy, onSelect: () => void startJob(`/meter-market/manufacturers/${selectedManufacturer.id}/sync`) }]
              : []),
            { key: "missing", label: "Заполнить пустые ячейки (ИИ)", icon: <Wand2 size={14} />, disabled: busy, onSelect: () => void markupMissing() },
            { key: "full", label: "Полная ИИ-разметка", icon: <Sparkles size={14} />, disabled: busy, onSelect: () => void markupAll() },
          ]}
        />
      </div>

      <CatalogJobs jobs={jobs} onCancel={cancelJob} onDismiss={dismissJob} />

      {!rows ? (
        <SkeletonTable rows={12} columns={6} />
      ) : rows.length === 0 ? (
        <EmptyState title="Ничего не найдено" description="Измените поиск или фильтры." />
      ) : (
        <>
          <TableFrame busy={loading} className="max-h-[calc(100vh-14rem)]">
            <THead>
              <tr>
                <Th className="w-10 !pr-0">
                  <Checkbox
                    ariaLabel="Выбрать все типы на странице"
                    isSelected={allVisibleSelected}
                    isIndeterminate={!allVisibleSelected && someVisibleSelected}
                    onChange={toggleAll}
                  />
                </Th>
                <Th>Обозначение в Аршине</Th>
                <Th>Тип ПУ</Th>
                <Th>Исполнение</Th>
                <Th>Интерфейс</Th>
                <Th>МПИ</Th>
                <Th>ПП 890</Th>
                <Th align="right">Поверок</Th>
              </tr>
            </THead>
            <tbody>
              {rows.map((row, index) => (
                <Fragment key={row.key}>
                  {(index === 0 || rows[index - 1].type_id !== row.type_id) && (
                    <TypeHeader row={row} checked={selected.has(row.type_id)} showManufacturer={manufacturerId === null} onToggle={toggleType} />
                  )}
                  <DeviceRow row={row} active={row.key === openKey} onOpen={setOpenKey} />
                </Fragment>
              ))}
            </tbody>
          </TableFrame>
          <Pagination page={page} pageSize={PAGE_SIZE} total={total} onPage={goTo} />
        </>
      )}

      <SelectionBar count={selected.size} noun="типов" onClear={() => setSelected(new Set())}>
        <Button size="sm" variant="primary" icon={Sparkles} disabled={busy} onClick={() => markupTypes([...selected])}>
          Разметить ИИ
        </Button>
      </SelectionBar>

      <DeviceDrawer
        row={openKey ? openRow : null}
        canEdit={canEdit}
        busy={busy}
        onClose={() => setOpenKey(null)}
        onChanged={changed}
        onError={fail}
        onMarkupType={(typeId) => markupTypes([typeId])}
      />
    </div>
  );
}

/** Заголовок группы строк одного типа СИ: выбор для ИИ-разметки, ГРСИ, тип, производитель, решение по типу. */
const TypeHeader = memo(function TypeHeader({
  row,
  checked,
  showManufacturer,
  onToggle,
}: {
  row: MarketDeviceRow;
  checked: boolean;
  showManufacturer: boolean;
  onToggle: (typeId: number) => void;
}) {
  return (
    <tr className="bg-white/[0.025]">
      <td className="h-9 border-b border-white/[0.05] pl-4">
        <Checkbox ariaLabel={`Выбрать тип ${row.mit_number}`} isSelected={checked} onChange={() => onToggle(row.type_id)} />
      </td>
      <td colSpan={COLUMNS} className="h-9 border-b border-white/[0.05] px-3 pr-4">
        <div className="flex min-w-0 items-center gap-2 text-xs">
          <span className="font-medium text-zinc-200">{row.notation ?? row.mit_number}</span>
          <span className="tabular-nums text-zinc-500">{row.mit_number}</span>
          {showManufacturer && <span className="truncate text-zinc-500">· {row.manufacturer ?? "производитель не указан"}</span>}
          <Chip size="sm" color={REVIEW_COLOR[row.review_status]}>
            {REVIEW_LABEL[row.review_status]}
          </Chip>
        </div>
      </td>
    </tr>
  );
});

const yesNo = (value: boolean | null) => (value === null ? null : value ? "да" : "нет");

/** Значение ячейки: только значение; «ИИ, ждёт проверки» — жёлтая точка, нет данных — тире. */
function Value({ value, meta, review }: { value: string | null; meta?: MarketAttributeMetadata; review?: string | null }) {
  const pending = meta?.status === "pending";
  const missing = !value || value === "нет данных" || value === "н/д";
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      {(pending || review) && (
        <span className={cx("h-1.5 w-1.5 shrink-0 rounded-full", pending ? "bg-amber-400" : "bg-sky-400")} title={pending ? "ИИ — ждёт проверки" : "На согласовании"} />
      )}
      <span className={missing ? "text-zinc-600" : pending ? "text-amber-100" : "text-zinc-200"}>{missing ? "—" : value}</span>
    </span>
  );
}

const DeviceRow = memo(function DeviceRow({ row, active, onOpen }: { row: MarketDeviceRow; active: boolean; onOpen: (key: string) => void }) {
  const mod = row.modification;
  const meta = (field: string, byVariant: boolean) => (byVariant ? undefined : mod?.attributes[field]);
  const design = row.design === null ? null : DESIGN_LABEL[row.design] ?? row.design;
  return (
    <Tr
      interactive
      selected={active}
      onClick={() => onOpen(row.key)}
      className={row.excluded_reason ? "opacity-60" : undefined}
    >
      <Td className="w-10 !pr-0" />
      <Td className="max-w-[22rem]">
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onOpen(row.key);
          }}
          className="block w-full min-w-0 text-left outline-none focus-visible:rounded focus-visible:ring-2 focus-visible:ring-indigo-400/70"
        >
          <span className={cx("block truncate", row.raw ? "text-zinc-100" : "text-zinc-500")}>{row.raw || "без поверок"}</span>
          <span className={cx("block truncate text-xs", mod ? "text-zinc-500" : "text-amber-300/80")}>{mod ? mod.name : "не привязано к модификации"}</span>
        </button>
      </Td>
      <Td>
        <Value value={row.phase} meta={meta("phase", row.phase_by_variant)} />
      </Td>
      <Td>
        <Value value={design} meta={meta("design", row.design_by_variant)} />
      </Td>
      <Td className="max-w-[14rem]">
        <Value value={row.interface} meta={meta("interface", row.interface_by_variant)} review={row.interface_review} />
      </Td>
      <Td>
        <Value value={mod?.mpi_years == null ? null : `${mod.mpi_years} лет`} meta={mod?.attributes.mpi_years} />
      </Td>
      <Td>
        <Value value={yesNo(row.smart_890)} meta={meta("smart_890", row.smart_by_variant)} />
      </Td>
      <Td align="right" className="text-zinc-400">
        {fmt(row.count)}
      </Td>
    </Tr>
  );
});
