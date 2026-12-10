import type { ReactNode } from "react";

import { Skeleton, SkeletonText } from "@/components/base/skeleton/skeleton";
import { Td, Tr } from "./Table";
import { cx } from "./cx";

/**
 * Skeleton BoardUI (`src/boardui/components/base/skeleton`, 10.12.2026): пока данные едут, на месте
 * таблицы или карточки стоят заглушки её формы, и по ним проходит одна полоса света (`.bui-skeleton`
 * в index.css). Раньше на этих местах было «Загрузка…» — экран прыгал, когда текст сменялся таблицей.
 *
 * Здесь — только готовые формы под наши таблицы и списки; сами заглушки — исходник BoardUI как есть.
 * Область загрузки помечается `aria-busy`, заглушки скрыты от экранного диктора.
 */
export { Skeleton, SkeletonText };

/** Ширины строк по кругу: одинаковые полосы читаются как рисунок, а не как текст. */
const WIDTHS = ["w-4/5", "w-3/5", "w-11/12", "w-2/3", "w-3/4", "w-1/2", "w-5/6"];
const width = (row: number, column: number) => WIDTHS[(row * 3 + column * 2) % WIDTHS.length];

/**
 * Строки-заглушки внутри `TableFrame` (`<tbody>`): та же высота строки 44 px и те же отступы ячеек,
 * поэтому шапка не дёргается, когда приходят данные. `columns` — сколько колонок; `align` — колонки,
 * прижатые вправо (числа), чтобы заглушка стояла там же, где встанет число.
 */
export function SkeletonTableRows({
  rows = 10,
  columns,
  right = [],
  avatar = false,
}: {
  rows?: number;
  columns: number;
  right?: number[];
  /** Первая колонка — с кружком аватара (пользователи). */
  avatar?: boolean;
}) {
  return (
    <>
      {Array.from({ length: rows }, (_, row) => (
        <Tr key={row} aria-hidden>
          {Array.from({ length: columns }, (_, column) => {
            const isRight = right.includes(column);
            return (
              <Td key={column} align={isRight ? "right" : "left"}>
                <span className={cx("flex items-center gap-2.5", isRight && "justify-end")}>
                  {avatar && column === 0 && <Skeleton shape="circle" className="size-7 shrink-0" />}
                  <Skeleton shape="text" className={cx("h-3", isRight ? "w-12" : width(row, column))} />
                </span>
              </Td>
            );
          })}
        </Tr>
      ))}
    </>
  );
}

/**
 * Список-заглушка для карточек и вкладок без таблицы (документы закупки, требования, журнал):
 * строки в две линии — заголовок и подпись, как у настоящих записей.
 */
export function SkeletonList({ rows = 5, className, dense = false }: { rows?: number; className?: string; dense?: boolean }) {
  return (
    <div aria-busy className={cx("flex flex-col", dense ? "gap-3" : "gap-4", className)}>
      {Array.from({ length: rows }, (_, row) => (
        <div key={row} className="flex flex-col gap-1.5">
          <Skeleton shape="text" className={cx("h-3.5", width(row, 0))} />
          {!dense && <Skeleton shape="text" className={cx("h-2.5", width(row, 3), "max-w-[40%]")} />}
        </div>
      ))}
    </div>
  );
}

/** Строки-плашки (карточки, строки документов) — блоки с радиусом 12 px заданной высоты. */
export function SkeletonBlocks({ rows = 4, className, blockClassName = "h-14" }: { rows?: number; className?: string; blockClassName?: string }) {
  return (
    <div aria-busy className={cx("flex flex-col gap-2", className)}>
      {Array.from({ length: rows }, (_, row) => (
        <Skeleton key={row} className={cx("w-full", blockClassName)} />
      ))}
    </div>
  );
}

/** Область, которая грузится: `aria-busy` для диктора, внутри — заглушки нужной формы. */
export function SkeletonRegion({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div aria-busy className={className}>
      {children}
    </div>
  );
}

/** Ряд карточек-показателей (StatCard) — заглушки той же высоты. */
export function SkeletonStatCards({ count = 4, className }: { count?: number; className?: string }) {
  return (
    <div aria-hidden className={cx("grid grid-cols-2 gap-3 lg:grid-cols-4", className)}>
      {Array.from({ length: count }, (_, index) => (
        <div key={index} className="flex flex-col gap-2.5 rounded-xl border border-white/[0.08] bg-zinc-900/40 p-4">
          <Skeleton shape="text" className={cx("h-3", index % 2 ? "w-2/3" : "w-1/2")} />
          <Skeleton shape="text" className="h-6 w-24" />
          <Skeleton shape="text" className="h-2.5 w-1/3" />
        </div>
      ))}
    </div>
  );
}

/** Таблица целиком (рамка `TableFrame`, шапка и строки) — когда настоящей таблицы ещё нет. */
export function SkeletonTable({ rows = 8, columns = 5, right = [], className }: { rows?: number; columns?: number; right?: number[]; className?: string }) {
  return (
    <div aria-busy className={cx("overflow-hidden rounded-xl border border-white/[0.08] bg-zinc-900/40", className)}>
      <table className="w-full border-separate border-spacing-0 text-[13px]">
        <thead>
          <tr>
            {Array.from({ length: columns }, (_, column) => (
              <th key={column} className="h-9 border-b border-white/[0.08] px-3 first:pl-4 last:pr-4">
                <span className={cx("flex", right.includes(column) && "justify-end")}>
                  <Skeleton shape="text" className="h-2.5 w-16" />
                </span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <SkeletonTableRows rows={rows} columns={columns} right={right} />
        </tbody>
      </table>
    </div>
  );
}

/** Экран отчёта: показатели сверху, таблица под ними. */
export function SkeletonReport({ cards = 4, rows = 8, columns = 5, right = [1, 2, 3] }: { cards?: number; rows?: number; columns?: number; right?: number[] }) {
  return (
    <div aria-busy className="space-y-5">
      {cards > 0 && <SkeletonStatCards count={cards} />}
      <SkeletonTable rows={rows} columns={columns} right={right} />
    </div>
  );
}

/** Страница, чей файл ещё грузится (App.tsx, `lazy`): строка заголовка, показатели, таблица. */
export function PageSkeleton() {
  return (
    <div aria-busy className="flex flex-col gap-5 px-6 pb-6 pt-4">
      <Skeleton shape="text" className="h-5 w-48" />
      <SkeletonReport />
    </div>
  );
}
