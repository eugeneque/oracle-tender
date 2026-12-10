import { Sparkles } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { api } from "../../api/client";
import type { MarketType } from "../../api/types";
import { Button } from "../board/Button";
import { Checkbox, InfoTip, Select } from "../board/Field";
import { SearchField } from "../board/SearchField";
import { EmptyState } from "../board/Surface";
import { Pagination, SelectionBar, TableFrame, THead, Td, Th, Tr } from "../board/Table";
import { CatalogJobs } from "./CatalogJobs";
import { PAGE_SIZE, clampPage, fmt, pageSlice } from "./format";
import { useCatalogJobs } from "./useCatalogJobs";
import { withReason } from "./reasonPrompt";
import { SkeletonTable } from "../board/Skeleton";

interface Props {
  canEdit: boolean;
  report: (message: string) => void;
  fail: (err: unknown, fallback: string) => void;
}

const DECISIONS = [
  { id: "new", label: "На решении" },
  { id: "included", label: "В отчёте" },
  { id: "excluded", label: "Не в отчёте" },
] as const;

/**
 * «Новые типы» — типы СИ, впервые встреченные в поверках. 07.12.2026 (раздел 163): таблица BoardUI, решение по
 * типу — выпадающим списком в строке (одно действие — один щелчок), ИИ-разметка выбранных — полоса снизу.
 */
export function NewTypesTable({ canEdit, report, fail }: Props) {
  const [types, setTypes] = useState<MarketType[] | null>(null);
  const [draft, setDraft] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [page, setPage] = useState(0);
  useEffect(() => setPage(0), [search]);
  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(draft.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [draft]);
  const load = useCallback(() => {
    const params = new URLSearchParams({ review_status: "new" });
    if (search) params.set("search", search);
    api.get<MarketType[]>(`/meter-market/types?${params}`).then(setTypes).catch((err) => fail(err, "Не удалось загрузить новые типы"));
  }, [search, fail]);
  useEffect(load, [load]);
  const { visible: jobs, startJob, cancelJob, dismiss: dismissJob, hasRunning } = useCatalogJobs(load, fail);
  const ids = (types ?? []).map((type) => type.id);
  // Флажок в шапке — про видимую страницу (как в почте): «Разметить все новые» отдельной кнопкой берёт весь список.
  const pageRows = pageSlice(types ?? [], page);
  const pageIds = pageRows.map((type) => type.id);
  const allSelected = pageIds.length > 0 && pageIds.every((id) => selected.has(id));
  const togglePage = () =>
    setSelected((current) => {
      const next = new Set(current);
      for (const id of pageIds) {
        if (allSelected) next.delete(id);
        else next.add(id);
      }
      return next;
    });
  const decide = async (type: MarketType, status: MarketType["review_status"]) => {
    if (status === type.review_status) return;
    try {
      const done = await withReason(`Почему меняете решение по типу ${type.mit_number}?`, (reason) =>
        api.patch(`/meter-market/types/${type.id}`, { review_status: status, ...reason }));
      if (done === null) return;
      report(`${type.mit_number}: ${status === "included" ? "включён в отчёт" : status === "excluded" ? "исключён из отчёта" : "возвращён на решение"}`);
      load();
    } catch (err) {
      fail(err, "Не удалось сохранить решение по типу");
    }
  };
  const toggle = (id: number) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <SearchField className="min-w-[16rem] flex-1" label="Поиск по новым типам" placeholder="ГРСИ, обозначение, производитель" value={draft} onChange={setDraft} />
        <span className="flex items-center gap-1 text-[13px] text-zinc-400">
          Новых типов: {types ? fmt(types.length) : "…"}
          <InfoTip>Сначала разметьте характеристики (ИИ или вручную в «Приборах»), затем решите, включать ли тип в отчёт.</InfoTip>
        </span>
        <Button variant="primary" icon={Sparkles} disabled={!canEdit || hasRunning || ids.length === 0} onClick={() => void startJob("/meter-market/types/markup", { type_ids: ids })}>
          Разметить все новые
        </Button>
      </div>
      <CatalogJobs jobs={jobs} onCancel={cancelJob} onDismiss={dismissJob} />
      {!types ? (
        <SkeletonTable rows={8} columns={5} />
      ) : types.length === 0 ? (
        <EmptyState title="Новых типов нет" description="Они появятся после ночной загрузки, если в поверках встретится незнакомый тип." />
      ) : (
        <TableFrame className="max-h-[calc(100vh-16rem)]">
          <THead>
            <tr>
              <Th className="w-10 !pr-0">
                <Checkbox ariaLabel="Выбрать типы на странице" isSelected={allSelected} isIndeterminate={!allSelected && pageIds.some((id) => selected.has(id))} onChange={togglePage} />
              </Th>
              <Th>Тип</Th>
              <Th>Производитель</Th>
              <Th align="right">Поверок</Th>
              <Th align="right">Модификаций</Th>
              <Th align="right">Не размечено</Th>
              <Th className="w-44">Решение</Th>
            </tr>
          </THead>
          <tbody>
            {pageRows.map((type) => (
              <Tr key={type.id} selected={selected.has(type.id)}>
                <Td className="w-10 !pr-0">
                  <Checkbox ariaLabel={`Выбрать ${type.mit_number}`} isSelected={selected.has(type.id)} onChange={() => toggle(type.id)} />
                </Td>
                <Td className="max-w-[24rem]">
                  <span className="block truncate text-zinc-100">{type.notation ?? type.mit_number}</span>
                  <span className="block truncate text-xs text-zinc-500">
                    {type.mit_number}
                    {type.title ? ` · ${type.title}` : ""}
                  </span>
                </Td>
                <Td className="text-zinc-300">{type.manufacturer ?? "не указан"}</Td>
                <Td align="right">{fmt(type.count)}</Td>
                <Td align="right" className="text-zinc-400">{type.modifications}</Td>
                <Td align="right" className={type.unmapped ? "text-amber-300" : "text-zinc-500"}>{type.unmapped}</Td>
                <Td className="w-44">
                  <Select
                    size="sm"
                    ariaLabel={`Решение по типу ${type.mit_number}`}
                    isDisabled={!canEdit}
                    value={type.review_status}
                    onChange={(v) => void decide(type, v)}
                    options={DECISIONS.map((d) => ({ id: d.id, label: d.label }))}
                  />
                </Td>
              </Tr>
            ))}
          </tbody>
        </TableFrame>
      )}
      {types && <Pagination page={clampPage(page, types.length)} pageSize={PAGE_SIZE} total={types.length} onPage={setPage} />}
      <SelectionBar count={selected.size} noun="типов" onClear={() => setSelected(new Set())}>
        <Button size="sm" variant="primary" icon={Sparkles} disabled={!canEdit || hasRunning} onClick={() => void startJob("/meter-market/types/markup", { type_ids: [...selected] })}>
          Разметить ИИ
        </Button>
      </SelectionBar>
    </div>
  );
}
