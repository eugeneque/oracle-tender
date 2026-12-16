import { useState } from "react";
import { Loader2, Lock, ThumbsDown, ThumbsUp, Undo2 } from "lucide-react";

import { LinkButton } from "@/components/base/buttons/link-button";
import { Button } from "@/components/base/buttons/button";
import { Textarea } from "@/components/base/textarea/textarea";

import { api, ApiError } from "../../api/client";
import { BusyIcon } from "../board/BusyIcon";
import { Tip } from "../board/Tip";
import type {
  ComplianceEntry,
  ComplianceMatrix,
  ComplianceReviewReason,
  ComplianceStatusCode,
} from "../../api/types";
import { useAuth } from "../../context/useAuth";
import { isTenderAdmin } from "../../utils/access";
import { complianceLabel, formatDateTime } from "../../utils/format";

/**
 * Оценка вердикта ячейки специалистом (23.10.2026, раздел 70 ARCHITECTURE.md).
 *
 * «Согласен» просто записывается. «Не согласен» требует верного вердикта, причины и пары слов
 * о том, в чём ошибка: исправление сразу меняет ячейку и процент, переживает пересчёт
 * матрицы и уходит модели прецедентом при разборе похожих требований других закупок —
 * поэтому без верного ответа и объяснения оно бесполезно.
 */

const STATUSES: ComplianceStatusCode[] = ["meets", "partial", "not_meets", "no_data"];

const REASONS: { value: ComplianceReviewReason; label: string; hint: string }[] = [
  {
    value: "fact",
    label: "Неверный факт о приборе",
    hint: "Каталог, список ПО или реестр ошибается или устарел — прецедент только для этого производителя",
  },
  {
    value: "requirement",
    label: "Неверно понято требование",
    hint: "Модель не так прочла требование — прецедент для всех производителей",
  },
  { value: "model", label: "Не та модель прибора", hint: "Сравнили не с той моделью или типом прибора" },
  { value: "other", label: "Другое", hint: "" },
];

