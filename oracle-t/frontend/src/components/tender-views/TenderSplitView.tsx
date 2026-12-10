import type { ReactNode } from "react";
import { Clock, Sparkles, Star } from "lucide-react";

import type { Tender } from "../../api/types";
import { DecisionMark } from "../DecisionMark";
import { FoundInSources } from "../FoundInSources";
import { RelevanceMark } from "../RelevanceMark";
import { WinnerMark } from "../WinnerMark";
import { useUnseenEvents } from "../../hooks/useUnseenEvents";
import { newEventsDot } from "../tender-detail/TenderEventsJournal";
import { TenderDetailPanel } from "../TenderDetailPanel";
import { TagRow } from "../tags/TagChip";
import { ScoreBadge } from "../ui/ScoreBadge";
import { Skeleton } from "../board/Skeleton";
import {
  daysLeft,
  formatPrice,
  percentValue,
  stageLabel,
} from "../../utils/format";

/**
 * Двухпанельный режим (раздел 5.6 ТЗ, решение 03.09.2026) — основной вид приложения.
 *
 * Слева узкий список закупок, справа карточка выбранной: работа тендерного отдела — это
 * перебор десятков закупок подряд, и открывать-закрывать модалку на каждую значит терять
 * место в списке при каждом возврате. Остальные режимы (Kanban, таблица, таймплан) никуда
 * не делись — переключатель тот же.
 */

function SplitListItem({
  tender,
  isActive,
  onSelect,
  newEvents = 0,
}: {
  tender: Tender;
  isActive: boolean;
  onSelect: () => void;
  /** Изменения закупки, которых пользователь ещё не видел — зелёная точка. */
  newEvents?: number;
}) {
  const left = daysLeft(tender.application_end);
  const price = formatPrice(tender.price, tender.currency);
  const score = percentValue(tender.ai_score);

  // Строка списка упрощена 28.09.2026: без плашки этапа «Новая» (её получает каждая
  // собранная закупка — это не информация) и крупной метки «Наша тематика». Список — это
  // оглавление; всё подробное живёт в карточке справа.
  // Редизайн 23.10.2026: строка стала карточкой с тонкой кромкой (`.tender-card`), а мелочь
  // ушла в одну строку значков — метка «Релевантный · автор» занимала целую строку и
  // смешивалась с заказчиком. Автор и дата — в подсказке значка.
  const hasPrice = price && Number(tender.price) > 0;
  const showStage =
    tender.stage !== "ai_selected" && tender.stage !== "under_review" && tender.stage !== "rejected";
  return (
    <button
      onClick={onSelect}
      aria-current={isActive}
      className="tender-card group w-full rounded-2xl px-3 py-2.5 text-left active:scale-[0.99]"
    >
      <div className="flex items-start gap-2.5">
        <DecisionMark decision={tender.ai_decision} size="sm" className="mt-px" />
        <span
          className={`line-clamp-2 min-w-0 flex-1 text-[13px] font-medium leading-snug transition-colors ${
            isActive ? "text-white" : "text-zinc-200 group-hover:text-white"
          }`}
        >
          {tender.is_bookmarked && (
            <Star
              size={11}
              fill="currentColor"
              className="mr-1 inline -translate-y-px text-amber-400"
              aria-label="В избранном"
            />
          )}
          {newEvents > 0 && (
            <span
              title={`Новых изменений по закупке: ${newEvents} — см. «Журнал событий»`}
              className="mr-1.5 inline-flex -translate-y-px align-middle"
            >
              {newEventsDot}
            </span>
          )}
          {tender.title}
        </span>
        {/* «—» означает «не считалась», а не ноль. */}
        <ScoreBadge score={score} />
      </div>

      {tender.customer_name && (
        <div className="mt-1 truncate pl-[30px] text-[11px] text-zinc-500" title={tender.customer_name}>
          {tender.customer_name}
        </div>
      )}

      <div className="mt-2 flex items-center gap-2 pl-[30px] text-[11px] text-zinc-500">
        {hasPrice && <span className="font-medium tabular-nums text-zinc-300">{price}</span>}
        {left !== null && (
          <span
            className={`flex items-center gap-1 ${
              left >= 0 && left <= 5 ? "text-red-400" : left < 0 ? "text-zinc-600" : ""
            }`}
          >
            <Clock size={11} />
            {left >= 0 ? `${left} дн.` : "срок истёк"}
          </span>
        )}
        {showStage && <span className="truncate text-zinc-400">{stageLabel(tender.stage)}</span>}
        <span className="ml-auto flex shrink-0 items-center gap-1.5">
          <RelevanceMark tender={tender} compact />
          {/* «Наша тематика» — значком: модель признала предмет профильным. Это не
              рекомендация участвовать — за неё отвечает знак решения слева от названия. */}
          {tender.ai_relevant === true && (
            <span
              className="text-indigo-400"
              title={
                tender.ai_relevance_reason
                  ? `Наша тематика: ${tender.ai_relevance_reason}`
                  : "Наша тематика — модель признала предмет закупки профильным"
              }
            >
              <Sparkles size={12} />
            </span>
          )}
        </span>
      </div>

      {tender.winner?.name && (
        <div className="mt-1.5 flex pl-[30px]">
          <WinnerMark tender={tender} />
        </div>
      )}

      {/* Канал «Все»: откуда закупка — ЕИС, Госплан, Тендерплан, площадка. */}
      <FoundInSources tender={tender} className="mt-1.5 pl-[30px]" />

      {tender.tags.length > 0 && (
        <div className="mt-1.5 pl-[30px]">
          <TagRow tags={tender.tags} max={2} />
        </div>
      )}
    </button>
  );
}

