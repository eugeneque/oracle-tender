import { CheckCircle2, Lock, MessageSquareX, Replace } from "lucide-react";

import type { AiFeedback } from "../../api/types";
import { formatDateTime } from "../../utils/format";
import { PersonAvatar } from "../board/Avatar";

/**
 * Ответ менеджера на заключение ИИ до проверки и после неё (15.12.2026, раздел 197).
 *
 * Пока ответ на валидации, остальные видят его размытым под замочком с подписью «Ответ от
 * {аватар} {имя} на валидации»: текст ещё не решение команды, но то, что ответ уже написан, видно —
 * второй менеджер не пишет параллельный. Автор видит свой текст, администратор проверяет его на
 * странице «Тендеры → Ответы».
 */

/** Статусы ответов, которые модель не видела и не увидит — им не место в «Замечании специалиста». */
export const HIDDEN_FROM_MODEL: AiFeedback["status"][] = ["awaiting_review", "rejected", "replaced"];

export function LockedAnswer({ item, hint }: { item: AiFeedback; hint?: string }) {
  return (
    <div className="relative overflow-hidden rounded-lg border border-white/[0.08] bg-white/[0.02]">
      <p
        aria-hidden
        className="select-none whitespace-pre-line px-3 py-2.5 text-sm leading-relaxed text-zinc-300 blur-[5px]"
      >
        {item.text || (item.kind === "agree" ? "Согласен с заключением ИИ" : "Не согласен с заключением ИИ")}
      </p>
      <div className="absolute inset-0 flex flex-wrap items-center justify-center gap-2 bg-zinc-950/40 px-3 text-xs text-zinc-200">
        <Lock size={13} className="shrink-0 text-amber-300" />
        <span>Ответ от</span>
        <span className="inline-flex items-center gap-1.5 font-medium">
          <PersonAvatar
            size="xs"
            person={{ user_id: item.user_id, name: item.user_name, has_avatar: Boolean(item.user_has_avatar) }}
          />
          {item.user_name ?? "менеджера"}
        </span>
        <span>на валидации</span>
        {hint && <span className="basis-full text-center text-[11px] text-zinc-400">{hint}</span>}
      </div>
    </div>
  );
}

const OUTCOME: Record<string, { label: string; tone: string; icon: typeof CheckCircle2 }> = {
  accepted: { label: "Принят", tone: "text-emerald-300", icon: CheckCircle2 },
  edited: { label: "Принят с правкой", tone: "text-emerald-300", icon: CheckCircle2 },
  rejected: { label: "Отклонён", tone: "text-red-300", icon: MessageSquareX },
  replaced: { label: "Заменён ответом администратора", tone: "text-zinc-400", icon: Replace },
};

/** Строка «Ответ менеджера · Принят · {аватар} Иванов, 15.12 14:02» и причина. */
export function ReviewVerdict({ item }: { item: AiFeedback }) {
  if (!item.needs_review) return null;
  if (item.status === "awaiting_review") {
    return (
      <div className="mt-2 flex items-center gap-1.5 text-[11px] text-amber-300">
        <Lock size={11} />
        Ответ менеджера — на валидации у администратора, модели не передан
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
      {item.review_note && <p className="text-zinc-400">Комментарий администратора: {item.review_note}</p>}
    </div>
  );
}
