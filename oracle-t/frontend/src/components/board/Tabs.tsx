import { useLayoutEffect, useRef, useState } from "react";
import type { Key, ReactNode } from "react";
import { Tab, TabList, Tabs as AriaTabs } from "react-aria-components";

import { cx } from "./cx";

/**
 * Вкладки BoardUI (Tab, Figma 3793:2942) — подчёркнутые: полоса на 1-px базовой линии, у выбранной —
 * 2-px акцентная черта, которая переезжает к выбранной вкладке. Рядом с подписью — счётчик (у выбранной —
 * акцентный). Стрелки ←/→ переключают вкладки (react-aria, roving tabindex).
 *
 * Панели рисует вызывающий код по `value` — так вкладки можно ставить над любым содержимым.
 */

export interface TabItem<T extends string> {
  id: T;
  label: ReactNode;
  count?: number | null;
  /** Счётчик требует внимания (есть что разобрать) — подсвечивается. */
  attention?: boolean;
}

export function Tabs<T extends string>({
  value,
  onChange,
  items,
  label,
  trailing,
  className,
}: {
  value: T;
  onChange: (value: T) => void;
  items: TabItem<T>[];
  label: string;
  /** Справа на той же линии: действие экрана. */
  trailing?: ReactNode;
  className?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [bar, setBar] = useState<{ left: number; width: number } | null>(null);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const selected = el.querySelector<HTMLElement>("[role='tab'][data-selected]");
      if (selected) setBar({ left: selected.offsetLeft, width: selected.offsetWidth });
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    el.querySelectorAll("[role='tab']").forEach((tab) => ro.observe(tab));
    return () => ro.disconnect();
  }, [value, items]);

  return (
    // flex-wrap-reverse: на узком экране кнопки справа переносятся НАД вкладками, а не наезжают на них —
    // линия вкладок остаётся внизу, на границе (раздел 162).
    <div className={cx("flex flex-wrap-reverse items-end justify-between gap-x-3 border-b border-white/[0.08]", className)}>
      <AriaTabs selectedKey={value} onSelectionChange={(key: Key) => onChange(String(key) as T)} className="min-w-0 max-w-full">
        <div ref={ref} className="relative -mb-px overflow-x-auto [scrollbar-width:none]">
          <TabList aria-label={label} className="flex">
            {items.map((item) => (
              <Tab
                key={item.id}
                id={item.id}
                className={({ isSelected, isFocusVisible }) =>
                  cx(
                    "flex cursor-pointer items-center gap-2 whitespace-nowrap px-3 pb-2.5 pt-2 text-sm outline-none transition-colors",
                    isSelected ? "font-medium text-white" : "text-zinc-400 hover:text-zinc-200",
                    isFocusVisible && "rounded-md ring-2 ring-inset ring-indigo-400/70",
                  )
                }
              >
                {({ isSelected }) => (
                  <>
                    {item.label}
                    {item.count != null && item.count > 0 && (
                      <span
                        className={cx(
                          "rounded px-1.5 py-px text-[11px] font-medium tabular-nums",
                          isSelected || item.attention ? "bg-indigo-500/15 text-indigo-300" : "bg-white/[0.06] text-zinc-400",
                        )}
                      >
                        {item.count.toLocaleString("ru-RU")}
                      </span>
                    )}
                  </>
                )}
              </Tab>
            ))}
          </TabList>
          {bar && (
            <span
              aria-hidden
              className="pointer-events-none absolute bottom-0 h-0.5 rounded-full bg-indigo-400 transition-[transform,width] duration-200 ease-out"
              style={{ transform: `translateX(${bar.left}px)`, width: bar.width }}
            />
          )}
        </div>
      </AriaTabs>
      {trailing && <div className="ml-auto flex shrink-0 items-center gap-2 pb-2">{trailing}</div>}
    </div>
  );
}
