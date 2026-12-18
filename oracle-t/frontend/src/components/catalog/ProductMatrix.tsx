import { useMemo } from "react";

import { Info, Layers } from "lucide-react";

import type { Product, ProductMounting, SiType } from "../../api/types";
import { distinctDisplayNames } from "../../utils/format";
import { Tooltip } from "../ui/Tooltip";

// Модели производителя, разложенные по исполнениям: строки — фазность, столбцы — способ
// установки (предложение тестировщика 18.09.2026). Сплошной список из двух сотен позиций
// Энергомеры не отвечал на вопрос «какие у них есть трёхфазные сплиты» — матрица отвечает.
//
// Модель с универсальным корпусом (DIN-рейка + винты) стоит в каждом подходящем столбце:
// продавцу важно, что прибор подходит под щит, а не то, что он «в первую очередь» DIN.
// Снятые с производства уходят в конец ячейки и приглушены: они интересны только когда
// заказчик всё ещё указывает их в документации.
//
// 14.10.2026 (редизайн каталога): у плашки модели — только название и номер ГРСИ. Пометки
// «из реестра ФГИС», «снят с производства», «⚠ проверить» разными цветами превращали
// матрицу в пёструю ленту; снятые и так стоят отдельным списком в конце ячейки, «нужно
// проверить» — янтарная точка с причиной в подсказке, происхождение — в подсказке названия.

type ColumnKey = ProductMounting | "unknown";
// Строки — фазность и способ включения, как в одиннадцати типах файла «Параметры для ПУ»
// (25.09.2026): «трёхфазные» одной строкой смешивали прямое включение с трансформаторным,
// а это разные закупки. Модель без определённого включения остаётся в строке по фазности.
type RowKey =
  | "1"
  | "3_direct"
  | "3_semi"
  | "3_indirect"
  | "3"
  | "hv"
  | "unknown";

const COLUMNS: { key: ColumnKey; label: string; hint: string }[] = [
  { key: "split", label: "Сплит", hint: "наружная установка, на опору" },
  { key: "din", label: "DIN-рейка", hint: "рейка ТН35, компактный корпус" },
  { key: "panel", label: "Щит / шкаф", hint: "крепление на винты, щитовой корпус" },
  { key: "unknown", label: "Не определено", hint: "нет характеристик «Тип монтажа» / «Тип корпуса»" },
];

const ROWS: { key: RowKey; label: string }[] = [
  { key: "1", label: "Однофазные" },
  { key: "3_direct", label: "Трёхфазные прямого включения" },
  { key: "3_semi", label: "Трёхфазные полукосвенного включения" },
  { key: "3_indirect", label: "Трёхфазные косвенного включения" },
  { key: "3", label: "Трёхфазные, включение не определено" },
  { key: "hv", label: "Высоковольтные (ВПУ)" },
];
// Строки «Фазность не определена» больше нет (замечание 12.11.2026): в ней оказывались
// поверочные установки, устройства регулирования и снятые с производства типы из реестра —
// к счётчикам, которые сравниваются в закупках, они не относятся.

function rowsOf(p: Product): RowKey[] {
  const rows = new Set<RowKey>();
  for (const kind of p.meter_kinds ?? []) {
    if (kind === "hv") rows.add("hv");
    else if (kind.startsWith("1ph")) rows.add("1");
    else if (kind.startsWith("3ph_direct")) rows.add("3_direct");
    else if (kind.startsWith("3ph_semi")) rows.add("3_semi");
    else if (kind.startsWith("3ph_indirect")) rows.add("3_indirect");
  }
  if (rows.size) return [...rows];
  return p.phases === 1 ? ["1"] : p.phases === 3 ? ["3"] : [];
}

// Код корпуса в обозначении: МИРТЕК-12-РУ-SP17, НАРТИС-И100-W115 (как `body_code` на сервере).
const BODY_CODE_RE = /(?:^|[\s\-‑])(?:SP|D|W)\d{1,3}[a-z]?(?=$|[\s\-‑,.;)])/;

function hasBodyCode(p: Product): boolean {
  return BODY_CODE_RE.test(p.model_code ?? "") || BODY_CODE_RE.test(p.model_name);
}

function columnsOf(p: Product): ColumnKey[] {
  return p.mountings.length ? p.mountings : ["unknown"];
}

