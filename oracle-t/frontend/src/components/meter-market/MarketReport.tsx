import { AlertTriangle, ArrowLeft, ChevronRight, Info, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { ApiError, api } from "../../api/client";
import type {
  MarketByYear,
  MarketDrillModification,
  MarketDrillType,
  MarketDrillVariant,
  MarketLocalization,
  MarketOverview,
  MarketSample,
  MarketStatus,
} from "../../api/types";
import { Segmented } from "../board/Segmented";
import { Banner, EmptyState, StatCard } from "../board/Surface";
import { Button } from "../board/Button";
import { Drawer, DrawerBody, DrawerHeader } from "../board/Drawer";
import { Select } from "../board/Field";
import { THead, TableFrame, Td, Th, Tr } from "../board/Table";
import { Tabs } from "../board/Tabs";
import { toast } from "../board/Feedback";
import { Tooltip } from "../ui/Tooltip";
import { BarList, Donut, ExplainNumber, ExportButton, MatrixTable, Panel } from "./common";
import { ExplainPanel, type ExplainScope } from "./ExplainPanel";
import { fmt, fmtDay, fmtShare, quarterLabel } from "./format";
import { useReportVersion } from "./reportStore";
import { SkeletonList, SkeletonReport, SkeletonTable } from "../board/Skeleton";

/**
 * Отчёт «Рынок ПУ» по поверкам ФГИС «Аршин» (раздел 79 ARCHITECTURE.md, раздел 8 ТЗ).
 *
 * Четыре экрана повторяют страницы Power BI аналитика, чтобы руководство читало тот же
 * отчёт, только собранный Совой. Клик по производителю, исполнению, типу ПУ или интерфейсу
 * сужает остальные блоки экрана; из таблицы производителей можно уйти вглубь — тип ГРСИ →
 * модификация → варианты написания → записи поверок.
 */

type Screen = "overview" | "designs" | "groups" | "localization";
type PeriodKind = "ytd" | "quarters" | "months" | "all";

const SCREENS: { value: Screen; label: string }[] = [
  { value: "overview", label: "Общая информация" },
  { value: "designs", label: "Исполнения и типы" },
  { value: "groups", label: "Группы компаний" },
  { value: "localization", label: "Локализация" },
];

const MONTHS = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];

function lastFullMonth(edge: string): { year: number; month: number } {
  const [y, m] = edge.split("-").map(Number);
  return m === 1 ? { year: y - 1, month: 12 } : { year: y, month: m - 1 };
}

/** Выбранные кварталы/месяцы из значения периода: `quarters:2026-1,2025-4` → «2026-1», «2025-4». */
function parseSet(arg: string | undefined): string[] {
  return (arg ?? "").split(",").filter(Boolean);
}

