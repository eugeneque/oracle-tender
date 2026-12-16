import { SpinnerGlyph } from "@/components/base/spinner/spinner";
import { cx } from "@/utils/cx";

/**
 * Спиннер BoardUI на месте иконки кнопки BoardUI (16.12.2026, раздел 207): кнопка рисует иконку сама
 * (`leadingIcon`), а «идёт отправка» — та же кнопка со спиннером вместо значка. Цвет — от текста кнопки
 * (`text-current`: акцентный спиннер на синей кнопке не виден).
 */
export function BusyIcon({ className }: { className?: string; "aria-hidden"?: boolean | "true" | "false" }) {
  return <SpinnerGlyph size="sm" className={cx(className, "text-current")} />;
}