// Корпус Энергомеры в обозначении: «CE207 R7.849.2.OA…» → «CE207 R7», «CE208 C4.846…» → «CE208 C4»,
// «CE101 R5.1 145» → «CE101 R5.1» (R5.1 — свой корпус). Латинская и кириллическая «CE/СЕ».
const CORPUS_RE = /((?:C|С)(?:E|Е)\s?\d{3}[MМ]?)[\s-]+([A-ZА-Я]{1,2}\d{1,2}(?:\.\d(?!\d))?)(?=[.\s]|$)/i;
// Запасной ключ (без `family` с сервера): меньше трёх исполнений под плашку не прятать.
const MIN_GROUP = 3;

// Группа плашки (замечание тендерного специалиста 16.12.2026): у Энергомеры и Пульсара в
// ячейке десятки исполнений одной модели — «CE207 R7…» ×7, «Пульсар 1Т …» ×50, — длинные
// названия мешали найти нужный корпус. Группа — корпус Энергомеры или общая модель
// (`model_code`), внутри — исполнения с интерфейсами.
//
// С 17.12.2026 (замечание Акулова, раздел 227) ключ записи считает сервер (`Product.family`), плашка
// открывает запись «серия + корпус» (`FamilyDrawer`), а не раскрывает список исполнений в ячейке.
function groupKeyOf(p: Product, sharedCodes: Set<string>): string | null {
  if (p.family) return p.family;
  const corpus = CORPUS_RE.exec(p.model_code ?? "") ?? CORPUS_RE.exec(p.model_name);
  if (corpus) return `${corpus[1].toUpperCase().replace(/\s+/g, "")} ${corpus[2].toUpperCase()}`;
  const code = p.model_code?.trim();
  return code && sharedCodes.has(code) ? code : null;
}

type CellEntry = { kind: "one"; product: Product } | { kind: "group"; key: string; products: Product[] };

