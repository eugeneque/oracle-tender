import { useEffect, useState } from "react";

import { api } from "../api/client";
import type { User } from "../api/types";
import { canOpen } from "../utils/access";

/**
 * Счётчик у пункта «Тендеры → Ответы» (15.12.2026, раздел 197): администратору — ответы
 * менеджеров на проверке, менеджеру — его ответы, которые ещё ждут решения.
 *
 * Перечитывается раз в минуту и сразу после решения на странице «Ответы» (событие окна
 * `answers-changed`): ответ пишут не так часто, чтобы опрашивать чаще.
 */
const REFRESH_MS = 60 * 1000;
export const ANSWERS_CHANGED = "answers-changed";

export function useAwaitingAnswers(user: User | null | undefined): number {
  const [count, setCount] = useState(0);
  const allowed = canOpen(user, "/tenders/answers");

  useEffect(() => {
    if (!allowed) {
      setCount(0);
      return;
    }
    let cancelled = false;
    const load = () =>
      api
        .get<{ awaiting: number }>("/ai-feedback/answers/count")
        .then((data) => {
          if (!cancelled) setCount(data.awaiting);
        })
        .catch(() => undefined);
    void load();
    const timer = window.setInterval(load, REFRESH_MS);
    window.addEventListener(ANSWERS_CHANGED, load);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      window.removeEventListener(ANSWERS_CHANGED, load);
    };
  }, [allowed]);

  return count;
}
