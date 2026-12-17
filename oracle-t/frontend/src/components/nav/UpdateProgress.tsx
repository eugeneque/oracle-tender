import { Check, RotateCw, X } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { useAuth } from "../../context/useAuth";
import { SPRING_SOFT } from "../../utils/motion";
import { dismissUpdateResult, isUpdateActive, useUpdatePulse } from "./updatePulse";

/**
 * Блок «Устанавливается обновление» в шапке (01.12.2026). Появляется у всех пользователей,
 * пока update.sh --web ставит новую версию: в это время Sova на пару минут перезапускается,
 * и без предупреждения это выглядит как поломка.
 *
 * Круг по обводке заполняется по времени: настоящего процента update.sh не сообщает, а
 * установка обычно укладывается в 2–4 минуты. Кривая 1 − e^(−t/τ) быстро набирает первые
 * проценты и замедляется у конца, не упираясь в 100 % раньше, чем придёт итог; до конца круг
 * дорисовывается, когда установка действительно завершилась.
 */

const TAU_SECONDS = 140;
const CAP = 0.94;
const RADIUS = 7;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;

function estimate(startedIso: string | null, now: number): number {
  if (!startedIso) return 0.04;
  const started = new Date(startedIso).getTime();
  if (Number.isNaN(started)) return 0.04;
  const elapsed = Math.max(0, (now - started) / 1000);
  return Math.max(0.04, CAP * (1 - Math.exp(-elapsed / TAU_SECONDS)));
}

function ProgressRing({ value, tone }: { value: number; tone: "active" | "done" | "failed" }) {
  const stroke =
    tone === "failed" ? "stroke-red-400" : tone === "done" ? "stroke-emerald-400" : "stroke-indigo-400";
  return (
    <svg width={18} height={18} viewBox="0 0 18 18" className="-rotate-90 shrink-0" aria-hidden>
      <circle cx={9} cy={9} r={RADIUS} fill="none" strokeWidth={2} className="stroke-white/[0.1]" />
      <circle
        cx={9}
        cy={9}
        r={RADIUS}
        fill="none"
        strokeWidth={2}
        strokeLinecap="round"
        strokeDasharray={CIRCUMFERENCE}
        strokeDashoffset={CIRCUMFERENCE * (1 - value)}
        className={`${stroke} transition-[stroke-dashoffset] duration-1000 ease-out`}
      />
    </svg>
  );
}

export function UpdateProgress() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const { pulse, offline, witnessed, dismissed, stale } = useUpdatePulse(true);
  const active = isUpdateActive(pulse) || offline;
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!active) return;
    const tick = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(tick);
  }, [active]);

  // Итог показываем, только если саму установку застали в этой вкладке: иначе после
  // каждого входа висело бы «обновление установлено» недельной давности.
  const finished = !active && witnessed && !dismissed && pulse !== null && pulse.state !== "idle";
  // Установку не застали (вкладка была закрыта, ставили из консоли или ночью), но сборка на сервере уже другая —
  // тот же блок «Обновить», без крестика: пока страницу не перезагрузят, правки новой версии не видны (раздел 215).
  const outdated = !active && !finished && stale;
  const succeeded = (finished && pulse?.state === "success") || outdated;
  const visible = active || finished || outdated;

  let label: string;
  let hint: string;
  let tone: "active" | "done" | "failed" = "active";
  let value: number;
  if (active) {
    const queued = pulse?.state === "queued";
    value = queued ? 0.04 : estimate(pulse?.started_at ?? null, now);
    label = queued ? "Готовим обновление" : offline ? "Sova перезапускается" : "Устанавливается обновление";
    hint = "Новая версия Sova ставится на сервер. На пару минут система может не отвечать — данные не потеряются.";
  } else if (outdated) {
    value = 1;
    tone = "done";
    label = "Вышла новая версия";
    hint = "На сервере установлена новая версия Sova, а эта вкладка открыта на прежней. Перезагрузите страницу — данные не потеряются.";
  } else if (succeeded) {
    value = 1;
    tone = "done";
    label = pulse?.result === "uptodate" ? "Версия уже последняя" : "Обновление установлено";
    hint = "Перезагрузите страницу, чтобы открыть новую версию интерфейса.";
  } else {
    value = 1;
    tone = "failed";
    label = "Обновление не удалось";
    hint = isAdmin ? "Подробности — в разделе «Обновление»." : "Администратор увидит подробности в разделе «Обновление».";
  }

  return (
    <AnimatePresence>
      {visible && (
        <motion.div
          initial={{ opacity: 0, scale: 0.92, y: -4 }}
          animate={{ opacity: 1, scale: 1, y: 0 }}
          exit={{ opacity: 0, scale: 0.92, y: -4 }}
          transition={SPRING_SOFT}
          title={hint}
          role="status"
          aria-live="polite"
          className="flex h-8 shrink-0 items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.04] pl-2 pr-3 text-xs font-medium text-zinc-200"
        >
          {tone === "active" ? (
            <ProgressRing value={value} tone={tone} />
          ) : (
            <span className="relative flex h-[18px] w-[18px] items-center justify-center">
              <ProgressRing value={value} tone={tone} />
              {tone === "done" ? (
                <Check size={10} strokeWidth={3} className="absolute text-emerald-400" />
              ) : (
                <X size={10} strokeWidth={3} className="absolute text-red-400" />
              )}
            </span>
          )}
          {isAdmin ? (
            <Link to="/system-update" className="whitespace-nowrap hover:text-white">
              {label}
            </Link>
          ) : (
            <span className="whitespace-nowrap">{label}</span>
          )}
          {active && <span className="tabular-nums text-zinc-500">{Math.round(value * 100)}%</span>}
          {succeeded && (
            <button
              type="button"
              onClick={() => window.location.reload()}
              title="Перезагрузить страницу"
              className="-mr-1 ml-0.5 flex h-6 items-center gap-1 rounded-full bg-white/[0.08] px-2 text-zinc-100 transition-colors hover:bg-white/[0.14]"
            >
              <RotateCw size={11} />
              Обновить
            </button>
          )}
          {finished && (
            <button
              type="button"
              onClick={dismissUpdateResult}
              title="Скрыть"
              aria-label="Скрыть"
              className="-mr-1.5 flex h-6 w-6 items-center justify-center rounded-full text-zinc-500 transition-colors hover:bg-white/[0.08] hover:text-zinc-200"
            >
              <X size={12} />
            </button>
          )}
        </motion.div>
      )}
    </AnimatePresence>
  );
}
