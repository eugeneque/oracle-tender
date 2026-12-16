import { ArrowLeft, ChevronRight } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError, api } from "../api/client";
import type { Tender } from "../api/types";
import { AppShell } from "../components/AppShell";
import { TenderDetailPanel } from "../components/TenderDetailPanel";
import { BitrixUploadButton } from "../components/tender-detail/BitrixUploadButton";
import { TenderMonitoringButton } from "../components/tender-detail/TenderMonitoringButton";
import { TenderDetailSkeleton } from "../components/tender-views/TenderSplitView";
import { useAuth } from "../context/useAuth";
import { isManager } from "../utils/access";

/**
 * Закупка на отдельной странице (замечание 17.09.2026): та же карточка, что справа в
 * двухпанельном режиме, но во всю ширину и высоту окна — матрица соответствия на
 * тринадцать производителей и таблицы карточки ЕИС в узкой панели читались с трудом.
 *
 * У страницы свой адрес, поэтому её можно открыть в новой вкладке, переслать ссылкой и
 * вернуться к ней из избранного в меню учётной записи. Ссылку копирует кнопка в шапке карточки
 * (раздел 202): закупка грузится по id, фильтры и профили получателя на неё не влияют.
 */
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const BROKEN_HINT = "Проверьте, что ссылка скопирована целиком, или попросите прислать её ещё раз";
const BROKEN_LINK = `Ссылка на закупку повреждена. ${BROKEN_HINT}`;

export function TenderFullPage() {
  const { tenderId } = useParams<{ tenderId: string }>();
  const [tender, setTender] = useState<Tender | null>(null);
  const readOnly = isManager(useAuth().user);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!tenderId) return;
    let cancelled = false;
    setTender(null);
    setError(null);
    // Ссылку пересылают в мессенджерах (раздел 202), и её хвост бывает обрезан: без проверки
    // API ответил бы 422 с техническим текстом вместо понятной причины.
    if (!UUID_RE.test(tenderId)) {
      setError(BROKEN_LINK);
      return;
    }
    api
      .get<Tender>(`/tenders/${tenderId}`)
      .then((loaded) => {
        if (!cancelled) setTender(loaded);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(
          err instanceof ApiError && err.status === 404
            ? `Закупка не найдена. ${BROKEN_HINT}`
            : err instanceof ApiError
              ? err.message
              : "Не удалось загрузить закупку",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [tenderId]);

  return (
    <AppShell>
      <div className="flex h-full flex-col px-8 pb-3 pt-4">
        <div className="mb-2 flex shrink-0 items-center justify-between gap-4">
          <div className="flex min-w-0 items-center gap-1.5 text-xs text-zinc-500">
            <Link to="/tenders" className="hover:text-zinc-300">
              Тендеры
            </Link>
            <ChevronRight size={14} className="text-zinc-700" />
            <span className="truncate text-zinc-300">
              {tender ? `№ ${tender.display_number ?? tender.external_id}` : "Закупка"}
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {/* Наблюдение за изменениями включает тендерный специалист (менеджер — раздел 197). */}
            {tender && !readOnly && <TenderMonitoringButton tenderId={tender.id} />}
            {tender && (
              <BitrixUploadButton
                tenderId={tender.id}
                stage={tender.stage}
                onTenderChanged={setTender}
                canChangeStage={!readOnly}
                refreshKey={tender.ai_score}
              />
            )}
            <Link
              to="/tenders"
              className="flex shrink-0 items-center gap-1.5 rounded-lg border border-white/10 px-3 py-1.5 text-xs text-zinc-300 hover:bg-white/5"
            >
              <ArrowLeft size={13} />К списку
            </Link>
          </div>
        </div>

        <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-white/[0.08] bg-white/[0.02]">
          {error ? (
            <div className="flex h-full items-center justify-center px-6 text-center text-sm text-red-400">
              {error}
            </div>
          ) : tender ? (
            <TenderDetailPanel
              key={tender.id}
              tender={tender}
              expandable={false}
              // Этап меняют в карточке — кнопке выгрузки он нужен, чтобы стать доступной.
              onChanged={setTender}
            />
          ) : (
            <TenderDetailSkeleton />
          )}
        </div>
      </div>
    </AppShell>
  );
}
