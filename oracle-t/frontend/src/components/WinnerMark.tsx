import { Trophy } from "lucide-react";

import type { Tender } from "../api/types";
import { formatDate, formatPrice } from "../utils/format";

/** Победитель завершённой закупки (раздел «Завершённые», 01.12.2026): кто получил договор, по
 * какой цене и откуда это известно. Наша победа (ИНН из «Моей компании») — зелёным. Без
 * известного победителя метки нет: «не нашли» — не то же самое, что «никто не победил». */
export function WinnerMark({
  tender,
  compact = false,
}: {
  tender: Pick<Tender, "winner" | "currency">;
  /** Одна строка без цены — для узких мест (таблица, двухпанельный список). */
  compact?: boolean;
}) {
  const winner = tender.winner;
  if (!winner?.name) return null;

  const price = formatPrice(winner.price, tender.currency);
  const when = formatDate(winner.concluded_on);
  const title = [
    `Победитель: ${winner.name}`,
    winner.inn && `ИНН ${winner.inn}`,
    price && `цена ${price}`,
    winner.source_label && `источник — ${winner.source_label}${when ? ` от ${when}` : ""}`,
    winner.contract_number && `договор № ${winner.contract_number}`,
    winner.is_ours && "это мы",
  ]
    .filter(Boolean)
    .join(" · ");
  const tone = winner.is_ours
    ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
    : "border-amber-500/25 bg-amber-500/[0.07] text-amber-200";

  return (
    <span
      className={`inline-flex min-w-0 max-w-full items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] leading-none ${tone}`}
      title={title}
    >
      <Trophy size={11} className="shrink-0" />
      <span className="truncate">{winner.is_ours ? `Мы победили · ${winner.name}` : winner.name}</span>
      {!compact && price && <span className="shrink-0 tabular-nums opacity-75">· {price}</span>}
      {winner.source === "protocol" && <span className="shrink-0 opacity-60">· по протоколу</span>}
    </span>
  );
}