/** Заглушка строки списка той же формы и высоты, что `SplitListItem` (Skeleton BoardUI, 10.12.2026). */
function SplitListItemSkeleton({ index }: { index: number }) {
  return (
    <div aria-hidden className="tender-card w-full rounded-2xl px-3 py-2.5">
      <div className="flex items-start gap-2.5">
        <Skeleton shape="circle" className="mt-px size-5 shrink-0" />
        <div className="flex min-w-0 flex-1 flex-col gap-1.5 pt-0.5">
          <Skeleton shape="text" className="h-3 w-full" />
          <Skeleton shape="text" className={`h-3 ${index % 2 ? "w-2/3" : "w-4/5"}`} />
        </div>
      </div>
      <Skeleton shape="text" className="ml-[30px] mt-2 h-2.5 w-1/2" />
      <div className="mt-2.5 flex items-center gap-2 pl-[30px]">
        <Skeleton shape="text" className="h-2.5 w-16" />
        <Skeleton shape="text" className="h-2.5 w-10" />
        <Skeleton shape="text" className="ml-auto h-2.5 w-8" />
      </div>
    </div>
  );
}

/** Заглушка карточки закупки справа — пока не пришла первая выдача. */
export function TenderDetailSkeleton() {
  return (
    <div aria-busy className="flex h-full flex-col gap-5 p-6">
      <div className="flex flex-col gap-2">
        <Skeleton shape="text" className="h-5 w-3/4" />
        <Skeleton shape="text" className="h-5 w-1/2" />
        <Skeleton shape="text" className="mt-1 h-3 w-1/3" />
      </div>
      <div className="flex gap-2">
        {[20, 24, 16, 20, 18].map((w, i) => (
          <Skeleton key={i} className="h-8 rounded-lg" style={{ width: `${w * 4}px` }} />
        ))}
      </div>
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-16" />
        ))}
      </div>
      <div className="flex flex-col gap-2.5">
        {["w-full", "w-11/12", "w-4/5", "w-full", "w-2/3"].map((w, i) => (
          <Skeleton key={i} shape="text" className={`h-3.5 ${w}`} />
        ))}
      </div>
    </div>
  );
}

export function TenderSplitView({
  tenders,
  selected,
  onSelect,
  onChanged,
  footer,
  loading = false,
}: {
  /** Выдача перечитывается (фильтры, страница): список — заглушками, а карточка справа остаётся
   * на месте. Раньше на время загрузки снималась вся страница, и открытая карточка грузилась
   * заново при каждом переходе по страницам. */
  loading?: boolean;
  tenders: Tender[];
  selected: Tender | null;
  onSelect: (tender: Tender) => void;
  onChanged?: (tender: Tender) => void;
  /** Пагинация — под списком, а не под обеими панелями: она листает именно список, а
   * отдельная полоса на всю ширину отнимала высоту у карточки. */
  footer?: ReactNode;
}) {
  // Высота берётся у родителя (`flex-1` страницы), а не считается как `100vh - 320px`:
  // подобранная константа ломалась от любой правки шапки или фильтров — панель то выпирала
  // за экран, то оставляла под собой пустую полосу.
  const unseen = useUnseenEvents();
  return (
    <div className="flex min-h-0 flex-1 gap-3">
      <div className="flex w-[300px] shrink-0 flex-col">
        <div className="min-h-0 flex-1 overflow-y-auto pr-1">
          {/* Поля вокруг — чтобы тень приподнятой карточки не обрезалась краем прокрутки. */}
          <div className="flex flex-col gap-1.5 p-1" aria-busy={loading || undefined}>
            {loading && Array.from({ length: 8 }, (_, index) => <SplitListItemSkeleton key={index} index={index} />)}
            {!loading && tenders.map((tender) => (
              <SplitListItem
                key={tender.id}
                tender={tender}
                isActive={selected?.id === tender.id}
                onSelect={() => onSelect(tender)}
                newEvents={unseen[tender.id] ?? 0}
              />
            ))}
          </div>
        </div>
        {!(loading && tenders.length === 0) && footer}
      </div>

      <div className="surface min-w-0 flex-1 overflow-hidden rounded-[22px]">
        {selected ? (
          <TenderDetailPanel key={selected.id} tender={selected} onChanged={onChanged} />
        ) : loading ? (
          <TenderDetailSkeleton />
        ) : (
          <div className="flex h-full items-center justify-center px-6 text-center text-sm text-zinc-600">
            Выберите закупку в списке слева
          </div>
        )}
      </div>
    </div>
  );
}
