import { cx } from "./cx";

/**
 * Полоса прогресса BoardUI (Progress): дорожка 6 px, заливка акцентом, плавный ход. `value` — доля 0…1;
 * `null` — «идёт, сколько осталось — неизвестно» (бегущий отрезок вместо застывшего нуля). 08.12.2026: до неё
 * у ИИ-разметки была самодельная полоска в тонированном баннере.
 */
export function ProgressBar({ value, label, className }: { value: number | null; label: string; className?: string }) {
  const percent = value === null ? null : Math.round(Math.min(1, Math.max(0, value)) * 100);
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent ?? undefined}
      className={cx("relative h-1.5 w-full overflow-hidden rounded-full bg-white/[0.08]", className)}
    >
      {percent === null ? (
        <div className="absolute inset-y-0 w-1/3 animate-[board-progress_1.4s_ease-in-out_infinite] rounded-full bg-indigo-500" />
      ) : (
        <div className="h-full rounded-full bg-indigo-500 transition-[width] duration-500 ease-out" style={{ width: `${percent}%` }} />
      )}
    </div>
  );
}
