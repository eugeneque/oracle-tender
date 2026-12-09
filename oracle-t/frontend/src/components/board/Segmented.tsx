import type { ReactNode } from "react";

import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { cx } from "./cx";

/**
 * Переключатель — `SegmentedControl` BoardUI 1:1 (`src/boardui`, раздел 179): подложка выбранного сегмента
 * переезжает за 200 мс, цвет подписи меняется так же. Для выбора режима или фильтра внутри экрана, не для
 * навигации между экранами (для неё — `Tabs`). Здесь — только наш вид `items` и счётчики у сегментов.
 */

export interface SegmentItem<T extends string> {
  id: T;
  label: ReactNode;
  count?: number | null;
}

export function Segmented<T extends string>({
  value,
  onChange,
  items,
  label,
  size = "md",
  className,
}: {
  value: T;
  onChange: (value: T) => void;
  items: SegmentItem<T>[];
  label: string;
  size?: "sm" | "md";
  className?: string;
}) {
  return (
    <SegmentedControl
      aria-label={label}
      selectedKeys={[value]}
      onSelectionChange={(keys) => {
        const next = [...keys][0];
        if (next !== undefined) onChange(String(next) as T);
      }}
      // Сова: длинный ряд сегментов в узкой панели прокручивается, а не вылезает за край.
      className={cx("max-w-full overflow-x-auto [scrollbar-width:none]", className)}
    >
      {items.map((item) => (
        <SegmentedControlItem
          key={item.id}
          id={item.id}
          className={cx("gap-1.5", size === "sm" && "px-2 py-0.5 !text-caption-1-medium")}
        >
          {item.label}
          {item.count != null && item.count > 0 && (
            <span className="tabular-nums text-caption-2-medium text-text-tertiary">{item.count.toLocaleString("ru-RU")}</span>
          )}
        </SegmentedControlItem>
      ))}
    </SegmentedControl>
  );
}
