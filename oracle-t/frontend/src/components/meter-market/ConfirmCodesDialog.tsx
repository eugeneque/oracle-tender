import { AlertTriangle, Loader2, ShieldCheck, X } from "lucide-react";
import { motion } from "motion/react";
import { useEffect, useState } from "react";

import { api } from "../../api/client";
import type { MarketCodePreview, MarketType } from "../../api/types";
import { dialogVariants, scrimVariants } from "../../utils/motion";
import { ReasonFields } from "./EditReason";
import { reasonReady, withReason } from "./reasonPrompt";
import type { EditReasonValue } from "./reasonPrompt";
import { BUTTON, PRIMARY } from "./ModificationForm";
import { fmt } from "./format";

/**
 * Подтверждение «Расшифровки кодов» типа (07.12.2026, раздел 158).
 *
 * Отметка меняет отчёт сразу у всех обозначений типа: интерфейс по коду становится главнее модификации.
 * Поэтому до нажатия показываем, какие обозначения и на сколько поверок поменяют интерфейс («сейчас —
 * модификация → станет — по коду»), и просим сверить с ними справочник, а при снятии отметки — что расхождения
 * вернутся на согласование.
 */
export function ConfirmCodesDialog({
  type,
  preview,
  onClose,
  onSaved,
  fail,
}: {
  type: MarketType;
  preview: MarketCodePreview;
  onClose: () => void;
  onSaved: (confirmed: boolean) => Promise<void>;
  fail: (err: unknown, fallback: string) => void;
}) {
  const target = !preview.confirmed;
  const { conflicts } = preview;
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState<EditReasonValue>({ reason: "", reason_kind: null });
  const needsCheck = target && conflicts.variants > 0;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  const save = async () => {
    setBusy(true);
    try {
      const body = reasonReady(reason) ? { reason: reason.reason.trim(), reason_kind: reason.reason_kind } : {};
      const done = await withReason(target ? "Почему отмечаете расшифровку проверенной?" : "Почему снимаете отметку?", (asked) =>
        api.patch(`/meter-market/types/${type.id}`, { codes_confirmed: target, ...(asked ?? body) }));
      if (done === null) {
        setBusy(false);
        return;
      }
      await onSaved(target);
    } catch (err) {
      fail(err, "Не удалось сохранить отметку");
      setBusy(false);
    }
  };

  return (
    <motion.div
      variants={scrimVariants}
      initial="initial"
      animate="animate"
      exit="exit"
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/60 px-4 py-8"
      onClick={() => !busy && onClose()}
    >
      <motion.div
        variants={dialogVariants}
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-codes-title"
        onClick={(e) => e.stopPropagation()}
        className="flex max-h-full w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-white/10 bg-zinc-900 shadow-xl"
      >
        <div className="flex items-start justify-between gap-3 border-b border-white/[0.08] px-5 py-4">
          <div className="flex items-start gap-2">
            <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-indigo-500/10 text-indigo-400">
              <ShieldCheck size={14} />
            </span>
            <div>
              <h2 id="confirm-codes-title" className="text-sm font-semibold text-white">
                {target ? "Отметить расшифровку проверенной" : "Снять отметку о проверке"}
              </h2>
              <p className="mt-0.5 text-xs text-zinc-400">
                {type.mit_number} · {type.notation ?? type.title}
              </p>
            </div>
          </div>
          <button type="button" className="text-zinc-500 hover:text-zinc-200" onClick={onClose} aria-label="Закрыть" disabled={busy}>
            <X size={16} />
          </button>
        </div>

        <div className="space-y-4 overflow-y-auto px-5 py-4 text-sm text-zinc-300">
          <section>
            <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-zinc-500">Что это значит</h3>
            {target ? (
              <p>
                Интерфейс в отчёте будет браться <span className="text-white">по коду в обозначении</span>, даже если у модификации записан другой.
                Делайте это, когда сверили справочник с руководством по эксплуатации или описанием типа и посмотрели «Проверку: как читаются
                обозначения» ниже.
              </p>
            ) : (
              <p>
                Где код даёт другой интерфейс, чем модификация, обозначение снова уйдёт <span className="text-white">«На согласование»</span>, а в
                отчёте будет интерфейс модификации. Совпадающие с модификацией значения по коду останутся.
              </p>
            )}
          </section>

          <section>
            <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-zinc-500">Что изменится в отчёте</h3>
            {conflicts.variants === 0 ? (
              <p className="text-zinc-400">Ничего: расхождений кода с модификацией у этого типа нет.</p>
            ) : (
              <>
                <p className="mb-2">
                  {fmt(conflicts.variants)} обозначений, {fmt(conflicts.verifications)} поверок —{" "}
                  {target ? "интерфейс сменится с модификации на значение по коду:" : "интерфейс вернётся к модификации:"}
                </p>
                <div className="overflow-x-auto rounded-lg border border-white/[0.06]">
                  <table className="w-full min-w-[560px] text-xs">
                    <thead className="text-zinc-500">
                      <tr>
                        <th className="px-3 py-1.5 text-left font-medium">Обозначение</th>
                        <th className="px-3 py-1.5 text-right font-medium">Поверок</th>
                        <th className="px-3 py-1.5 text-left font-medium">{target ? "Сейчас (модификация)" : "Сейчас (по коду)"}</th>
                        <th className="px-3 py-1.5 text-left font-medium">{target ? "Станет (по коду)" : "Станет (модификация)"}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {conflicts.examples.map((row) => (
                        <tr key={row.raw} className="border-t border-white/[0.05]">
                          <td className="break-all px-3 py-1.5 font-mono text-zinc-200">{row.raw}</td>
                          <td className="px-3 py-1.5 text-right tabular-nums text-zinc-500">{fmt(row.count)}</td>
                          <td className="px-3 py-1.5 text-zinc-400">{target ? row.modification : row.code}</td>
                          <td className="px-3 py-1.5 text-white">{target ? row.code : row.modification}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {conflicts.variants > conflicts.examples.length && (
                  <p className="mt-1 text-xs text-zinc-500">Показаны самые частые; всего {fmt(conflicts.variants)}.</p>
                )}
              </>
            )}
          </section>

          <ReasonFields
            value={reason}
            onChange={setReason}
            required
            hint={target
              ? "Например: «сверила коды с РЭ 2024 г., G4 — NB-IoT» — это объяснение увидит и ИИ при разметке."
              : "Что в расшифровке оказалось неверным — это увидит и ИИ при разметке."}
          />

          {needsCheck && (
            <label className="flex items-start gap-2 rounded-lg border border-amber-500/20 bg-amber-500/[0.05] p-3 text-xs text-amber-100">
              <input type="checkbox" className="mt-0.5" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
              <span>
                <AlertTriangle size={12} className="mr-1 inline" />
                Я сверил(а) значения «Станет» с документацией производителя: они вернее интерфейса модификации.
              </span>
            </label>
          )}
        </div>

        <div className="flex justify-end gap-2 border-t border-white/[0.08] px-5 py-3">
          <button type="button" className={BUTTON} onClick={onClose} disabled={busy}>
            Отмена
          </button>
          <button type="button" className={PRIMARY} onClick={() => void save()} disabled={busy || (needsCheck && !checked) || !reasonReady(reason)}>
            {busy && <Loader2 size={13} className="animate-spin" />}
            {target ? "Отметить проверенной" : "Снять отметку"}
          </button>
        </div>
      </motion.div>
    </motion.div>
  );
}
