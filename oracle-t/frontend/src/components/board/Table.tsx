import { ChevronLeft, ChevronRight } from "lucide-react";
import type { HTMLAttributes, ReactNode, TdHTMLAttributes, ThHTMLAttributes } from "react";

import { Button } from "./Button";
import { cx } from "./cx";

/**
 * Таблица BoardUI (Table / Data Table): закреплённая шапка, строки 44 px, одна область прокрутки,
 * под таблицей — страницы. Плотность одна на весь раздел: шрифт строк 13 px, шапки 12 px (раздел 163).
 */

/** `relative` — чтобы всё абсолютно позиционированное внутри строк прокручивалось вместе с таблицей (08.12.2026). */
export function TableFrame({ children, className, busy }: { children: ReactNode; className?: string; busy?: boolean }) {
  return (
    <div className={cx("relative overflow-auto rounded-xl border border-white/[0.08] bg-zinc-900/40 transition-opacity", busy && "opacity-60", className)}>
      <table className="w-full border-separate border-spacing-0 text-[13px]">{children}</table>
    </div>
  );
}

export function THead({ children }: { children: ReactNode }) {
  return <thead className="sticky top-0 z-10 bg-zinc-900 text-xs text-zinc-500">{children}</thead>;
}

export function Th({ className, align = "left", ...props }: ThHTMLAttributes<HTMLTableCellElement> & { align?: "left" | "right" | "center" }) {
  return (
    <th
      className={cx(
        "h-9 whitespace-nowrap border-b border-white/[0.08] px-3 font-medium first:pl-4 last:pr-4",
        align === "right" ? "text-right" : align === "center" ? "text-center" : "text-left",
        className,
      )}
      {...props}
    />
  );
}

export function Tr({
  className,
  selected,
  interactive,
  ...props
}: HTMLAttributes<HTMLTableRowElement> & { selected?: boolean; interactive?: boolean }) {
  return (
    <tr
      className={cx(
        "group/row",
        interactive && "cursor-pointer hover:bg-white/[0.03]",
        selected && "bg-indigo-500/[0.07] hover:bg-indigo-500/[0.09]",
        className,
      )}
      {...props}
    />
  );
}

export function Td({ className, align = "left", ...props }: TdHTMLAttributes<HTMLTableCellElement> & { align?: "left" | "right" | "center" }) {
  return (
    <td
      className={cx(
        "h-11 border-b border-white/[0.05] px-3 py-2 align-middle first:pl-4 last:pr-4",
        align === "right" ? "text-right tabular-nums" : align === "center" ? "text-center" : "text-left",
        className,
      )}
      {...props}
    />
  );
}

/** Страницы под таблицей: «1–50 из 7 883» слева, переключение справа. */
export function Pagination({
  page,
  pageSize,
  total,
  onPage,
}: {
  page: number;
  pageSize: number;
  total: number;
  onPage: (page: number) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : page * pageSize + 1;
  const to = Math.min(total, (page + 1) * pageSize);
  const fmt = (n: number) => n.toLocaleString("ru-RU");
  // Номера как в BoardUI: первая, последняя и соседи текущей, пропуски — «…».
  const numbers: (number | "gap")[] = [];
  for (let i = 0; i < pages; i++) {
    if (i === 0 || i === pages - 1 || Math.abs(i - page) <= 1) numbers.push(i);
    else if (numbers[numbers.length - 1] !== "gap") numbers.push("gap");
  }
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 pt-3 text-[13px] text-zinc-500">
      <span className="tabular-nums">
        {fmt(from)}–{fmt(to)} из {fmt(total)}
      </span>
      {pages > 1 && (
        <nav className="flex items-center gap-1" aria-label="Страницы">
          <Button size="sm" variant="ghost" iconOnly icon={ChevronLeft} disabled={page === 0} onClick={() => onPage(page - 1)} aria-label="Предыдущая страница" />
          {numbers.map((n, index) =>
            n === "gap" ? (
              <span key={`gap-${index}`} className="w-6 text-center text-zinc-600">
                …
              </span>
            ) : (
              <button
                key={n}
                type="button"
                onClick={() => onPage(n)}
                aria-current={n === page ? "page" : undefined}
                className={cx(
                  "h-8 min-w-[2rem] rounded-lg px-2 tabular-nums transition-colors",
                  n === page ? "bg-white/[0.08] font-medium text-white" : "text-zinc-400 hover:bg-white/[0.05] hover:text-zinc-200",
                )}
              >
                {n + 1}
              </button>
            ),
          )}
          <Button size="sm" variant="ghost" iconOnly icon={ChevronRight} disabled={page >= pages - 1} onClick={() => onPage(page + 1)} aria-label="Следующая страница" />
        </nav>
      )}
    </div>
  );
}

/**
 * Полоса массовых действий BoardUI: появляется снизу, пока отмечены строки, — действия над выбором не
 * висят в панели постоянно и не сдвигают таблицу.
 */
export function SelectionBar({ count, noun, onClear, children }: { count: number; noun: string; onClear: () => void; children: ReactNode }) {
  if (count === 0) return null;
  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-6 z-40 flex justify-center px-4">
      <div className="pointer-events-auto flex items-center gap-2 rounded-2xl border border-white/10 bg-zinc-800/95 py-2 pl-4 pr-2 shadow-2xl backdrop-blur">
        <span className="whitespace-nowrap text-[13px] text-zinc-200">
          Выбрано {noun}: <span className="font-semibold tabular-nums">{count.toLocaleString("ru-RU")}</span>
        </span>
        <span className="mx-1 h-5 w-px bg-white/10" aria-hidden />
        {children}
        <Button size="sm" variant="ghost" onClick={onClear}>
          Снять выбор
        </Button>
      </div>
    </div>
  );
}
