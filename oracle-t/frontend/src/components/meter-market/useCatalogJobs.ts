import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api } from "../../api/client";
import type { MarketCatalogJob } from "../../api/types";
import { toast } from "../board/Feedback";
import { jobNeedsAttention, jobSummary } from "./jobs";
import { notifyProposalsChanged, openPreview } from "./previewStore";

/**
 * Фоновые задачи справочника (ИИ-разметка, синхронизация с ФГИС).
 *
 * 08.12.2026: на экране — только идущая задача и итог с ошибками той, за которой пользователь следил на этой
 * странице. Раньше сервер отдавал три последних задания, и готовые висели зелёными плашками над таблицей
 * при каждом заходе («ИИ-разметка: выбрано типов: 1: готово…» от прошлого запуска), пока их не закроешь.
 * Обычный итог — всплывающим сообщением; предложения и так открываются в «Предпросмотре» (раздел 161).
 */
export function useCatalogJobs(onCompleted: () => void, onError: (err: unknown, fallback: string) => void) {
  const [jobs, setJobs] = useState<MarketCatalogJob[]>([]);
  // Задачи, которые на этой странице видели идущими: их итог показываем, чужие старые — нет.
  const watched = useRef(new Set<string>());
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());

  // Сколько типов было готово у идущих задач: прибавился тип — у запуска новые предложения (08.12.2026).
  const typesDone = useRef(new Map<string, number>());
  const accept = useCallback(
    (next: MarketCatalogJob[]) => {
      let advanced = false;
      next.forEach((job) => {
        const done = job.progress?.current ?? 0;
        if (job.state === "running" && done > (typesDone.current.get(job.key) ?? done)) advanced = true;
        typesDone.current.set(job.key, done);
      });
      if (advanced) notifyProposalsChanged();
      const finished = next.filter((job) => job.state !== "running" && watched.current.has(job.key));
      next.filter((job) => job.state === "running").forEach((job) => watched.current.add(job.key));
      finished.forEach((job) => watched.current.delete(job.key));
      setJobs(next);
      if (!finished.length) return;
      onCompleted();
      finished.forEach((job) => {
        if (!jobNeedsAttention(job)) toast(`${job.label}: ${jobSummary(job)}`, job.state === "error" ? "info" : "success");
      });
      // Разметка закончилась предложениями — сразу показать предпросмотр (раздел 161).
      const withProposals = finished.find((job) => typeof job.result?.run_id === "number" && Number(job.result?.proposals) > 0);
      if (withProposals) {
        notifyProposalsChanged();
        openPreview(Number(withProposals.result?.run_id));
      }
    },
    [onCompleted],
  );
  // Итог с ошибками остаётся баннером до закрытия; ключи таких задач запоминаем отдельно от `watched`.
  const [attention, setAttention] = useState<Set<string>>(new Set());
  const load = useCallback(() => {
    return api
      .get<MarketCatalogJob[]>("/meter-market/catalog-jobs")
      .then((next) => {
        const finishing = next.filter((job) => job.state !== "running" && watched.current.has(job.key) && jobNeedsAttention(job));
        if (finishing.length) setAttention((current) => new Set([...current, ...finishing.map((job) => job.key)]));
        accept(next);
      })
      .catch(() => undefined);
  }, [accept]);
  useEffect(() => {
    void load();
  }, [load]);

  const hasRunning = jobs.some((job) => job.state === "running");
  useEffect(() => {
    if (!hasRunning) return;
    const timer = window.setInterval(() => void load(), 2500);
    return () => window.clearInterval(timer);
  }, [hasRunning, load]);

  const startJob = useCallback(
    async (path: string, body: Record<string, unknown> = {}) => {
      try {
        const result = await api.post<{ job: string }>(path, body);
        watched.current.add(result.job);
        await load();
        return result.job;
      } catch (err) {
        onError(err, "Не удалось запустить ИИ-разметку");
        return null;
      }
    },
    [load, onError],
  );
  const cancelJob = useCallback(
    (key: string) => {
      void api
        .post(`/meter-market/catalog-jobs/${key}/cancel`, {})
        .then(load)
        .catch((err) => onError(err, "Не удалось остановить задачу"));
    },
    [load, onError],
  );
  const dismiss = useCallback((key: string) => setDismissed((current) => new Set(current).add(key)), []);

  const visible = useMemo(
    () => jobs.filter((job) => job.state === "running" || (attention.has(job.key) && !dismissed.has(job.key))),
    [jobs, attention, dismissed],
  );
  return { jobs, visible, startJob, cancelJob, dismiss, hasRunning };
}
