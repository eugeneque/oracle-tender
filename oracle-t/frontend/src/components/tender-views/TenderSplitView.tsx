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

export function TenderSplitView({
  tenders,
  selected,
  onSelect,
  onChanged,
  footer,
}: {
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
          <div className="flex flex-col gap-1.5 p-1">
            {tenders.map((tender) => (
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
        {footer}
      </div>

      <div className="surface min-w-0 flex-1 overflow-hidden rounded-[22px]">
        {selected ? (
          <TenderDetailPanel key={selected.id} tender={selected} onChanged={onChanged} />
        ) : (
          <div className="flex h-full items-center justify-center px-6 text-center text-sm text-zinc-600">
            Выберите закупку в списке слева
          </div>
        )}
      </div>
    </div>
  );
}