export function ProductMatrix({
  products,
  siTypes,
  selectedProductId,
  selectedFamily = null,
  onSelect,
  onSelectFamily,
}: {
  products: Product[];
  siTypes: SiType[];
  selectedProductId: string | null;
  selectedFamily?: string | null;
  onSelect: (productId: string) => void;
  /** Запись «серия + корпус»: ключ и все её исполнения в выдаче (не только из этой ячейки). */
  onSelectFamily: (key: string, products: Product[]) => void;
}) {
  const siCodeById = useMemo(() => new Map(siTypes.map((s) => [s.id, s.si_code])), [siTypes]);
  const labels = useMemo(() => distinctDisplayNames(products.map((p) => p.model_name)), [products]);
  const labelOf = (p: Product) => labels.get(p.model_name) ?? p.model_name;
  const byName = (a: Product, b: Product) => labelOf(a).localeCompare(labelOf(b), "ru");
  const sharedCodes = useMemo(() => {
    const counts = new Map<string, number>();
    for (const p of products) {
      const code = p.model_code?.trim();
      if (code) counts.set(code, (counts.get(code) ?? 0) + 1);
    }
    return new Set([...counts].filter(([, n]) => n >= MIN_GROUP).map(([code]) => code));
  }, [products]);

  // ВПУ — одной строкой во всю ширину (замечание 16.12.2026: CE401 стоял трижды — в «Сплит»,
  // «DIN-рейка» и «Щит»): у высоковольтного прибора способ установки по столбцам не выбирают,
  // а повтор читался как три разных модели. Столбцы и их счётчики считаются без ВПУ.
  const { cells, columns, rows, hvProducts } = useMemo(() => {
    const cells = new Map<string, Product[]>();
    const usedColumns = new Set<ColumnKey>();
    const hvColumns = new Set<ColumnKey>();
    const usedRows = new Set<RowKey>();
    const hvProducts: Product[] = [];
    for (const p of products) {
      for (const row of rowsOf(p)) {
        if (row === "hv") {
          hvProducts.push(p);
          columnsOf(p).forEach((col) => hvColumns.add(col));
          continue;
        }
        usedRows.add(row);
        for (const col of columnsOf(p)) {
          usedColumns.add(col);
          const key = `${row}:${col}`;
          (cells.get(key) ?? cells.set(key, []).get(key)!).push(p);
        }
      }
    }
    const shown = usedColumns.size ? usedColumns : hvColumns;
    return {
      cells,
      columns: COLUMNS.filter((c) => shown.has(c.key)),
      rows: ROWS.filter((r) => usedRows.has(r.key)),
      hvProducts,
    };
  }, [products]);

  // Запись на всю серию: у модели нет кода корпуса, а у моделей того же типа СИ он есть
  // («НАРТИС-И100» рядом с «НАРТИС-И100-W112»). Она стоит во всех столбцах своих корпусов,
  // и без пометки читалась как отдельный прибор — «где-то указан корпус, где-то нет»
  // (замечание 12.11.2026).
  const familyIds = useMemo(() => {
    const typesWithBodies = new Set(products.filter((p) => p.si_type_id && hasBodyCode(p)).map((p) => p.si_type_id));
    return new Set(products.filter((p) => p.si_type_id && !hasBodyCode(p) && typesWithBodies.has(p.si_type_id)).map((p) => p.id));
  }, [products]);

  const columnCount = (col: ColumnKey) =>
    new Set(rows.flatMap((r) => (cells.get(`${r.key}:${col}`) ?? []).map((p) => p.id))).size;

  // `wrap` — исполнение внутри группы: отличие (код модуля связи) стоит в конце обозначения,
  // и обрезанное «849.2.OG.QUVLF GS0…» ничем не отличалось от соседнего.
  const renderChip = (p: Product, label: string = labelOf(p), wrap = false) => {
    const discontinued = p.status === "discontinued";
    const siCode = p.si_type_id ? siCodeById.get(p.si_type_id) ?? null : null;
    const needsReview = p.review_status === "needs_review";
    const origin = [
      p.model_name.trim() !== label ? p.model_name : null,
      p.execution ? `Исполнение: ${p.execution}` : null,
      p.data_source === "fgis" ? `Заведена из реестра ФГИС${p.registry_modification ? `: ${p.registry_modification}` : ""}` : null,
      // Раздел 230: база из выписки ГИСП — модели под годную запись в каталоге не было.
      p.data_source === "gisp" && !needsReview
        ? "Заведена из выписки ГИСП (ПП 719): модели под эту запись в каталоге не было"
        : null,
      familyIds.has(p.id) ? "Запись на всю серию, без кода корпуса: показана во всех столбцах, где у серии есть корпус" : null,
      needsReview ? `Проверить: ${p.review_reason ?? "нужна проверка"}` : null,
    ]
      .filter(Boolean)
      .join("\n");
    return (
      <Tooltip key={p.id} content={origin} className="w-full">
        <button
          onClick={() => onSelect(p.id)}
          className={`flex w-full items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-xs transition-colors ${
            p.id === selectedProductId
              ? "border-indigo-500/40 bg-indigo-500/10"
              : "border-white/[0.08] hover:border-white/15 hover:bg-white/[0.04]"
          }`}
        >
          <span className="min-w-0 flex-1">
            <span className={`block ${wrap ? "break-words" : "truncate"} ${discontinued ? "text-zinc-500" : "text-zinc-200"}`}>
              {label}
            </span>
            {/* Регистрационный номер в Госреестре СИ; «без кода СИ» — пометка, а не пустое
                место (вопрос тестировщика 18.09.2026). */}
            <span className="block font-mono text-[10px] text-zinc-500">
              {siCode ?? "без кода СИ"}
              {familyIds.has(p.id) && <span className="font-sans"> · вся серия</span>}
              {p.pp719 && <span className="font-sans text-emerald-400/80"> · ПП 719</span>}
            </span>
          </span>
          {needsReview && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-amber-400" aria-label="нужно проверить" />}
        </button>
      </Tooltip>
    );
  };

  const entriesOf = (items: Product[]): CellEntry[] => {
    const groups = new Map<string, Product[]>();
    const entries: CellEntry[] = [];
    for (const p of [...items].sort(byName)) {
      const key = groupKeyOf(p, sharedCodes);
      if (key) (groups.get(key) ?? groups.set(key, []).get(key)!).push(p);
      else entries.push({ kind: "one", product: p });
    }
    for (const [key, members] of groups) {
      if (members.length >= (members[0].family ? 2 : MIN_GROUP)) entries.push({ kind: "group", key, products: members });
      else members.forEach((product) => entries.push({ kind: "one", product }));
    }
    const nameOf = (e: CellEntry) => (e.kind === "one" ? labelOf(e.product) : e.key);
    return entries.sort((a, b) => nameOf(a).localeCompare(nameOf(b), "ru"));
  };

  // Все исполнения записи в выдаче: «CE207 R7» стоит и в «DIN-рейке», и в «Щите», а среди снятых —
  // свои; запись показывает их вместе.
  const familyMembers = useMemo(() => {
    const byKey = new Map<string, Product[]>();
    for (const p of products) {
      const key = groupKeyOf(p, sharedCodes);
      if (key) (byKey.get(key) ?? byKey.set(key, []).get(key)!).push(p);
    }
    return byKey;
  }, [products, sharedCodes]);

  const renderGroup = (key: string, members: Product[]) => {
    const all = familyMembers.get(key) ?? members;
    const codes = [...new Set(all.map((p) => (p.si_type_id ? siCodeById.get(p.si_type_id) : null)).filter(Boolean))];
    const compliant = all.filter((p) => p.pp719).length;
    const selected = selectedFamily === key || all.some((p) => p.id === selectedProductId);
    return (
      <button
        key={`group:${key}`}
        onClick={() => onSelectFamily(key, all)}
        className={`flex w-full items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-xs transition-colors ${
          selected ? "border-indigo-500/40 bg-indigo-500/10" : "border-white/[0.08] hover:border-white/15 hover:bg-white/[0.04]"
        }`}
        title={`Запись ${key}: ${all.length} исп. — общее и отличия исполнений`}
      >
        <Layers size={13} className="shrink-0 text-zinc-500" />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-zinc-200">
            {key} <span className="text-zinc-500">· {all.length} исп.</span>
          </span>
          <span className="block truncate font-mono text-[10px] text-zinc-500">
            {codes.length ? codes.join(", ") : "без кода СИ"}
            {compliant > 0 && (
              <span className="font-sans text-emerald-400/80">
                {" "}
                · ПП 719: {compliant}/{all.length}
              </span>
            )}
          </span>
        </span>
        {all.some((p) => p.review_status === "needs_review") && (
          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-amber-400" aria-label="нужно проверить" />
        )}
      </button>
    );
  };

  const renderEntries = (items: Product[]) =>
    entriesOf(items).map((e) => (e.kind === "one" ? renderChip(e.product) : renderGroup(e.key, e.products)));

  const renderList = (items: Product[]) => {
    const active = items.filter((p) => p.status !== "discontinued");
    const discontinued = items.filter((p) => p.status === "discontinued");
    if (!items.length) return <span className="text-[11px] text-zinc-600">—</span>;
    return (
      <div className="flex flex-col gap-1.5">
        {renderEntries(active)}
        {discontinued.length > 0 && (
          <>
            <div className="mt-2 text-[11px] text-zinc-600">Сняты с производства · {discontinued.length}</div>
            {renderEntries(discontinued)}
          </>
        )}
      </div>
    );
  };

  const renderCell = (row: RowKey, col: ColumnKey) => renderList(cells.get(`${row}:${col}`) ?? []);

  return (
    <div className="overflow-x-auto">
      <div
        className="grid"
        style={{ gridTemplateColumns: `9rem repeat(${columns.length}, minmax(12rem, 1fr))` }}
      >
        <div className="flex items-end border-b border-white/[0.08] px-3 py-2">
          <Tooltip
            content={
              "Исполнение выведено из характеристик «Количество фаз», «Тип монтажа», «Тип корпуса» и обозначения модели; " +
              "универсальный корпус (DIN-рейка + винты) показан в обоих столбцах.\n" +
              "Включение — по напряжению и токам: 230 В и 60–100 А — прямое, 230 В и 10 А — полукосвенное, " +
              "57,7 В — косвенное, 6–10 кВ — ВПУ."
            }
          >
            <Info size={13} className="text-zinc-600 hover:text-zinc-300" aria-label="Как разложены модели" />
          </Tooltip>
        </div>
        {columns.map((c) => (
          <div key={c.key} className="border-b border-l border-white/[0.08] px-3 py-2">
            <Tooltip content={c.hint}>
              <span className="text-xs font-medium text-zinc-200">
                {c.label} <span className="font-normal tabular-nums text-zinc-500">{columnCount(c.key)}</span>
              </span>
            </Tooltip>
          </div>
        ))}
        {rows.map((r) => (
          <div key={r.key} className="contents">
            <div className="border-b border-white/[0.06] px-3 py-3 text-xs text-zinc-400">{r.label}</div>
            {columns.map((c) => (
              <div key={c.key} className="border-b border-l border-white/[0.06] px-3 py-3 align-top">
                {renderCell(r.key, c.key)}
              </div>
            ))}
          </div>
        ))}
        {hvProducts.length > 0 && (
          <div className="contents">
            <div className="border-b border-white/[0.06] px-3 py-3 text-xs text-zinc-400">
              <Tooltip content="Высоковольтные приборы учёта показаны один раз: способ установки у них по столбцам не выбирают">
                <span>Высоковольтные (ВПУ)</span>
              </Tooltip>
            </div>
            <div
              className="border-b border-l border-white/[0.06] px-3 py-3"
              style={{ gridColumn: `span ${Math.max(columns.length, 1)}` }}
            >
              <div className="max-w-[24rem]">{renderList(hvProducts)}</div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
