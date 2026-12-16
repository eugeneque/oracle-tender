import type { ReactNode } from "react";
import { Lock } from "lucide-react";

import { useAuth } from "../../context/useAuth";
import { MANAGER_LOCK_HINT, isTenderAdmin } from "../../utils/access";
import { cx } from "./cx";

/**
 * «Только просмотр» для менеджера (15.12.2026, раздел 197): в «Каталоге продукции» и «Моей
 * компании» действия видны, но приглушены и под замочком — по ним видно, что можно сделать и кто
 * это делает. Нажать нельзя: содержимое `inert` (ни мышь, ни клавиатура до него не доходят), а
 * сервер такие запросы менеджеру всё равно отклонит (`role_access`).
 */
export function ManagerLock({
  locked = true,
  children,
  hint = MANAGER_LOCK_HINT,
  block = false,
  className,
}: {
  locked?: boolean;
  children: ReactNode;
  hint?: string;
  /** Группа кнопок или форма во всю ширину, а не одна кнопка. */
  block?: boolean;
  className?: string;
}) {
  if (!locked) return <>{children}</>;
  return (
    <div className={cx("relative cursor-not-allowed", block ? "flex" : "inline-flex", className)} title={hint}>
      {/* `inert` строкой: React 18 не знает булева атрибута (то же в skeleton BoardUI, PORTING.md). */}
      <div {...({ inert: "" } as object)} aria-disabled className="pointer-events-none min-w-0 flex-1 select-none opacity-45">
        {children}
      </div>
      <span
        aria-hidden
        className="absolute -right-1.5 -top-1.5 flex h-4 w-4 items-center justify-center rounded-full bg-zinc-800 text-amber-300 ring-1 ring-white/10"
      >
        <Lock size={9} />
      </span>
    </div>
  );
}

/**
 * Действие администратора: администратору и тендерному специалисту (раздел 203) — как есть,
 * менеджеру — под замочком, остальным — нет.
 */
export function AdminOnly({ children, block = false, className }: { children: ReactNode; block?: boolean; className?: string }) {
  const user = useAuth().user;
  if (isTenderAdmin(user)) return <>{children}</>;
  if (user?.role === "manager")
    return (
      <ManagerLock block={block} className={className}>
        {children}
      </ManagerLock>
    );
  return null;
}
