import { useLayoutEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ToggleButton, ToggleButtonGroup } from "react-aria-components";

import { cx } from "./cx";

/**
 * Переключатель BoardUI (Segmented Control) на `ToggleButtonGroup`: ровно один выбранный сегмент,
 * под ним «переезжающая» подложка. Для выбора режима или фильтра внутри экрана, не для навигации
 * между экранами (для неё — `Tabs`).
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
  const ref = useRef<HTMLDivElement>(null);
  const [thumb, setThumb] = useState<{ left: number; width: number; height: number; top: number } | null>(null);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const selected = el.querySelector<HTMLElement>("[data-selected]");
      if (selected) setThumb({ left: selected.offsetLeft, top: selected.offsetTop, width: selected.offsetWidth, height: selected.offsetHeight });
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    el.querySelectorAll("button").forEach((b) => ro.observe(b));
    return () => ro.disconnect();
  }, [value, items]);

  return (
    <ToggleButtonGroup
      ref={ref}
      aria-label={label}
      selectionMode="single"
      disallowEmptySelection
      selectedKeys={[value]}
      onSelectionChange={(keys) => {
        const next = [...keys][0];
        if (next !== undefined) onChange(String(next) as T);
      }}
      className={cx("relative inline-flex max-w-full items-center gap-0.5 overflow-x-auto rounded-[10px] bg-white/[0.05] p-1 [scrollbar-width:none]", className)}
    >
      {thumb && (
        <span
          aria-hidden
          className="pointer-events-none absolute left-0 top-0 rounded-md bg-zinc-700/80 shadow-sm ring-1 ring-white/[0.06] transition-[transform,width,height] duration-200 ease-out"
          style={{ transform: `translate(${thumb.left}px, ${thumb.top}px)`, width: thumb.width, height: thumb.height }}
        />
      )}
      {items.map((item) => (
        <ToggleButton
          key={item.id}
          id={item.id}
          className={({ isSelected, isFocusVisible }) =>
            cx(
              "relative z-10 inline-flex cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-md outline-none transition-colors",
              size === "sm" ? "px-2 py-0.5 text-xs" : "px-2.5 py-1 text-[13px]",
              isSelected ? "font-medium text-white" : "text-zinc-400 hover:text-zinc-200",
              isFocusVisible && "ring-2 ring-indigo-400/70",
            )
          }
        >
          {item.label}
          {item.count != null && item.count > 0 && (
            <span className="tabular-nums text-[11px] text-zinc-500">{item.count.toLocaleString("ru-RU")}</span>
          )}
        </ToggleButton>
      ))}
    </ToggleButtonGroup>
  );
}
