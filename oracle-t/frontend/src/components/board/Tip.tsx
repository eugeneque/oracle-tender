import type { DOMAttributes, ReactElement, ReactNode } from "react";
import { Focusable } from "react-aria-components";

import { Tooltip, TooltipTrigger } from "@/components/base/tooltip/tooltip";
import type { TooltipProps } from "@/components/base/tooltip/tooltip";

/**
 * Подсказка BoardUI над кнопкой (16.12.2026, раздел 207) — вместо системного `title`: та появлялась через
 * секунду, серым прямоугольником, и не видна с клавиатуры. Обёртка — как у них в data-table
 * (`RowActionButton`): `TooltipTrigger` + `Focusable` вокруг обычной кнопки. Ребёнок должен принимать `ref`
 * и раскладывать пропсы на DOM-узел (кнопки BoardUI для этого в `forwardRef`, PORTING.md).
 *
 * У неактивной кнопки подсказки нет: браузер не шлёт ей события мыши. Причину недоступности поэтому
 * показываем текстом рядом, а не только в подсказке.
 */
export function Tip({
  label,
  children,
  placement = "bottom",
  size = "sm",
}: {
  label: ReactNode;
  children: ReactElement;
  placement?: TooltipProps["placement"];
  size?: TooltipProps["size"];
}) {
  if (!label) return children;
  return (
    <TooltipTrigger delay={300}>
      {/* Типы Focusable ждут DOM-элемент; кнопка BoardUI в forwardRef отдаёт ref и пропсы своему <button>. */}
      <Focusable>{children as ReactElement<DOMAttributes<Element>, string>}</Focusable>
      <Tooltip placement={placement} size={size}>
        {label}
      </Tooltip>
    </TooltipTrigger>
  );
}
