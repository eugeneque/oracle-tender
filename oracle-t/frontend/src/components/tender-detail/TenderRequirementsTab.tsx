import type { Requirement, RequirementKind, TenderPosition } from "../../api/types";
import { SkeletonList } from "../board/Skeleton";

/** Вид требования (18.09.2026) — заголовки разделов вкладки. Порядок — по тому, что
 * тендерщик читает первым: требования к товару идут в матрицу соответствия, остальное —
 * к работам, участнику и условиям поставки — проверяется вручную. */
const KIND_SECTIONS: { kind: RequirementKind; title: string; hint: string }[] = [
  { kind: "product", title: "К товару", hint: "сопоставляются с каталогом на вкладке «Конкуренция»" },
  { kind: "service", title: "К работам и услугам", hint: "проверяются вручную" },
  { kind: "participant", title: "К участнику", hint: "проверяются вручную" },
  { kind: "supply", title: "Условия поставки", hint: "проверяются вручную" },
];

/** Значок параметра файла «Параметры для ПУ» — по нему требование сопоставляется с
 * правилами тендерного отдела. */
export function ParameterChip({ requirement }: { requirement: Pick<Requirement, "parameter_no" | "parameter_name"> }) {
  if (!requirement.parameter_no) return null;
  return (
    <span
      className="shrink-0 rounded-md bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-indigo-300"
      title={`Параметр ${requirement.parameter_no} файла «Параметры для ПУ»: ${requirement.parameter_name ?? ""}`}
    >
      П{requirement.parameter_no}
    </span>
  );
}

const POSITION_NUMBER = /^\s*(?:поз[а-яё]*\.?\s*)?№?\s*(\d+)[.)]?\s*/i;

/** Позиция спецификации по частям: номер («2») и наименование («Трёхфазный ПУ»). */
function splitPosition(position: string): { number: string | null; name: string } {
  const match = position.match(POSITION_NUMBER);
  if (!match) return { number: null, name: position.trim() };
  return { number: match[1], name: position.slice(match[0].length).trim() };
}

/** Значок позиции спецификации (15.10.2026): в закупке из нескольких позиций требование
 * сверяется только с приборами своей позиции, и человеку надо видеть, к какой оно относится.
 * С наименованием позиции (замечание 22.10.2026): «Поз. 2» без него не объясняло, к какому
 * прибору относится «Класс точности: 0.5S». */
export function PositionChip({
  requirement,
  compact = false,
}: {
  requirement: Pick<Requirement, "position">;
  /** Узкая колонка матрицы — наименование обрезается раньше, полностью оно в подсказке. */
  compact?: boolean;
}) {
  if (!requirement.position) return null;
  const { number, name } = splitPosition(requirement.position);
  return (
    <span
      className={`${compact ? "max-w-[10rem]" : "max-w-[16rem]"} shrink-0 truncate rounded-md bg-zinc-500/10 px-1.5 py-0.5 text-[10px] font-medium text-zinc-400`}
      title={`Требование относится к позиции спецификации: ${requirement.position}`}
    >
      {number ? `Поз. ${number}${name ? ` · ${name}` : ""}` : name}
    </span>
  );
}

/** Перечень позиций над требованиями — только когда их несколько: читатель видит, что
 * требование без значка общее для всех позиций, а со значком — только для своей. */
function PositionsLegend({ requirements }: { requirements: Requirement[] }) {
  const positions = [...new Set(requirements.map((item) => item.position).filter((item): item is string => !!item))];
  if (positions.length < 2) return null;
  return (
    <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] px-4 py-2.5 text-xs text-zinc-400">
      <div className="mb-1 font-medium text-zinc-300">Позиции спецификации</div>
      <ul className="space-y-0.5">
        {positions.map((position) => {
          const { number, name } = splitPosition(position);
          return (
            <li key={position}>
              {number ? <span className="tabular-nums text-zinc-300">Поз. {number}</span> : null}
              {number && name ? " — " : null}
              {name}
            </li>
          );
        })}
      </ul>
      <div className="mt-1 text-zinc-500">Требование без значка позиции относится ко всем позициям.</div>
    </div>
  );
}

