import { Check, Pencil, X } from "lucide-react";

import { ApiError, api } from "../../api/client";
import type { MarketAttributeMetadata } from "../../api/types";
import { withReason } from "./reasonPrompt";

const SOURCE = { script: "скрипт", ai: "ИИ", manual: "вручную", import: "Excel" } as const;

export function AttributeCell({
  modificationId,
  field,
  value,
  metadata,
  canEdit,
  onEdit,
  onDone,
  onError,
  editTitle = "Изменить у модификации — значение сменится у всех её обозначений",
}: {
  modificationId: number;
  field: string;
  value: string;
  metadata?: MarketAttributeMetadata;
  canEdit: boolean;
  onEdit: () => void;
  onDone: (message: string) => void;
  onError: (err: unknown, fallback: string) => void;
  editTitle?: string;
}) {
  const pending = metadata?.status === "pending";
  const unresolved = metadata?.status === "unresolved";
  const act = async (action: "confirm" | "reject") => {
    try {
      const done = await withReason("Почему отклоняете предложение ИИ?", (reason) =>
        api.post(`/meter-market/modifications/${modificationId}/attributes/${field}/${action}`, reason ?? {}));
      if (done === null) return;
      onDone(action === "confirm" ? `«${value}» подтверждено аналитиком` : `Предложение ИИ для поля «${field}» отклонено`);
    } catch (err) {
      onError(err instanceof ApiError ? err : new Error("Не удалось сохранить решение"), "Не удалось сохранить решение");
    }
  };
  // 07.12.2026 (раздел 162): ячейка в одну строку — значение, источник мелко, действия по наведению. Основание ИИ —
  // во всплывающей подсказке; подтвердить/отклонить — две иконки рядом со значением.
  const basis = metadata
    ? [metadata.reason, ...metadata.evidence.map((e) => [e.code, e.page && `лист ${e.page}`, e.quote].filter(Boolean).join(" · "))]
        .filter(Boolean)
        .join("\n")
    : "";
  return (
    <div
      className={`group inline-flex max-w-full items-center gap-1.5 whitespace-nowrap rounded-md px-1.5 py-0.5 ${pending ? "bg-amber-400/10 text-amber-200" : unresolved ? "text-zinc-500" : ""}`}
      title={basis || undefined}
    >
      <CellValue value={value} />
      {pending && <span className="text-[10px] text-amber-300">ИИ</span>}
      {unresolved && <span className="text-[10px]">не определено</span>}
      {!pending && !unresolved && metadata && <span className="text-[10px] text-zinc-600">{SOURCE[metadata.source]}</span>}
      {pending && canEdit && (
        <>
          <button type="button" className="rounded p-0.5 text-amber-300/80 hover:bg-emerald-500/15 hover:text-emerald-300" title="Подтвердить предложение ИИ" aria-label="Подтвердить предложение ИИ" onClick={() => void act("confirm")}>
            <Check size={12} />
          </button>
          <button type="button" className="rounded p-0.5 text-amber-300/80 hover:bg-red-500/15 hover:text-red-300" title="Отклонить предложение ИИ" aria-label="Отклонить предложение ИИ" onClick={() => void act("reject")}>
            <X size={12} />
          </button>
        </>
      )}
      {metadata && canEdit && (
        <button type="button" className="text-zinc-600 opacity-0 transition-opacity hover:text-zinc-300 focus-visible:opacity-100 group-hover:opacity-100" title={editTitle} aria-label={editTitle} onClick={onEdit}>
          <Pencil size={11} />
        </button>
      )}
    </div>
  );
}

/** Пустое значение в таблице — тире с подсказкой: «нет данных» в каждой ячейке раздувало строки вдвое (раздел 162). */
export function CellValue({ value }: { value: string }) {
  if (value === "нет данных" || value === "н/д")
    return (
      <span className="text-zinc-600" title={value === "н/д" ? "н/д — кода интерфейса в обозначении нет" : "нет данных"}>
        —
      </span>
    );
  return <span className="whitespace-normal">{value}</span>;
}
