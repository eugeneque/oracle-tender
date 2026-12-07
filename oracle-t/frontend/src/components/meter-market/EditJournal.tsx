import { Download } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { api, downloadFile } from "../../api/client";
import { Panel } from "./common";
import { BUTTON } from "./ModificationForm";
import { fmt } from "./format";

/**
 * «Журнал правок» (07.12.2026, раздел 160) — только администратору: что аналитик исправила за системой, кто
 * ставил прежнее значение и почему она поменяла. Отсюда же — выгрузка для разбора и дообучения ИИ-разметки.
 */

interface EditItem {
  id: number;
  created_at: string;
  action: string;
  user: string | null;
  summary: string;
  reason: string | null;
  reason_kind: string | null;
  reason_label: string | null;
  context: { raw?: string; modification?: string; mit_number?: string; manufacturer?: string; count?: number };
}

interface Journal {
  total: number;
  items: EditItem[];
  kinds: { kind: string | null; label: string; count: number }[];
}

const ACTIONS: Record<string, string> = {
  variant_smart: "ПП 890 обозначения",
  variant_interface: "Интерфейс обозначения",
  variant_map: "Привязка к модификации",
  modification: "Модификация",
  modification_create: "Новая модификация",
  code_entry_add: "Код добавлен",
  code_entry_edit: "Код изменён",
  code_entry_delete: "Код удалён",
  type: "Тип СИ",
  type_smart: "ПП 890 всего типа",
  attribute_confirm: "ИИ подтверждён",
  attribute_reject: "ИИ отклонён",
};
const PAGE = 100;

export function EditJournal({ fail }: { fail: (err: unknown, fallback: string) => void }) {
  const [kind, setKind] = useState<string>("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<Journal | null>(null);
  // `fail` пересоздаётся на каждом рендере справочника — в ref, иначе ошибка загрузки перезапускала бы загрузку.
  const failRef = useRef(fail);
  failRef.current = fail;

  const load = useCallback(() => {
    const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    if (kind) params.set("kind", kind);
    api.get<Journal>(`/meter-market/edits?${params}`).then(setData).catch((err) => failRef.current(err, "Не удалось загрузить журнал правок"));
  }, [kind, offset]);
  useEffect(load, [load]);

  const download = (format: "xlsx" | "jsonl") =>
    downloadFile(`/meter-market/edits/export?format=${format}`, `Правки рынка ПУ.${format}`).catch((err) =>
      fail(err, "Не удалось выгрузить журнал"),
    );

  return (
    <Panel
      title="Журнал правок"
      subtitle="Что аналитик исправил за системой и почему. Правки с причиной подсказываются ИИ при разметке того же типа и производителя. Видно только администратору."
      actions={
        <div className="flex gap-2">
          <button type="button" className={BUTTON} onClick={() => void download("xlsx")}>
            <Download size={12} /> Excel
          </button>
          <button type="button" className={BUTTON} onClick={() => void download("jsonl")} title="По строке на правку — для дообучения модели">
            <Download size={12} /> JSONL
          </button>
        </div>
      }
    >
      {data && data.kinds.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-1.5">
          <button
            type="button"
            className={`rounded-full border px-2.5 py-1 text-xs ${!kind ? "border-indigo-400/60 bg-indigo-500/15 text-indigo-100" : "border-white/10 text-zinc-400"}`}
            onClick={() => { setKind(""); setOffset(0); }}
          >
            Все · {fmt(data.kinds.reduce((sum, k) => sum + k.count, 0))}
          </button>
          {data.kinds.filter((k) => k.kind).map((k) => (
            <button
              key={k.kind}
              type="button"
              className={`rounded-full border px-2.5 py-1 text-xs ${kind === k.kind ? "border-indigo-400/60 bg-indigo-500/15 text-indigo-100" : "border-white/10 text-zinc-400"}`}
              onClick={() => { setKind(k.kind ?? ""); setOffset(0); }}
            >
              {k.label} · {fmt(k.count)}
            </button>
          ))}
        </div>
      )}
      {!data ? (
        <p className="py-6 text-center text-sm text-zinc-600">Загружаю…</p>
      ) : data.items.length === 0 ? (
        <p className="py-6 text-center text-sm text-zinc-500">Правок пока нет — они появятся, когда аналитик начнёт исправлять значения.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-white/[0.06]">
          <table className="w-full min-w-[900px] text-xs">
            <thead className="text-zinc-500">
              <tr>
                <th className="px-3 py-1.5 text-left font-medium">Когда, кто</th>
                <th className="px-3 py-1.5 text-left font-medium">Что</th>
                <th className="px-3 py-1.5 text-left font-medium">Было → стало</th>
                <th className="px-3 py-1.5 text-left font-medium">Причина</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => (
                <tr key={item.id} className="border-t border-white/[0.05] align-top">
                  <td className="whitespace-nowrap px-3 py-2 text-zinc-400">
                    {new Date(item.created_at).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" })}
                    <div className="text-zinc-600">{item.user ?? "—"}</div>
                  </td>
                  <td className="px-3 py-2">
                    <div className="text-zinc-300">{ACTIONS[item.action] ?? item.action}</div>
                    <div className="break-all font-mono text-[11px] text-zinc-500">
                      {item.context.raw ?? item.context.modification ?? ""}
                    </div>
                    <div className="text-[11px] text-zinc-600">
                      {[item.context.manufacturer, item.context.mit_number].filter(Boolean).join(" · ")}
                      {item.context.count ? ` · поверок ${fmt(item.context.count)}` : ""}
                    </div>
                  </td>
                  <td className="px-3 py-2 text-zinc-300">{item.summary}</td>
                  <td className="px-3 py-2">
                    {item.reason_label && <span className="mb-1 inline-block rounded bg-indigo-500/10 px-1.5 py-0.5 text-[11px] text-indigo-200">{item.reason_label}</span>}
                    <div className="whitespace-pre-wrap text-zinc-300">{item.reason ?? <span className="text-zinc-600">без причины (заполнено пустое)</span>}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && data.total > PAGE && (
        <div className="mt-2 flex items-center justify-between text-xs text-zinc-500">
          <span>{fmt(offset + 1)}–{fmt(Math.min(offset + PAGE, data.total))} из {fmt(data.total)}</span>
          <div className="flex gap-2">
            <button type="button" className={BUTTON} disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Назад</button>
            <button type="button" className={BUTTON} disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Дальше</button>
          </div>
        </div>
      )}
    </Panel>
  );
}