function PeriodPicker({
  edge,
  loadedMonth,
  value,
  onChange,
}: {
  edge: string;
  loadedMonth: string | null;
  value: string;
  onChange: (v: string) => void;
}) {
  const fullMonth = lastFullMonth(edge);
  // Месяц последнего пакета доступен, даже если он ещё неполный (замечание аналитика 06.11.2026).
  const [ly, lm] = (loadedMonth ?? "").split("-").map(Number);
  const last = ly && (ly > fullMonth.year || (ly === fullMonth.year && lm > fullMonth.month)) ? { year: ly, month: lm } : fullMonth;
  const monthOpen = (y: number, m: number) => y < last.year || (y === last.year && m <= last.month);
  const quarterOpen = (y: number, q: number) => monthOpen(y, (q - 1) * 3 + 1);
  const years = Array.from({ length: last.year - 2021 + 1 }, (_, i) => last.year - i);
  const [kind, arg] = value.split(":") as [PeriodKind, string | undefined];
  const picked = kind === "quarters" || kind === "months" ? parseSet(arg) : [];
  // Год для переключателей — отдельное состояние: выбор может охватывать несколько лет.
  const [viewYear, setViewYear] = useState(() => Number((picked[0] ?? arg ?? String(last.year)).slice(0, 4)) || last.year);

  const pad = (m: number) => String(m).padStart(2, "0");
  const key = (k: PeriodKind, y: number, n: number) => (k === "quarters" ? `${y}-${n}` : `${y}-${pad(n)}`);
  const commit = (k: PeriodKind, keys: string[]) => {
    const sorted = [...keys].sort();
    onChange(sorted.length ? `${k}:${sorted.join(",")}` : "all");
  };
  const switchKind = (k: PeriodKind) => {
    if (k === "all") onChange("all");
    else if (k === "ytd") onChange(`ytd:${viewYear}`);
    else {
      // Год на экране важнее последнего загруженного: иначе к 2025 незаметно добавлялся IV квартал 2026.
      const month = viewYear === last.year ? last.month : 12;
      onChange(k === "quarters" ? `quarters:${key(k, viewYear, Math.ceil(month / 3))}` : `months:${key(k, viewYear, month)}`);
    }
  };
  const toggle = (k: "quarters" | "months", n: number) => {
    const id = key(k, viewYear, n);
    const current = kind === k ? picked : [];
    if (current.includes(id)) {
      if (current.length > 1) commit(k, current.filter((x) => x !== id)); // последний не снимаем
    } else {
      commit(k, [...current, id]);
    }
  };
  const chip = (active: boolean, disabled: boolean) =>
    `h-8 rounded-lg border px-2.5 text-[13px] transition-colors ${
      active
        ? "border-indigo-400/40 bg-indigo-500/20 text-indigo-200"
        : "border-white/10 bg-white/[0.03] text-zinc-300 hover:bg-white/[0.06]"
    } ${disabled ? "pointer-events-none opacity-30" : ""}`;

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Segmented<PeriodKind>
        size="sm"
        value={kind}
        onChange={switchKind}
        label="Период"
        items={[
          { id: "ytd", label: "Год" },
          { id: "quarters", label: "Кварталы" },
          { id: "months", label: "Месяцы" },
          { id: "all", label: "Все годы" },
        ]}
      />
      {kind !== "all" && (
        <Select
          size="sm"
          className="w-24"
          ariaLabel="Год"
          value={String(viewYear)}
          onChange={(v) => {
            const y = Number(v);
            setViewYear(y);
            if (kind === "ytd") onChange(`ytd:${y}`);
          }}
          options={years.map((y) => ({ id: String(y), label: String(y) }))}
        />
      )}
      {kind === "quarters" &&
        [1, 2, 3, 4].map((q) => (
          <button
            key={q}
            type="button"
            className={chip(picked.includes(key("quarters", viewYear, q)), !quarterOpen(viewYear, q))}
            onClick={() => toggle("quarters", q)}
          >
            {q} кв.
          </button>
        ))}
      {kind === "months" &&
        MONTHS.map((label, i) => (
          <button
            key={label}
            type="button"
            title={viewYear === last.year && i + 1 === last.month && last.month !== fullMonth.month ? "месяц ещё не завершён" : undefined}
            className={chip(picked.includes(key("months", viewYear, i + 1)), !monthOpen(viewYear, i + 1))}
            onClick={() => toggle("months", i + 1)}
          >
            {label}
            {viewYear === last.year && i + 1 === last.month && last.month !== fullMonth.month ? "*" : ""}
          </button>
        ))}
      {picked.length > 1 && <span className="text-xs text-zinc-500">выбрано: {picked.length}</span>}
    </div>
  );
}

interface Filters {
  manufacturer_id: number | null;
  design: string | null;
  phase: string | null;
  interface: string | null;
  smart: "yes" | "no" | null;
}
const NO_FILTERS: Filters = { manufacturer_id: null, design: null, phase: null, interface: null, smart: null };
// Фильтра «ПП 890 не определено» нет (замечание 09.11.2026): статусы — «Соответствует», «Не
// соответствует» и «Нет данных»; последнее не фильтр, а число с причинами в детализации.
const SMART_LABELS = { yes: "Соответствуют ПП 890", no: "Не соответствуют ПП 890" } as const;
type OnExplain = (scope: ExplainScope) => void;

function query(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") search.set(key, String(value));
  }
  return search.toString();
}

