import type { ReactNode } from "react";
import { CheckCircle2, Lock, MessageSquareX, Replace, ThumbsDown, ThumbsUp } from "lucide-react";

import { Chip } from "@/components/base/badges/chip";

import type { AiFeedback } from "../../api/types";
import { formatDateTime } from "../../utils/format";
import { PersonAvatar } from "../board/Avatar";

/**
 * Ответ менеджера на заключение ИИ до проверки и после неё (15.12.2026, раздел 197).
 *
 * Пока ответ на валидации, он виден в карточке закупки блоком во всю ширину: сверху — кто ответил, когда,
 * «согласен / не согласен» и «на валидации», ниже — текст. Проверяющему (администратор, тендерный
 * специалист) текст показывается сразу — чтобы решить, не уходя со страницы, нужно ли вообще открывать
 * «Тендеры → Ответы» (16.12.2026, раздел 207); остальным — размытым: это ещё не решение команды, но
 * видно, что ответ уже написан, и второй менеджер не пишет параллельный. Автор видит свой текст.
 */

/** Статусы ответов, которые модель не видела и не увидит — им не место в «Замечании специалиста». */
export const HIDDEN_FROM_MODEL: AiFeedback["status"][] = ["awaiting_review", "rejected", "replaced"];

export function LockedAnswer({
  item,
  hint,
  reveal = false,
  action,
}: {
  item: AiFeedback;
  hint?: ReactNode;
  /** Показать текст (проверяющему); без него — размыт. */
  reveal?: boolean;
  /** Действие под ответом — например, «Проверить в «Ответах»». */
  action?: ReactNode;
}) {
  const disagree = item.kind === "disagree";
  const text = item.text || (disagree ? "Не согласен с заключением ИИ" : "Согласен с заключением ИИ");
  return (
    <div className="w-full rounded-xl border border-amber-400/20 bg-amber-400/[0.04] px-4 py-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
        <PersonAvatar
          size="sm"
          person={{ user_id: item.user_id, name: item.user_name, has_avatar: Boolean(item.user_has_avatar) }}
        />
        <span className="text-sm font-medium text-zinc-100">{item.user_name ?? "Менеджер"}</span>
        <span className="text-xs tabular-nums text-zinc-500">{formatDateTime(item.created_at)}</span>
        <Chip variant="caption" color={disagree ? "rose" : "lime"} className="gap-1">
          {disagree ? <ThumbsDown size={12} aria-hidden /> : <ThumbsUp size={12} aria-hidden />}
          {disagree ? "Не согласен" : "Согласен"}
        </Chip>
        <Chip variant="caption" color="yellow" className="gap-1">
          <Lock size={12} aria-hidden />
          На валидации
        </Chip>
      </div>
      {reveal ? (
        <p className="mt-2 whitespace-pre-line text-sm leading-relaxed text-zinc-200">{text}</p>
      ) : (
        <p aria-hidden className="mt-2 select-none whitespace-pre-line text-sm leading-relaxed text-zinc-300 blur-[5px]">
          {text}
        </p>
      )}
      {(action || hint) && (
        <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2">
          {action}
          {hint && <span className="text-xs text-zinc-400">{hint}</span>}
        </div>
      )}
    </div>
  );
}

const OUTCOME: Record<string, { label: string; tone: string; icon: typeof CheckCircle2 }> = {
  accepted: { label: "Принят", tone: "text-emerald-300", icon: CheckCircle2 },
  edited: { label: "Принят с правкой", tone: "text-emerald-300", icon: CheckCircle2 },
  rejected: { label: "Отклонён", tone: "text-red-300", icon: MessageSquareX },
  replaced: { label: "Заменён ответом проверяющего", tone: "text-zinc-400", icon: Replace },
};

/** Строка «Ответ менеджера · Принят · {аватар} Иванов, 15.12 14:02» и причина. */
export function ReviewVerdict({ item }: { item: AiFeedback }) {
  if (!item.needs_review) return null;
  if (item.status === "awaiting_review") {
    return (
      <div className="mt-2 flex items-center gap-1.5 text-[11px] text-amber-300">
        <Lock size={11} />
        Ответ менеджера — на валидации у проверяющего, модели не передан
      </div>
    );
  }
  const outcome = OUTCOME[item.review_outcome ?? "accepted"] ?? OUTCOME.accepted;
  const Icon = outcome.icon;
  return (
    <div className="mt-2 space-y-1 text-[11px]">
      <div className="flex flex-wrap items-center gap-1.5 text-zinc-500">
        <span>Ответ менеджера ·</span>
        <span className={`inline-flex items-center gap-1 ${outcome.tone}`}>
          <Icon size={11} />
          {outcome.label}
        </span>
        {item.reviewed_by_name && (
          <span className="inline-flex items-center gap-1">
            ·
            <PersonAvatar
              size="xs"
              person={{
                user_id: item.reviewed_by_id ?? null,
                name: item.reviewed_by_name,
                has_avatar: Boolean(item.reviewed_by_has_avatar),
              }}
            />
            {item.reviewed_by_name}
            {item.reviewed_at ? `, ${formatDateTime(item.reviewed_at)}` : ""}
          </span>
        )}
      </div>
      {item.original_text && (
        <p className="text-zinc-500">
          Менеджер писал: <span className="text-zinc-400 line-through decoration-zinc-600">{item.original_text}</span>
        </p>
      )}
      {item.review_note && <p className="text-zinc-400">Комментарий проверяющего: {item.review_note}</p>}
    </div>
  );
}