export function ComplianceVerdictReview({
  tenderId,
  entry,
  onMatrixChange,
}: {
  tenderId: string;
  entry: ComplianceEntry;
  onMatrixChange: (matrix: ComplianceMatrix) => void;
}) {
  const { user } = useAuth();
  const [formOpen, setFormOpen] = useState(false);
  const [status, setStatus] = useState<ComplianceStatusCode | null>(null);
  const [reason, setReason] = useState<ComplianceReviewReason | null>(null);
  const [comment, setComment] = useState("");
  const [isBusy, setIsBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const correction = entry.reviews.find((item) => item.kind === "disagree") ?? null;
  const agreements = entry.reviews.filter((item) => item.kind === "agree");
  const myAgreement = agreements.find((item) => item.user_id === user?.id) ?? null;
  // Менеджер матрицу только смотрит (раздел 197): исправление вердикта уходит модели прецедентом.
  const readOnly = user?.role === "manager";
  const canWithdraw = (authorId: string | null) =>
    !readOnly && (isTenderAdmin(user) || authorId === user?.id);

  const run = async (request: () => Promise<ComplianceMatrix>) => {
    setIsBusy(true);
    setError(null);
    try {
      onMatrixChange(await request());
      setFormOpen(false);
      setStatus(null);
      setReason(null);
      setComment("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось сохранить оценку");
    } finally {
      setIsBusy(false);
    }
  };

  const send = (body: Record<string, unknown>) =>
    run(() =>
      api.post<ComplianceMatrix>(`/tenders/${tenderId}/compliance/reviews`, {
        requirement_id: entry.requirement_id,
        manufacturer_id: entry.manufacturer_id,
        ...body,
      }),
    );
  const withdraw = (reviewId: string) =>
    run(() => api.delete<ComplianceMatrix>(`/tenders/${tenderId}/compliance/reviews/${reviewId}`));

  const reasonHint = REASONS.find((item) => item.value === reason)?.hint;

  return (
    <div className="mt-2 border-t border-white/[0.06] pt-2">
      {correction && (
        <div className="mb-2 rounded-md bg-indigo-500/[0.08] px-2 py-1.5 text-[11px] leading-snug text-zinc-400">
          <div className="flex items-center justify-between gap-2">
            <span>
              <span className="text-indigo-300">Исправил {correction.user_name ?? "специалист"}</span>
              <span className="text-zinc-600"> · {formatDateTime(correction.created_at)}</span>
            </span>
            {canWithdraw(correction.user_id) && (
              <Tip label="Вернуть ответ модели">
                <LinkButton
                  variant="secondary"
                  size="xs"
                  leadingIcon={Undo2}
                  disabled={isBusy}
                  onClick={() => void withdraw(correction.id)}
                >
                  Отозвать
                </LinkButton>
              </Tip>
            )}
          </div>
          {correction.model_status && (
            <p className="mt-0.5 text-zinc-500">
              Модель: «{complianceLabel(correction.model_status)}»
              {correction.model_explanation ? ` — ${correction.model_explanation}` : ""}
            </p>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-1.5">
        {readOnly ? (
          <span
            className="flex items-center gap-1 text-[11px] text-zinc-600"
            title="Исправление вердикта уходит модели прецедентом — его даёт тендерный специалист"
          >
            <Lock size={11} />
            Только просмотр
          </span>
        ) : (
        <>
        <Tip label={myAgreement ? "Снять согласие" : "Вердикт верный"}>
          <Button
            variant="secondary"
            size="xs"
            leadingIcon={ThumbsUp}
            aria-pressed={Boolean(myAgreement)}
            disabled={isBusy}
            onClick={() => void (myAgreement ? withdraw(myAgreement.id) : send({ kind: "agree" }))}
            className={myAgreement ? "bg-emerald-500/15 text-emerald-300" : undefined}
          >
            Согласен
          </Button>
        </Tip>
        <Tip label="Исправить вердикт">
          <Button
            variant="secondary"
            size="xs"
            leadingIcon={ThumbsDown}
            aria-expanded={formOpen}
            disabled={isBusy}
            onClick={() => setFormOpen((prev) => !prev)}
            className={formOpen ? "bg-red-500/15 text-red-300" : undefined}
          >
            Не согласен
          </Button>
        </Tip>
        </>
        )}
        {isBusy && <Loader2 size={11} className="animate-spin text-zinc-500" />}
        {agreements.length > 0 && (
          <span className="ml-auto truncate text-[11px] text-zinc-600" title="Согласились с вердиктом">
            Согласны: {agreements.map((item) => item.user_name ?? "специалист").join(", ")}
          </span>
        )}
      </div>

      {formOpen && (
        <div className="mt-2 space-y-2">
          <div>
            <div className="mb-1 text-[11px] text-zinc-500">Верный вердикт</div>
            <div className="flex flex-wrap gap-1">
              {STATUSES.filter((item) => item !== entry.status).map((item) => (
                <Button
                  key={item}
                  variant={status === item ? "ghost" : "secondary"}
                  size="xs"
                  aria-pressed={status === item}
                  onClick={() => setStatus(item)}
                >
                  {complianceLabel(item)}
                </Button>
              ))}
            </div>
          </div>
          <div>
            <div className="mb-1 text-[11px] text-zinc-500">В чём ошибка модели</div>
            <div className="flex flex-wrap gap-1">
              {REASONS.map((item) => (
                <Button
                  key={item.value}
                  variant={reason === item.value ? "ghost" : "secondary"}
                  size="xs"
                  aria-pressed={reason === item.value}
                  onClick={() => setReason(item.value)}
                >
                  {item.label}
                </Button>
              ))}
            </div>
            {reasonHint && <p className="mt-1 text-[11px] text-zinc-600">{reasonHint}</p>}
          </div>
          <Textarea
            aria-label="Как на самом деле"
            value={comment}
            onChange={setComment}
            rows={2}
            autoResize
            maxRows={8}
            maxLength={2000}
            placeholder="Как на самом деле: «в списке Пирамиды 2.0 МИРТЕК-212 нет, только МИРТЕК-32»"
          />
          <div className="flex items-center gap-2">
            <Button
              size="small"
              leadingIcon={isBusy ? BusyIcon : undefined}
              disabled={isBusy || !status || !reason || comment.trim().length < 5}
              onClick={() => void send({ kind: "disagree", corrected_status: status, reason, comment })}
            >
              Исправить
            </Button>
            <Button variant="secondary" size="small" onClick={() => setFormOpen(false)}>
              Отмена
            </Button>
            <span className="text-[11px] text-zinc-600">Учтётся в похожих закупках</span>
          </div>
        </div>
      )}
      {error && <p className="mt-1.5 text-[11px] text-red-300">{error}</p>}
    </div>
  );
}
