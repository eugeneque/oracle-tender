import { Download } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { api, downloadFile } from "../../api/client";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import { InfoTip, Select } from "../board/Field";
import { EmptyState } from "../board/Surface";
import { Pagination, THead, TableFrame, Td, Th, Tr } from "../board/Table";
import { fmt } from "./format";
import { SkeletonTable } from "../board/Skeleton";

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
const PAGE = 50;
const ALL = "all";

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

  const kindOptions = data
    ? [
        { id: ALL, label: `Все причины · ${fmt(data.kinds.reduce((sum, k) => sum + k.count, 0))}` },
        ...data.kinds.filter((k) => k.kind).map((k) => ({ id: k.kind as string, label: `${k.label} · ${fmt(k.count)}` })),
      ]
    : [{ id: ALL, label: "Все причины" }];

  return (
    <div>
      <div className="mb-3 flex min-h-[2.25rem] flex-wrap items-center gap-2">
        <h2 className="text-[15px] font-semibold text-white">Журнал правок</h2>
        <InfoTip>
          Что аналитик исправил за системой и почему. Правки с причиной подсказываются ИИ при разметке того же типа и производителя. Видно только
          администратору.
        </InfoTip>
        <div className="ml-auto flex flex-wrap gap-2">
          <Select
            ariaLabel="Вид ошибки"
            className="w-64"
            value={kind || ALL}
            onChange={(v) => {
              setKind(v === ALL ? "" : v);
              setOffset(0);
            }}
            options={kindOptions}
          />
          <Button icon={Download} onClick={() => void download("xlsx")}>
            Excel
          </Button>
          <Button icon={Download} onClick={() => void download("jsonl")} title="По строке на правку — для дообучения модели">
            JSONL
          </Button>
        </div>
      </div>
      {!data ? (
        <SkeletonTable rows={8} columns={5} />
      ) : data.items.length === 0 ? (
        <EmptyState title="Правок пока нет" description="Они появятся, когда аналитик начнёт исправлять значения." />
      ) : (
        <>
          <TableFrame className="max-h-[calc(100vh-16rem)]">
            <THead>
              <tr>
                <Th className="w-36">Когда, кто</Th>
                <Th>Что</Th>
                <Th>Было → стало</Th>
                <Th>Причина</Th>
              </tr>
            </THead>
            <tbody>
              {data.items.map((item) => (
                <Tr key={item.id}>
                  <Td className="whitespace-nowrap align-top text-zinc-400">
                    {new Date(item.created_at).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" })}
                    <div className="text-xs text-zinc-500">{item.user ?? "—"}</div>
                  </Td>
                  <Td className="align-top">
                    <div className="text-zinc-200">{ACTIONS[item.action] ?? item.action}</div>
                    <div className="break-all font-mono text-xs text-zinc-500">{item.context.raw ?? item.context.modification ?? ""}</div>
                    <div className="text-xs text-zinc-500">
                      {[item.context.manufacturer, item.context.mit_number].filter(Boolean).join(" · ")}
                      {item.context.count ? ` · поверок ${fmt(item.context.count)}` : ""}
                    </div>
                  </Td>
                  <Td className="align-top text-zinc-300">{item.summary}</Td>
                  <Td className="align-top">
                    {item.reason_label && (
                      <Chip size="sm" color="blue" className="mb-1">
                        {item.reason_label}
                      </Chip>
                    )}
                    <div className="whitespace-pre-wrap text-zinc-300">{item.reason ?? <span className="text-zinc-500">без причины (заполнено пустое)</span>}</div>
                  </Td>
                </Tr>
              ))}
            </tbody>
          </TableFrame>
          <Pagination page={Math.floor(offset / PAGE)} pageSize={PAGE} total={data.total} onPage={(p) => setOffset(p * PAGE)} />
        </>
      )}
    </div>
  );
}
