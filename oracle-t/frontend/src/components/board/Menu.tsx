import { MoreHorizontal } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { Button as AriaButton, Menu, MenuItem, MenuTrigger, Popover } from "react-aria-components";

import { cx } from "./cx";
import { POPOVER_MOTION } from "./Field";

/**
 * Меню действий строки BoardUI (Row Actions): «⋯» справа в строке таблицы, пункты — во всплывающем списке.
 * Кнопка видна при наведении на строку (`group/row` у `Tr`), при фокусе с клавиатуры и пока меню открыто —
 * чтобы таблица не пестрела одинаковыми кнопками (раздел 174). Клавиатура и фокус — react-aria.
 */

export interface RowMenuItem {
  id: string;
  label: string;
  icon?: LucideIcon;
  tone?: "default" | "danger";
  onAction: () => void;
  disabled?: boolean;
}

export function RowMenu({ items, label = "Действия", alwaysVisible }: { items: RowMenuItem[]; label?: string; alwaysVisible?: boolean }) {
  return (
    <MenuTrigger>
      <AriaButton
        aria-label={label}
        className={cx(
          "inline-flex h-7 w-7 items-center justify-center rounded-md text-zinc-500 outline-none transition",
          "hover:bg-white/[0.08] hover:text-zinc-100 data-[pressed]:bg-white/[0.08] data-[pressed]:text-zinc-100",
          "data-[focus-visible]:ring-2 data-[focus-visible]:ring-indigo-400/70",
          !alwaysVisible && "opacity-0 focus-visible:opacity-100 group-hover/row:opacity-100 data-[focus-visible]:opacity-100 data-[pressed]:opacity-100",
        )}
      >
        <MoreHorizontal size={16} aria-hidden />
      </AriaButton>
      <Popover
        placement="bottom end"
        offset={4}
        className={cx("min-w-44 rounded-xl border border-white/10 bg-zinc-900 p-1 shadow-xl outline-none", POPOVER_MOTION, "data-[placement=bottom]:origin-top-right")}
      >
        <Menu
          className="outline-none"
          onAction={(key) => items.find((item) => item.id === key)?.onAction()}
          disabledKeys={items.filter((item) => item.disabled).map((item) => item.id)}
        >
          {items.map((item) => {
            const Icon = item.icon;
            return (
              <MenuItem
                key={item.id}
                id={item.id}
                textValue={item.label}
                className={({ isFocused, isDisabled }) =>
                  cx(
                    "flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-[13px] outline-none",
                    item.tone === "danger" ? "text-red-200" : "text-zinc-200",
                    isFocused && (item.tone === "danger" ? "bg-red-500/10" : "bg-white/[0.06] text-white"),
                    isDisabled && "cursor-default opacity-40",
                  )
                }
              >
                {Icon && <Icon size={14} className="shrink-0 opacity-80" aria-hidden />}
                {item.label}
              </MenuItem>
            );
          })}
        </Menu>
      </Popover>
    </MenuTrigger>
  );
}
