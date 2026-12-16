import { useState } from "react";
import { MessageSquare, PencilLine, Send } from "lucide-react";

import { Button } from "@/components/base/buttons/button";
import { Textarea } from "@/components/base/textarea/textarea";
import { BusyIcon } from "../board/BusyIcon";

import type { TenderHistoryEntry } from "../../api/types";
import { formatDateTime, relevanceLabel, tenderTypeLabel } from "../../utils/format";
import { SkeletonList } from "../board/Skeleton";

/** Значение поля в человеческом виде: в истории хранятся коды (`supply_only`, `confirmed`),
 * а читать ленту должен человек. */
function displayValue(fieldName: string | null, value: string | null): string {
  if (!value) return "—";
  if (fieldName === "tender_type") return tenderTypeLabel(value) ?? value;
  if (fieldName === "relevance_status") return relevanceLabel(value);
  return value;
}

export function TenderHistoryTab({
  entries,
  onComment,
}: {
  entries: TenderHistoryEntry[] | null;
  /** Нет — комментировать нельзя (менеджер, раздел 197): лента только для чтения. */
  onComment?: (text: string) => Promise<void>;
}) {
  const [text, setText] = useState("");
  const [isSending, setIsSending] = useState(false);

  const submit = async () => {
    if (!text.trim() || !onComment) return;
    setIsSending(true);
    try {
      await onComment(text.trim());
      setText("");
    } finally {
      setIsSending(false);
    }
  };

  return (
    <div>
      {onComment && (
      <div className="mb-4 flex items-start gap-2">
        <Textarea
          aria-label="Комментарий к тендеру"
          value={text}
          onChange={setText}
          rows={2}
          autoResize
          maxRows={10}
          placeholder="Комментарий к тендеру…"
          className="min-w-0 flex-1"
        />
        <Button leadingIcon={isSending ? BusyIcon : Send} disabled={isSending || !text.trim()} onClick={() => void submit()}>
          Добавить
        </Button>
      </div>
      )}

      {entries === null ? (
        <SkeletonList rows={5} />
      ) : entries.length === 0 ? (
        <div className="rounded-xl border border-dashed border-white/10 p-6 text-center text-sm text-zinc-500">
          Изменений пока не было.
        </div>
      ) : (
        <div className="space-y-2">
          {entries.map((entry) => (
            <div
              key={entry.id}
              className="rounded-lg border border-white/[0.08] bg-white/[0.02] px-3 py-2.5"
            >
              <div className="mb-1 flex items-center gap-2 text-[11px] text-zinc-600">
                {entry.kind === "comment" ? (
                  <MessageSquare size={12} className="text-indigo-400" />
                ) : (
                  <PencilLine size={12} className="text-zinc-500" />
                )}
                <span className="text-zinc-400">{entry.user_name ?? "Система"}</span>
                <span>{formatDateTime(entry.created_at)}</span>
              </div>
              {entry.kind === "comment" ? (
                <p className="whitespace-pre-line text-sm text-zinc-200">{entry.comment}</p>
              ) : (
                <p className="text-sm text-zinc-300">
                  <span className="text-zinc-500">{entry.field_label ?? entry.field_name}: </span>
                  <span className="text-zinc-500 line-through">
                    {displayValue(entry.field_name, entry.old_value)}
                  </span>
                  <span className="text-zinc-600"> → </span>
                  <span>{displayValue(entry.field_name, entry.new_value)}</span>
                </p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