export function MarketReport({ status }: { status: MarketStatus }) {
  const [screen, setScreen] = useState<Screen>("overview");
  const [period, setPeriod] = useState(() => `ytd:${lastFullMonth(status.edge!).year}`);
  // Ошибка загрузки — всплывающим сообщением (раздел 163), а не полосой над отчётом. Стабильная ссылка: она в
  // зависимостях загрузчиков экранов.
  const onError = useCallback((message: string) => toast(message, "error"), []);
  const [drill, setDrill] = useState<{ manufacturerId: number; name: string } | null>(null);
  const [explain, setExplain] = useState<ExplainScope | null>(null);

  return (
    <div className="space-y-5">
      <Tabs<Screen>
        label="Экран отчёта"
        value={screen}
        onChange={setScreen}
        items={SCREENS.map((s) => ({ id: s.value, label: s.label }))}
        trailing={screen === "overview" ? <PeriodPicker edge={status.edge!} loadedMonth={status.loaded_month} value={period} onChange={setPeriod} /> : undefined}
      />
      {screen === "overview" && (
        <OverviewScreen
          period={period}
          onError={onError}
          onDrill={(id, name) => setDrill({ manufacturerId: id, name })}
          onExplain={setExplain}
        />
      )}
      {screen === "designs" && <DesignsScreen onError={onError} onExplain={setExplain} />}
      {screen === "groups" && <GroupsScreen onError={onError} onExplain={setExplain} />}
      {screen === "localization" && <LocalizationScreen status={status} onError={onError} onExplain={setExplain} />}
      <DrillPanel period={period} start={drill} onClose={() => setDrill(null)} />
      <ExplainPanel scope={explain} onClose={() => setExplain(null)} canEdit={status.can_edit} />
    </div>
  );
}

function useLoad<T>(path: string, onError: (message: string) => void): T | null {
  const [data, setData] = useState<T | null>(null);
  // Правка в детализации поднимает версию — экран перечитывает данные, не дожидаясь нового открытия.
  const version = useReportVersion();
  useEffect(() => {
    let cancelled = false;
    api
      .get<T>(path)
      .then((result) => !cancelled && setData(result))
      .catch((err) => !cancelled && onError(err instanceof ApiError ? err.message : "Не удалось загрузить отчёт"));
    return () => {
      cancelled = true;
    };
  }, [path, onError, version]);
  return data;
}

// ── Экран 1 ────────────────────────────────────────────────────────────────────────────────