function formatQuantity(position: TenderPosition): string {
  if (position.quantity === null || position.quantity === undefined) return position.quantity_text ?? "—";
  const value = Number(position.quantity);
  return Number.isFinite(value) ? value.toLocaleString("ru-RU", { maximumFractionDigits: 3 }) : String(position.quantity);
}

/** Итог количества по единицам измерения: «1 200 шт.», «15 компл.». Складываются только
 * числовые количества и только в одной единице — «шт.» с «компл.» не суммируются. Позиции
 * «по заявкам» в итог не входят, их число отдаётся отдельно (`textual`). */
function quantityTotals(positions: TenderPosition[]): {
  totals: { unit: string; value: number }[];
  textual: number;
} {
  const byUnit = new Map<string, { unit: string; value: number }>();
  let textual = 0;
  for (const position of positions) {
    const value = position.quantity === null || position.quantity === undefined ? NaN : Number(position.quantity);
    if (!Number.isFinite(value)) {
      if (position.quantity_text) textual += 1;
      continue;
    }
    const unit = (position.unit ?? "").trim() || "ед.";
    const key = unit.toLowerCase().replace(/\.$/, "");
    const entry = byUnit.get(key) ?? { unit, value: 0 };
    entry.value += value;
    byUnit.set(key, entry);
  }
  return { totals: [...byUnit.values()].sort((a, b) => b.value - a.value), textual };
}

function formatTotal({ unit, value }: { unit: string; value: number }): string {
  return `${value.toLocaleString("ru-RU", { maximumFractionDigits: 3 })} ${unit}`;
}

/** Сводка «Что закупается» на вкладке «Основное» (24.10.2026). Замечание тендерного отдела:
 * «анализ не сообщает, сколько приборов нужно» — таблица позиций была, но на вкладке
 * «Требования», куда при решении об участии заглядывают не первым делом. Здесь — итог
 * количества и первые позиции; полная таблица — по ссылке. */
export function PositionsSummary({
  positions,
  analyzed,
  onShowAll,
}: {
  positions: TenderPosition[] | null;
  /** Документация уже разбиралась — тогда пустой перечень значит «не нашли», а не «не искали». */
  analyzed: boolean;
  onShowAll: () => void;
}) {
  if (positions === null) return null;
  if (positions.length === 0) {
    if (!analyzed) return null;
    return (
      <div className="rounded-xl border border-dashed border-white/10 px-4 py-3 text-xs text-zinc-500">
        <span className="text-zinc-400">Количество приборов не найдено.</span> В документации не нашлась
        таблица спецификации, или закупку разбирали до 23.10.2026 — запустите «Разобрать закупку» заново.
      </div>
    );
  }
  const { totals, textual } = quantityTotals(positions);
  const shown = positions.slice(0, 5);
  return (
    <section className="rounded-xl border border-white/[0.08] bg-white/[0.02] px-4 py-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="text-[13px] font-semibold text-zinc-200">Что закупается</h3>
        {totals.length > 0 && (
          <span className="text-lg font-semibold tabular-nums text-zinc-100">
            {totals.map(formatTotal).join(" · ")}
          </span>
        )}
        <span className="text-xs text-zinc-500">
          {positions.length} {positions.length % 10 === 1 && positions.length % 100 !== 11 ? "позиция" : [2, 3, 4].includes(positions.length % 10) && ![12, 13, 14].includes(positions.length % 100) ? "позиции" : "позиций"}
          {textual > 0 && ` · ${textual} без числа (по заявкам)`}
        </span>
      </div>
      <ul className="mt-2 space-y-1 text-sm">
        {shown.map((position) => (
          <li key={position.id} className="flex gap-3">
            <span className="min-w-0 flex-1 truncate text-zinc-300" title={position.name}>
              {position.position_no ? <span className="tabular-nums text-zinc-500">{position.position_no}. </span> : null}
              {position.name}
            </span>
            <span className="shrink-0 tabular-nums text-zinc-100">
              {formatQuantity(position)}
              {position.unit && position.quantity !== null ? <span className="text-zinc-500"> {position.unit}</span> : null}
            </span>
          </li>
        ))}
      </ul>
      <button
        type="button"
        onClick={onShowAll}
        className="mt-2 text-xs font-medium text-indigo-300 hover:text-indigo-200"
      >
        {positions.length > shown.length ? `Все позиции (${positions.length}) →` : "Таблица позиций →"}
      </button>
    </section>
  );
}

