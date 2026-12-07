import { MessageSquareText, X } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useState, useSyncExternalStore } from "react";

import { dialogVariants, scrimVariants } from "../../utils/motion";
import { BUTTON, PRIMARY } from "./ModificationForm";
import { REASON_KINDS, getPending, reasonReady, settle, subscribe } from "./reasonPrompt";
import type { EditReasonValue, Pending } from "./reasonPrompt";

/**
 * Причина правки в «Рынке ПУ» (07.12.2026, раздел 160).
 *
 * Справочник заполняет аналитик, и чтобы ИИ-разметка училась на её решениях, каждая правка уже заполненного
 * значения сохраняется с причиной: почему меняю и что система сделала не так. Сервер сам знает, затирает ли
 * правка чужое значение (ИИ, правило по коду, импорт): если да и причины нет — отвечает 422, и `withReason`
 * показывает окно и повторяет запрос с причиной. Пустое значение заполняется без вопросов.
 */

/** Поля причины — для окон, где правка и так идёт в модальном окне (правка значения, подтверждение справочника). */
export function ReasonFields({
  value,
  onChange,
  required,
  hint,
  compact = false,
}: {
  value: EditReasonValue;
  onChange: (value: EditReasonValue) => void;
  required: boolean;
  hint?: string;
  /** Внутри плотного окна (предпросмотр): поле в две строки. */
  compact?: boolean;
}) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-medium uppercase tracking-wide text-zinc-500">
        Почему меняете {required ? <span className="normal-case text-amber-300">— обязательно</span> : <span className="normal-case text-zinc-600">— по желанию</span>}
      </h3>
      <div className="flex flex-wrap gap-1.5">
        {REASON_KINDS.map((item) => (
          <button
            key={item.kind}
            type="button"
            onClick={() => onChange({ ...value, reason_kind: value.reason_kind === item.kind ? null : item.kind })}
            className={`rounded-full border px-2.5 py-1 text-xs transition-colors ${
              value.reason_kind === item.kind
                ? "border-indigo-400/60 bg-indigo-500/15 text-indigo-100"
                : "border-white/10 text-zinc-400 hover:border-white/20 hover:text-zinc-200"
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>
      <textarea
        className="block w-full resize-y rounded-md border border-white/10 bg-white/[0.03] px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-indigo-500/60 focus:outline-none"
        rows={compact ? 2 : 3}
        placeholder="Например: «по РЭ код G4 — это NB-IoT, а не GSM» или «поверитель не дописал D, прибор в РПП»"
        value={value.reason}
        onChange={(e) => onChange({ ...value, reason: e.target.value })}
        aria-label="Причина правки"
      />
      <p className="text-xs text-zinc-500">
        {hint ??
          "Причина сохраняется в журнал правок и подсказывается ИИ при разметке похожих обозначений — чем конкретнее, тем меньше таких ошибок дальше."}
      </p>
    </section>
  );
}

/** Хост окна — один на приложение (в каркасе страниц). */
export function EditReasonHost() {
  const current = useSyncExternalStore(subscribe, getPending);
  const close = (value: EditReasonValue | null) => settle(value);
  return <AnimatePresence>{current && <ReasonDialog key={current.title + current.detail} pending={current} onClose={close} />}</AnimatePresence>;
}

function ReasonDialog({ pending: item, onClose }: { pending: Pending; onClose: (value: EditReasonValue | null) => void }) {
  const [value, setValue] = useState<EditReasonValue>({ reason: "", reason_kind: null });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <motion.div
      variants={scrimVariants}
      initial="initial"
      animate="animate"
      exit="exit"
      className="fixed inset-0 z-[60] flex items-center justify-center bg-scrim/60 px-4 py-8"
      onClick={() => onClose(null)}
    >
      <motion.div
        variants={dialogVariants}
        role="dialog"
        aria-modal="true"
        aria-labelledby="edit-reason-title"
        onClick={(e) => e.stopPropagation()}
        className="flex max-h-full w-full max-w-xl flex-col overflow-hidden rounded-xl border border-white/10 bg-zinc-900 shadow-xl"
      >
        <div className="flex items-start justify-between gap-3 border-b border-white/[0.08] px-5 py-4">
          <div className="flex items-start gap-2">
            <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-indigo-500/10 text-indigo-400">
              <MessageSquareText size={14} />
            </span>
            <div>
              <h2 id="edit-reason-title" className="text-sm font-semibold text-white">{item.title}</h2>
              <p className="mt-0.5 text-xs text-zinc-400">
                Значение заполнила система (ИИ, правило по коду или импорт) — напишите, почему оно неверно.
              </p>
            </div>
          </div>
          <button type="button" className="text-zinc-500 hover:text-zinc-200" onClick={() => onClose(null)} aria-label="Закрыть">
            <X size={16} />
          </button>
        </div>
        <form
          className="space-y-4 overflow-y-auto px-5 py-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (reasonReady(value)) onClose({ ...value, reason: value.reason.trim() });
          }}
        >
          <ReasonFields value={value} onChange={setValue} required />
          <div className="flex justify-end gap-2">
            <button type="button" className={BUTTON} onClick={() => onClose(null)}>
              Отмена
            </button>
            <button type="submit" className={PRIMARY} disabled={!reasonReady(value)}>
              Сохранить с причиной
            </button>
          </div>
        </form>
      </motion.div>
    </motion.div>
  );
}