function OverviewScreen({
  period,
  onError,
  onDrill,
  onExplain,
}: {
  period: string;
  onError: (message: string) => void;
  onDrill: (manufacturerId: number, name: string) => void;
  onExplain: OnExplain;
}) {
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const params = useMemo(() => query({ period, ...filters }), [period, filters]);
  const data = useLoad<MarketOverview>(`/meter-market/overview?${params}`, onError);
  const set = (patch: Partial<Filters>) => setFilters((prev) => ({ ...prev, ...patch }));
  const active = Object.entries(filters).filter(([, v]) => v !== null);

  if (!data) return <SkeletonReport columns={6} rows={10} right={[1, 2, 3, 4, 5]} />;
  const manufacturerName = data.manufacturers.find((m) => m.key === filters.manufacturer_id)?.name;
  const exportQuery = (table: string) => `table=${table}&${params}`;
  // Детализация числа: текущие фильтры экрана плюс уточнение (строка таблицы, сегмент).
  const explain = (title: string, patch: Partial<Filters> | { smart: "nodata" } = {}) =>
    onExplain({ kind: "overview", title, params: { period, ...filters, ...patch } });
  return (
    <div className="space-y-5">
      {/* 07.12.2026 (раздел 162): главные числа — карточками BoardUI (Stat Cards), каждая открывает детализацию. */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard
          label={`Поверено счётчиков · ${data.period.label}${active.length > 0 ? " · с фильтром" : ""}`}
          value={fmt(data.total)}
          hint={
            <>
              {data.unmapped > 0 ? <span className="block text-amber-300/90">из них не размечено {fmt(data.unmapped)}</span> : <span className="block">все написания размечены</span>}
              {/* Отчёт поквартальный, но общее число на сегодня — рядом (аналитик 17.12.2026, раздел 212) */}
              {data.to_date && (
                <span className="mt-1 block text-zinc-300" title={`с учётом поверок с ${fmtDay(data.to_date.since)} по дату последнего пакета ФГИС «Аршин»`}>
                  всего на {fmtDay(data.to_date.date)} — <span className="font-semibold tabular-nums text-white">{fmt(data.to_date.total)}</span>
                </span>
              )}
            </>
          }
          onClick={() => explain("Поверенные счётчики электроэнергии")}
        />
        {data.smart_counts && (
          <>
            <StatCard
              label="Соответствуют ПП 890"
              tone="good"
              value={fmt(data.smart_counts.yes)}
              hint={data.total ? fmtShare((data.smart_counts.yes / data.total) * 100) : undefined}
              onClick={() => explain("Соответствуют ПП 890", { smart: "yes" })}
            />
            <StatCard
              label="Не соответствуют ПП 890"
              tone="bad"
              value={fmt(data.smart_counts.no)}
              hint={data.total ? fmtShare((data.smart_counts.no / data.total) * 100) : undefined}
              onClick={() => explain("Не соответствуют ПП 890", { smart: "no" })}
            />
            <StatCard
              label="ПП 890: нет данных"
              tone="muted"
              value={fmt(data.smart_counts.nodata)}
              hint="причины — в детализации"
              onClick={() => explain("ПП 890: нет данных — причины", { smart: "nodata" })}
            />
          </>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-500">
        <span>Показать поверки по ПП 890</span>
        <Tooltip
          content={
            <div className="max-w-xs space-y-1.5 text-left text-xs leading-relaxed">
              <p>
                Соответствие ПП РФ 890 — это не локализация (РПП). Счётчик должен быть интеллектуальным: отвечать
                требованиям раздела III постановления (два интерфейса связи, журнал событий, профиль нагрузки,
                электронные пломбы, управление нагрузкой и др.).
              </p>
              <p>
                Признак стоит у модификации: в одном описании типа бывают и интеллектуальные, и простейшие приборы.
                Его выставляет ИИ по тексту раздела III, а аналитик может задать своё решение в справочнике — оно
                важнее.
              </p>
              <p>
                «Нет данных» — написание модификации ещё не размечено, проверка не выполнялась или ИИ не хватило
                сведений в описании типа. Причину по каждой позиции показывает детализация числа.
              </p>
            </div>
          }
        >
          <span className="cursor-help text-zinc-500 hover:text-zinc-300" tabIndex={0} aria-label="Что такое ПП 890">
            <Info size={14} />
          </span>
        </Tooltip>
        <Segmented
          size="sm"
          label="Поверки по ПП 890"
          value={filters.smart ?? "all"}
          onChange={(v) => set({ smart: v === "all" ? null : (v as Filters["smart"]) })}
          items={[
            { id: "all", label: "все" },
            { id: "yes", label: "соответствуют" },
            { id: "no", label: "не соответствуют" },
          ]}
        />
      </div>

      {active.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {filters.manufacturer_id !== null && (
            <Chip label={manufacturerName ?? "производитель"} onClear={() => set({ manufacturer_id: null })} />
          )}
          {filters.design && <Chip label={filters.design} onClear={() => set({ design: null })} />}
          {filters.phase && <Chip label={filters.phase} onClear={() => set({ phase: null })} />}
          {filters.interface && <Chip label={filters.interface} onClear={() => set({ interface: null })} />}
          {filters.smart && <Chip label={SMART_LABELS[filters.smart]} onClear={() => set({ smart: null })} />}
          <button type="button" className="text-zinc-500 hover:text-zinc-300" onClick={() => setFilters(NO_FILTERS)}>
            сбросить всё
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        <Panel
          title="Производители"
          subtitle="владелец описания типа; клик — фильтр, стрелка — подробности"
          actions={
            <div className="flex gap-2">
              <ExportButton query={exportQuery("powerbi")} onError={onError} label="Для Power BI" />
              <ExportButton query={exportQuery("manufacturers")} onError={onError} />
            </div>
          }
        >
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-white/[0.08] text-xs text-zinc-500">
                <th className="py-2 text-left font-medium">Производитель</th>
                <th className="py-2 text-right font-medium">Количество</th>
                <th className="py-2 text-right font-medium">Доля</th>
                <th className="w-8" />
              </tr>
            </thead>
            <tbody>
              {data.manufacturers.map((row) => {
                const id = row.key as number;
                const selected = filters.manufacturer_id === id;
                return (
                  <tr
                    key={String(row.key)}
                    className={`border-t border-white/[0.04] ${selected ? "bg-indigo-500/10" : "hover:bg-white/[0.02]"}`}
                  >
                    <td className="py-1.5">
                      <button
                        type="button"
                        className={`text-left ${selected ? "text-zinc-100" : "text-zinc-300 hover:text-zinc-100"}`}
                        onClick={() => set({ manufacturer_id: selected ? null : id })}
                      >
                        {row.name}
                      </button>
                    </td>
                    <td className="py-1.5 text-right tabular-nums text-zinc-200">
                      <ExplainNumber value={fmt(row.count)} onClick={() => explain(row.name ?? "Производитель", { manufacturer_id: id })} />
                    </td>
                    <td className="py-1.5 text-right tabular-nums text-zinc-500">{fmtShare(row.share)}</td>
                    <td className="py-1.5 text-right">
                      <button
                        type="button"
                        title="Типы и модификации"
                        onClick={() => onDrill(id, row.name ?? "")}
                        className="rounded p-1 text-zinc-600 hover:bg-white/[0.06] hover:text-zinc-300"
                      >
                        <ChevronRight size={14} />
                      </button>
                    </td>
                  </tr>
                );
              })}
              <tr className="border-t border-white/[0.12] font-semibold text-zinc-100">
                <td className="py-2">Всего</td>
                <td className="py-2 text-right tabular-nums">
                  <ExplainNumber
                    value={fmt(data.manufacturers.reduce((sum, row) => sum + row.count, 0))}
                    onClick={() => explain("Поверенные счётчики электроэнергии")}
                  />
                </td>
                <td className="py-2 text-right tabular-nums text-zinc-500">100,00 %</td>
                <td />
              </tr>
            </tbody>
          </table>
        </Panel>

        <div className="space-y-5">
          <Panel title="Исполнения" actions={<ExportButton query={exportQuery("designs")} onError={onError} />}>
            <Donut
              rows={data.designs.map((r) => ({ key: String(r.key), count: r.count, share: r.share }))}
              selected={filters.design}
              onSelect={(design) => set({ design })}
              onExplain={(design) => explain(`Исполнение: ${design}`, { design })}
            />
          </Panel>
          <Panel title="Тип ПУ" actions={<ExportButton query={exportQuery("phases")} onError={onError} />}>
            <Donut
              rows={data.phases.map((r) => ({ key: String(r.key), count: r.count, share: r.share }))}
              selected={filters.phase}
              onSelect={(phase) => set({ phase })}
              onExplain={(phase) => explain(`Тип ПУ: ${phase}`, { phase })}
            />
          </Panel>
        </div>
      </div>

      <Panel
        title="Интерфейсы"
        subtitle="тыс. поверок; составные значения — как в справочнике"
        actions={<ExportButton query={exportQuery("interfaces")} onError={onError} />}
      >
        <BarList
          rows={data.interfaces.map((r) => ({ key: String(r.key), count: r.count }))}
          selected={filters.interface}
          onSelect={(value) => set({ interface: value })}
          onExplain={(value) => explain(`Интерфейс: ${value}`, { interface: value })}
        />
      </Panel>
    </div>
  );
}

function Chip({ label, onClear }: { label: string; onClear: () => void }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2.5 py-1 text-indigo-300">
      {label}
      <button type="button" onClick={onClear} aria-label="Снять фильтр" className="hover:text-white">
        <X size={12} />
      </button>
    </span>
  );
}

// ── Экраны 2–3 ─────────────────────────────────────────────────────────────────────────────

/** Период детализации ячейки «по годам»: год столбца или все годы для «Всего». */
const yearPeriod = (column: string | null) => (column ? `year:${column}` : "all");

function DesignsScreen({ onError, onExplain }: { onError: (message: string) => void; onExplain: OnExplain }) {
  const [phase, setPhase] = useState<string>("");
  const data = useLoad<MarketByYear>(`/meter-market/designs?${query({ phase })}`, onError);
  const explainCell = (row: string | null, child: string | null, column: string | null) => {
    const manufacturer = data?.rows.find((r) => String(r.manufacturer_id ?? r.name) === row);
    const title = [manufacturer?.name ?? "Все производители", child, phase || null, column ?? "все годы"].filter(Boolean).join(" · ");
    onExplain({
      kind: "overview",
      title,
      params: {
        period: yearPeriod(column),
        manufacturer_id: manufacturer?.manufacturer_id ?? null,
        design: child,
        phase: phase || null,
      },
    });
  };
  return (
    <Panel
      title={`Исполнения и типы приборов учёта ЭЭ. ${data?.label ?? ""}`}
      subtitle="производитель → исполнения, по годам поверки"
      actions={
        <div className="flex items-center gap-2">
          <Segmented<string>
            size="sm"
            label="Тип ПУ"
            value={phase || "all"}
            onChange={(v) => setPhase(v === "all" ? "" : v)}
            items={[
              { id: "all", label: "Все" },
              { id: "1ф", label: "1ф" },
              { id: "3ф", label: "3ф" },
            ]}
          />
          <ExportButton query={query({ table: "designs_by_year", phase })} onError={onError} />
        </div>
      }
    >
      {data ? (
        <MatrixTable
          firstHeader="Производитель / исполнение"
          columns={data.years.map(String)}
          columnLabel={(c) => c}
          rows={data.rows.map((row) => ({
            key: String(row.manufacturer_id ?? row.name),
            label: row.name,
            values: row.years,
            total: row.total,
            children: (row.designs ?? []).map((d) => ({ key: d.design, label: d.design, values: d.years, total: d.total })),
          }))}
          totals={data.totals}
          total={data.total}
          onCellClick={explainCell}
        />
      ) : (
        <SkeletonTable rows={8} columns={6} right={[1, 2, 3, 4, 5]} className="border-0 bg-transparent" />
      )}
    </Panel>
  );
}

function GroupsScreen({ onError, onExplain }: { onError: (message: string) => void; onExplain: OnExplain }) {
  const data = useLoad<MarketByYear>("/meter-market/groups", onError);
  const explainCell = (row: string | null, child: string | null, column: string | null) => {
    const company = child ? data?.rows.find((r) => r.name === row)?.companies?.find((c) => c.name === child) : undefined;
    onExplain({
      kind: "overview",
      title: [row ?? "Все группы", child, column ?? "все годы"].filter(Boolean).join(" · "),
      params: { period: yearPeriod(column), group: row, manufacturer_id: company?.manufacturer_id ?? null },
    });
  };
  return (
    <Panel
      title={`Данные о поверке ПУ ЭЭ за ${data?.label ?? ""} в рамках групп компаний`}
      subtitle="состав группы — на год поверки (справочник «Группы компаний»)"
      actions={<ExportButton query="table=groups" onError={onError} />}
    >
      {data ? (
        <MatrixTable
          firstHeader="Группа / компания"
          columns={data.years.map(String)}
          columnLabel={(c) => c}
          rows={data.rows.map((row) => ({
            key: row.name,
            label: row.name,
            values: row.years,
            total: row.total,
            children: (row.companies ?? []).map((c) => ({ key: c.name, label: c.name, values: c.years, total: c.total })),
          }))}
          totals={data.totals}
          total={data.total}
          onCellClick={explainCell}
        />
      ) : (
        <SkeletonTable rows={8} columns={6} right={[1, 2, 3, 4, 5]} className="border-0 bg-transparent" />
      )}
    </Panel>
  );
}

// ── Экран 4 ────────────────────────────────────────────────────────────────────────────────

function LocalizationScreen({
  status,
  onError,
  onExplain,
}: {
  status: MarketStatus;
  onError: (message: string) => void;
  onExplain: OnExplain;
}) {
  const [requirement, setRequirement] = useState<string>("");
  const data = useLoad<MarketLocalization>(`/meter-market/localization?${query({ requirement })}`, onError);
  const explainCell = (row: string | null, child: string | null, column: string | null) => {
    const manufacturer = data?.rows.find((r) => String(r.manufacturer_id ?? r.name) === row);
    const title = [
      manufacturer?.name ?? "Все производители",
      child ? `${child} баллов` : null,
      column ? quarterLabel(column) : "все кварталы",
      requirement ? `требования ${requirement}` : null,
    ]
      .filter(Boolean)
      .join(" · ");
    onExplain({
      kind: "localization",
      title: `Локализация: ${title}`,
      params: { manufacturer_id: manufacturer?.manufacturer_id ?? null, score: child, quarter: column, requirement: requirement || null },
    });
  };
  const years = status.thresholds.map((t) => String(t.year));
  return (
    <div className="space-y-4">
      <Panel
        title={`Количество поверенных счётчиков ЭЭ в 2025 – ${status.edge_label ?? ""}, соответствующих требованиям локализации`}
        subtitle="Точкой отсчёта является дата включения исполнения в реестр российской промышленной продукции"
        actions={
          <div className="flex items-center gap-2">
            <Segmented<string>
              size="sm"
              label="Соответствие требованиям года"
              value={requirement || "all"}
              onChange={(v) => setRequirement(v === "all" ? "" : v)}
              items={[{ id: "all", label: "Все" }, ...years.map((y) => ({ id: y, label: `Требования ${y}` }))]}
            />
            <ExportButton query={query({ table: "localization", requirement })} onError={onError} />
          </div>
        }
      >
        {data ? (
          <>
            {data.undated > 0 && (
              <p className="mb-3 flex items-center gap-1.5 text-xs text-amber-400">
                <AlertTriangle size={13} />
                {fmt(data.undated)} поверок не учтено — у исполнений нет даты внесения в РПП. Дата приходит из ГИСП
                или вносится в справочнике.
              </p>
            )}
            <MatrixTable
              firstHeader="Производитель / баллы"
              columns={data.quarters}
              columnLabel={quarterLabel}
              rows={data.rows.map((row) => ({
                key: String(row.manufacturer_id ?? row.name),
                label: row.name,
                values: row.quarters,
                total: row.total,
                children: row.scores.map((s) => ({
                  key: String(s.score),
                  label: `${s.score} баллов${s.requirement_year ? ` · требования ${s.requirement_year}` : ""}`,
                  values: s.quarters,
                  total: s.total,
                })),
              }))}
              totals={data.totals}
              total={data.total}
              onCellClick={explainCell}
            />
          </>
        ) : (
          <SkeletonTable rows={8} columns={6} right={[1, 2, 3, 4, 5]} className="border-0 bg-transparent" />
        )}
      </Panel>
      <p className="text-xs text-zinc-600">
        * данные о реальном количестве локализованных ПУ могут отличаться от данных ФГИС «Аршин» и зависят от
        «честности» производителя
      </p>
    </div>
  );
}

// ── Вглубь: производитель → тип → модификация → варианты → поверки ─────────────────────────

type DrillLevel =
  | { kind: "types"; manufacturerId: number; title: string }
  | { kind: "modifications"; typeId: number; title: string }
  | { kind: "variants"; modificationId: number | null; typeId: number; title: string }
  | { kind: "samples"; variantId: number; title: string };

function DrillPanel({
  period,
  start,
  onClose,
}: {
  period: string;
  start: { manufacturerId: number; name: string } | null;
  onClose: () => void;
}) {
  // 07.12.2026 (раздел 163): та же боковая панель BoardUI, что в справочнике; путь вглубь — «крошками» в шапке,
  // уровни — таблицей. Пока панель уезжает, показываем последний производитель.
  const [stack, setStack] = useState<DrillLevel[]>([]);
  const [lastStart, setLastStart] = useState<typeof start>(null);
  if (start && start !== lastStart) {
    setLastStart(start);
    setStack([{ kind: "types", manufacturerId: start.manufacturerId, title: start.name }]);
  }
  const [rows, setRows] = useState<unknown[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const level = stack[stack.length - 1] as DrillLevel | undefined;

  const load = useCallback(async () => {
    if (!level) return;
    setRows(null);
    setError(null);
    try {
      if (level.kind === "samples") {
        setRows(await api.get<MarketSample[]>(`/meter-market/variants/${level.variantId}/samples?${query({ period })}`));
        return;
      }
      const params =
        level.kind === "types"
          ? { manufacturer_id: level.manufacturerId }
          : level.kind === "modifications"
            ? { type_id: level.typeId }
            : level.modificationId !== null
              ? { modification_id: level.modificationId }
              : { unmapped_type_id: level.typeId };
      const result = await api.get<{ rows: unknown[] }>(`/meter-market/drill?${query({ period, ...params })}`);
      setRows(result.rows);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось загрузить");
    }
  }, [level, period]);

  useEffect(() => {
    void load();
  }, [load]);

  const push = (next: DrillLevel) => setStack((prev) => [...prev, next]);
  const countCell = (count: number) => (
    <Td align="right" className="text-zinc-200">
      {fmt(count)}
    </Td>
  );

  return (
    <Drawer isOpen={start !== null} onOpenChange={(open) => !open && onClose()} size="lg" label="Вглубь по производителю">
      {level && (
        <>
          <DrawerHeader
            title={level.title}
            onClose={onClose}
            leading={
              stack.length > 1 ? (
                <Button size="sm" variant="ghost" iconOnly icon={ArrowLeft} aria-label="Назад" onClick={() => setStack((prev) => prev.slice(0, -1))} />
              ) : undefined
            }
            description={
              stack.length > 1 && (
                <nav className="flex flex-wrap items-center gap-1" aria-label="Путь">
                  {stack.slice(0, -1).map((item, index) => (
                    <span key={index} className="flex items-center gap-1">
                      {index > 0 && <ChevronRight size={12} className="text-zinc-600" />}
                      <button type="button" onClick={() => setStack((prev) => prev.slice(0, index + 1))} className="hover:text-zinc-200">
                        {item.title}
                      </button>
                    </span>
                  ))}
                </nav>
              )
            }
          />
          <DrawerBody>
            {error && <Banner tone="error">{error}</Banner>}
            {!rows && !error && <SkeletonList rows={8} />}
            {rows && rows.length === 0 && <EmptyState title="Нет поверок за период" />}
            {rows && rows.length > 0 && (
              <TableFrame>
                {level.kind === "samples" ? (
                  <>
                    <THead>
                      <tr>
                        <Th>Дата</Th>
                        <Th>Поверитель</Th>
                        <Th>Зав. №</Th>
                        <Th align="right">ID ФГИС</Th>
                      </tr>
                    </THead>
                    <tbody>
                      {(rows as MarketSample[]).map((row) => (
                        <Tr key={row.global_id} className={row.annulled || !row.applicable ? "text-zinc-500 line-through" : "text-zinc-300"}>
                          <Td className="whitespace-nowrap">{row.verification_date.split("-").reverse().join(".")}</Td>
                          <Td>{row.org}</Td>
                          <Td className="font-mono">{row.mi_number}</Td>
                          <Td align="right" className="font-mono">
                            {row.url ? (
                              <a href={row.url} target="_blank" rel="noreferrer" className="text-indigo-300 hover:text-indigo-200">
                                {row.global_id}
                              </a>
                            ) : (
                              row.global_id
                            )}
                          </Td>
                        </Tr>
                      ))}
                    </tbody>
                  </>
                ) : (
                  <>
                    <THead>
                      <tr>
                        <Th>{level.kind === "types" ? "Тип СИ" : level.kind === "modifications" ? "Модификация" : "Написание в Аршине"}</Th>
                        <Th align="right">Поверок</Th>
                      </tr>
                    </THead>
                    <tbody>
                      {level.kind === "types" &&
                        (rows as MarketDrillType[]).map((row) => (
                          <Tr key={row.id} interactive onClick={() => push({ kind: "modifications", typeId: row.id, title: `${row.mit_number} ${row.notation ?? ""}` })}>
                            <Td>
                              <span className="text-zinc-100">{row.mit_number}</span>
                              <span className="ml-2 text-zinc-400">{row.notation}</span>
                              <span className="block truncate text-xs text-zinc-500">{row.title}</span>
                            </Td>
                            {countCell(row.count)}
                          </Tr>
                        ))}
                      {level.kind === "modifications" &&
                        (rows as MarketDrillModification[]).map((row) => (
                          <Tr key={row.id ?? "unmapped"} interactive onClick={() => push({ kind: "variants", modificationId: row.id, typeId: level.typeId, title: row.name })}>
                            <Td>
                              <span className={row.id === null ? "text-amber-300" : "text-zinc-100"}>{row.name}</span>
                              {row.id !== null && (
                                <span className="block text-xs text-zinc-500">{[row.phase, row.design, row.interface].filter(Boolean).join(" · ")}</span>
                              )}
                            </Td>
                            {countCell(row.count)}
                          </Tr>
                        ))}
                      {level.kind === "variants" &&
                        (rows as MarketDrillVariant[]).map((row) => (
                          <Tr key={row.id} interactive onClick={() => push({ kind: "samples", variantId: row.id, title: `«${row.raw}»` })}>
                            <Td>
                              <span className="break-all font-mono text-xs text-zinc-100">{row.raw}</span>
                              {row.mapped_by && <span className="block text-xs text-zinc-500">{MAPPED_BY[row.mapped_by]}</span>}
                            </Td>
                            {countCell(row.count)}
                          </Tr>
                        ))}
                    </tbody>
                  </>
                )}
              </TableFrame>
            )}
          </DrawerBody>
        </>
      )}
    </Drawer>
  );
}

const MAPPED_BY: Record<string, string> = {
  import: "из справочника",
  auto: "сведено автоматически",
  manual: "размечено вручную",
  ai: "размечено ИИ по описанию типа",
};