/** Позиции не найдены, а требования есть — значит документация разобрана, и пустота
 * таблицы что-то значит. Раньше таблица просто не показывалась, и тендерщики решали, что
 * количества система не извлекает вовсе (24.10.2026). */
function PositionsMissing() {
  return (
    <div className="rounded-xl border border-dashed border-white/10 px-4 py-3 text-xs text-zinc-500">
      <span className="text-zinc-400">Позиции закупки и количество не найдены.</span> В документации не нашлась
      таблица спецификации, или закупку разбирали до 23.10.2026 — запустите «Разобрать закупку» заново.
    </div>
  );
}

/** Позиции закупки (23.10.2026) — таблица спецификации заказчика: что и сколько закупается.
 * Тендерный отдел смотрит её первой; она же уходит в Bitrix24 строками позиций. Колонка лота —
 * только когда лотов несколько. */
function PositionsTable({ positions }: { positions: TenderPosition[] }) {
  if (positions.length === 0) return null;
  const lots = new Set(positions.map((item) => item.lot_number));
  const { totals } = quantityTotals(positions);
  return (
    <section>
      <div className="mb-2 flex items-baseline gap-2 px-1">
        <h3 className="text-[13px] font-semibold text-zinc-200">Позиции закупки</h3>
        <span className="text-xs tabular-nums text-zinc-500">{positions.length}</span>
        <span className="text-xs text-zinc-600">— таблица заказчика из документации</span>
      </div>
      <div className="overflow-x-auto rounded-xl border border-white/[0.08] bg-white/[0.02]">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-white/[0.08] text-left text-[11px] uppercase tracking-wide text-zinc-500">
              <th className="w-12 px-4 py-2 font-medium">№</th>
              {lots.size > 1 && <th className="w-14 px-2 py-2 font-medium">Лот</th>}
              <th className="px-2 py-2 font-medium">Наименование</th>
              <th className="w-20 px-2 py-2 font-medium">Ед. изм.</th>
              <th className="w-28 px-4 py-2 text-right font-medium">Количество</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/[0.05]">
            {positions.map((position) => (
              <tr
                key={position.id}
                className="align-top transition-colors hover:bg-white/[0.03]"
                title={position.quote ? `${position.document_name ? `${position.document_name}: ` : ""}${position.quote}` : undefined}
              >
                <td className="px-4 py-2 tabular-nums text-zinc-500">{position.position_no ?? "—"}</td>
                {lots.size > 1 && <td className="px-2 py-2 tabular-nums text-zinc-500">{position.lot_number}</td>}
                <td className="px-2 py-2 leading-relaxed text-zinc-200">{position.name}</td>
                <td className="px-2 py-2 text-zinc-400">{position.unit ?? "—"}</td>
                <td className="px-4 py-2 text-right tabular-nums text-zinc-200">{formatQuantity(position)}</td>
              </tr>
            ))}
          </tbody>
          {totals.length > 0 && positions.length > 1 && (
            <tfoot>
              <tr className="border-t border-white/[0.08]">
                <td colSpan={lots.size > 1 ? 3 : 2} className="px-4 py-2 text-xs font-medium text-zinc-400">
                  Итого
                </td>
                <td colSpan={2} className="px-4 py-2 text-right font-semibold tabular-nums text-zinc-100">
                  {totals.map(formatTotal).join(" · ")}
                </td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>
    </section>
  );
}

/** Итог последнего запуска анализа. `null` — сведений нет (ещё грузятся). */
export type AnalysisState = {
  /** Анализ хотя бы раз выполнялся до конца. */
  ran: boolean;
  /** Что он сообщил — например, «требований сохранено: 0; неразобранных фрагментов: 12». */
  message: string | null;
  /** Документов, из которых удалось извлечь текст. Ноль объясняет пустоту сам по себе. */
  documentsWithText: number | null;
};


/** Пустая вкладка должна называть причину, а не советовать нажать кнопку, которая только что
 * отработала вхолостую. Причин ровно три, и они требуют разных действий от человека:
 * анализ не запускали; документы не разобраны (значит дело в них, а не в анализе); анализ
 * отработал и требований к товару в документации не нашёл — так бывает у закупок на работы,
 * где техническое задание не опубликовано. */
function EmptyRequirements({ analysis }: { analysis: AnalysisState | null }) {
  const shell =
    "rounded-xl border border-dashed border-white/10 p-6 text-center text-sm text-zinc-500";

  // Сведения о документах приходят отдельным запросом, и он небыстрый: у закупки без
  // документов сервер сначала пробует запасной путь через ЕИС, а когда тот сбрасывает
  // соединение — ждёт все повторы. Пока ответа нет, `documentsWithText === null`, и
  // выбирать между «не из чего извлекать» и «документы разобраны» нельзя: второе
  // утверждение через полминуты окажется ложью.
  if (analysis === null || (analysis.ran && analysis.documentsWithText === null)) {
    return <SkeletonList rows={6} />;
  }

  if (!analysis.ran) {
    return (
      <div className={shell}>
        Требования ещё не извлечены. Запустите «Разобрать закупку».
      </div>
    );
  }

  if (analysis.documentsWithText === 0) {
    return (
      <div className={shell}>
        <p className="text-zinc-400">Извлекать требования не из чего.</p>
        <p className="mt-2">
          Анализ выполнен, но ни из одного документа закупки не удалось получить текст —
          посмотрите вкладку «Документы»: файлы могли не скачаться, быть сканами без
          текстового слоя или лежать в формате, который система не разбирает.
        </p>
        {analysis.message && <p className="mt-2 text-xs text-zinc-600">{analysis.message}</p>}
      </div>
    );
  }

  return (
    <div className={shell}>
      <p className="text-zinc-400">Анализ выполнен, но требований в документации нет.</p>
      <p className="mt-2">
        Документы разобраны, и ни одного проверяемого требования — к товару, к работам или к
        участнику — в них не нашлось. Так бывает, когда техническое задание публикуют
        отдельным приложением или не публикуют вовсе. Проверьте по вкладке «Документы», есть
        ли среди файлов техническое задание; если оно там есть, запустите разбор ещё раз.
      </p>
      {analysis.message && <p className="mt-2 text-xs text-zinc-600">{analysis.message}</p>}
    </div>
  );
}

/** Требования одного вида, разложенные по группам характеристик. Без группы — в конце:
 * это обычно общие формулировки («товар новый», «гарантия»), их читают последними. */
function groupByCategory(items: Requirement[]): { category: string | null; items: Requirement[] }[] {
  const groups = new Map<string | null, Requirement[]>();
  for (const item of items) {
    const key = item.category?.trim() || null;
    (groups.get(key) ?? groups.set(key, []).get(key)!).push(item);
  }
  return [...groups.entries()]
    .sort(([a], [b]) => (a === null ? 1 : b === null ? -1 : 0))
    .map(([category, list]) => ({ category, items: list }));
}

function RequirementRow({ requirement, index }: { requirement: Requirement; index: number }) {
  return (
    <li
      className="flex gap-3 px-4 py-2.5 transition-colors hover:bg-white/[0.03]"
      // Нормализованная формулировка — то, с чем сравнивается каталог. Нужна, когда вердикт в
      // «Конкуренции» кажется странным, — поэтому в подсказке, а не отдельной строкой: под
      // каждым требованием она почти дословно повторяла текст и удваивала длину списка.
      title={
        requirement.normalized_text && requirement.normalized_text !== requirement.text
          ? `Для сравнения с каталогом: ${requirement.normalized_text}`
          : undefined
      }
    >
      <span className="w-6 shrink-0 pt-0.5 text-right text-[11px] tabular-nums text-zinc-600">{index}</span>
      <p className="min-w-0 flex-1 text-sm leading-relaxed text-zinc-200">{requirement.text}</p>
      <PositionChip requirement={requirement} />
      <ParameterChip requirement={requirement} />
    </li>
  );
}

/** Вкладка «Требования». Классификация критичности («Критичное», «Важное») из интерфейса
 * убрана (14.10.2026): тендерщики читали её как оценку самой закупки, а не как вес в
 * расчёте процента, и спорили с ней. Вес по-прежнему считается на сервере — для процента
 * победителя, — но наружу не выносится. Вместо цветных бейджей требования разложены по виду
 * и группам характеристик, с нумерацией — по ней удобно сверяться с документацией. */
export function TenderRequirementsTab({
  requirements,
  positions = [],
  analysis,
}: {
  requirements: Requirement[];
  positions?: TenderPosition[];
  analysis: AnalysisState | null;
}) {
  if (requirements.length === 0) {
    return (
      <div className="space-y-5">
        <PositionsTable positions={positions} />
        <EmptyRequirements analysis={analysis} />
      </div>
    );
  }

  const sections = KIND_SECTIONS.map((section) => ({
    ...section,
    items: requirements.filter((item) => item.kind === section.kind),
  })).filter((section) => section.items.length > 0);

  let counter = 0;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <span className="text-sm text-zinc-300">
          <span className="font-semibold tabular-nums text-zinc-100">{requirements.length}</span>{" "}
          {requirements.length % 10 === 1 && requirements.length % 100 !== 11
            ? "требование"
            : [2, 3, 4].includes(requirements.length % 10) && ![12, 13, 14].includes(requirements.length % 100)
              ? "требования"
              : "требований"}{" "}
          из документации
        </span>
        <span className="flex flex-wrap gap-x-3 text-xs text-zinc-500">
          {sections.map((section) => (
            <span key={section.kind}>
              {section.title.toLowerCase()} · <span className="tabular-nums text-zinc-400">{section.items.length}</span>
            </span>
          ))}
        </span>
      </div>

      {positions.length > 0 ? <PositionsTable positions={positions} /> : <PositionsMissing />}

      <PositionsLegend requirements={requirements} />

      {sections.map((section) => (
        <section key={section.kind}>
          <div className="mb-2 flex items-baseline gap-2 px-1">
            <h3 className="text-[13px] font-semibold text-zinc-200">{section.title}</h3>
            <span className="text-xs tabular-nums text-zinc-500">{section.items.length}</span>
            <span className="text-xs text-zinc-600">— {section.hint}</span>
          </div>
          <div className="overflow-hidden rounded-xl border border-white/[0.08] bg-white/[0.02]">
            {groupByCategory(section.items).map((group, groupIndex) => (
              <div key={group.category ?? "—"} className={groupIndex > 0 ? "border-t border-white/[0.08]" : ""}>
                {/* Подзаголовок группы — только когда групп несколько: одна группа на весь
                    раздел ничего не разделяет и только съедает строку. */}
                {(group.category || groupIndex > 0) && (
                  <div className="bg-white/[0.02] px-4 py-1.5 text-[11px] font-medium uppercase tracking-wide text-zinc-500">
                    {group.category ?? "Прочее"}
                  </div>
                )}
                <ul className="divide-y divide-white/[0.05]">
                  {group.items.map((requirement) => {
                    counter += 1;
                    return <RequirementRow key={requirement.id} requirement={requirement} index={counter} />;
                  })}
                </ul>
              </div>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}
