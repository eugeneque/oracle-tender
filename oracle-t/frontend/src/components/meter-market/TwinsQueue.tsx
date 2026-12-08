import { Check, EyeOff, GitCompareArrows, Link2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { api } from "../../api/client";
import type { MarketTwinField, MarketTwinGroup } from "../../api/types";
import { Banner, EmptyState } from "../board/Surface";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import { Drawer, DrawerBody, DrawerHeader, DrawerSection } from "../board/Drawer";
import { Input } from "../board/Field";
import { Pagination, TableFrame, THead, Td, Th, Tr } from "../board/Table";
import { cx } from "../board/cx";
import { NO_RIGHT } from "./ModificationForm";
import { PAGE_SIZE, clampPage, fmt, pageSlice } from "./format";
import { withReason } from "./reasonPrompt";

/**
 * «Расхождения» (08.12.2026, раздел 166): одно и то же обозначение — разные значения в отчёте.
 *
 * Коллега находила такие ошибки глазами («…LM1-C» без mod рядом с тремя «…LM(1)-C» с mod). Очередь собирает
 * написания одного типа, совпадающие с точностью до пробелов, скобок, точек и кириллицы/латиницы, у которых
 * интерфейс, исполнение, тип ПУ или ПП 890 различаются. Сверху — где под вопросом больше всего поверок.
 * Большинство не всегда право, поэтому образец выбирает человек: «как здесь» — и одной кнопкой всем.
 */

type Fail = (err: unknown, fallback: string) => void;

const SOURCE: Record<string, string> = {
  manual: "вручную", ai: "ИИ", script: "скрипт", import: "Excel", rule: "по коду", code: "по коду", mod: "из модификации", gisp: "ГИСП",
};
const FIELD_TITLE: Record<MarketTwinField, string> = { interface: "Интерфейс", design: "Исполнение", phase: "Тип ПУ", smart_890: "ПП 890" };

export function TwinsQueue({ canEdit, report, fail }: { canEdit: boolean; report: (m: string) => void; fail: Fail }) {
  const [data, setData] = useState<{ items: MarketTwinGroup[]; total: number } | null>(null);
  const [openKey, setOpenKey] = useState<string | null>(null);
  const [lastOpen, setLastOpen] = useState<MarketTwinGroup | null>(null);
  const [page, setPage] = useState(0);
  const load = useCallback(() => {
    api
      .get<{ items: MarketTwinGroup[]; total: number }>("/meter-market/twins")
      .then(setData)
      .catch((err) => fail(err, "Не удалось загрузить расхождения"));
  }, [fail]);
  useEffect(load, [load]);
  const keyOf = (g: MarketTwinGroup) => `${g.type_id}:${g.key}`;
  const open = data?.items.find((g) => keyOf(g) === openKey) ?? null;
  if (open && open !== lastOpen) setLastOpen(open);
  const done = (message: string) => {
    report(message);
    setOpenKey(null);
    load();
  };
  if (!data) return <div className="py-16 text-center text-sm text-zinc-500">Ищу расхождения…</div>;
  if (data.items.length === 0)
    return (
      <EmptyState
        icon={Check}
        title="Расхождений нет"
        description="Одинаковые обозначения (с точностью до пробелов, скобок и букв) получают в отчёте одинаковые значения."
      />
    );
  return (
    <>
      <p className="mb-3 text-[13px] text-zinc-400">
        {fmt(data.total)} обозначений написаны по-разному, но это один прибор, а значения в отчёте у них разные. Сверху — где под вопросом больше поверок.
      </p>
      <TableFrame className="max-h-[calc(100vh-16rem)]">
        <THead>
          <tr>
            <Th>Обозначение</Th>
            <Th>Тип</Th>
            <Th>Что различается</Th>
            <Th align="right">Написаний</Th>
            <Th align="right">Под вопросом, поверок</Th>
          </tr>
        </THead>
        <tbody>
          {pageSlice(data.items, page).map((g) => (
            <Tr key={keyOf(g)} interactive selected={keyOf(g) === openKey} onClick={() => setOpenKey(keyOf(g))}>
              <Td className="max-w-[24rem]">
                <button
                  type="button"
                  className="block w-full truncate text-left font-mono text-[13px] text-zinc-100 outline-none focus-visible:ring-2 focus-visible:ring-indigo-400/70"
                  onClick={(e) => {
                    e.stopPropagation();
                    setOpenKey(keyOf(g));
                  }}
                >
                  {g.variants[0].raw}
                </button>
              </Td>
              <Td className="max-w-[16rem] truncate text-zinc-400">
                {g.notation ?? g.mit_number} · {g.manufacturer ?? "—"}
              </Td>
              <Td>
                <span className="flex flex-wrap gap-1">
                  {g.field_titles.map((t) => (
                    <Chip key={t} color="amber">
                      {t}
                    </Chip>
                  ))}
                </span>
              </Td>
              <Td align="right" className="text-zinc-400">{g.variants.length}</Td>
              <Td align="right" className="text-zinc-200">{fmt(g.at_stake)}</Td>
            </Tr>
          ))}
        </tbody>
      </TableFrame>
      <Pagination page={clampPage(page, data.items.length)} pageSize={PAGE_SIZE} total={data.items.length} onPage={setPage} />
      <Drawer isOpen={open !== null} onOpenChange={(v) => !v && setOpenKey(null)} size="xl" label="Расхождение у одинаковых обозначений">
        {lastOpen && <TwinCard key={keyOf(lastOpen)} group={lastOpen} canEdit={canEdit} fail={fail} onDone={done} onClose={() => setOpenKey(null)} />}
      </Drawer>
    </>
  );
}

function TwinCard({
  group,
  canEdit,
  fail,
  onDone,
  onClose,
}: {
  group: MarketTwinGroup;
  canEdit: boolean;
  fail: Fail;
  onDone: (message: string) => void;
  onClose: () => void;
}) {
  // Образец — по умолчанию самое массовое написание; человек может выбрать другое («большинство не всегда право»).
  const [sampleId, setSampleId] = useState(group.variants[0].id);
  const [busy, setBusy] = useState<string | null>(null);
  const [dismissReason, setDismissReason] = useState("");
  const sample = group.variants.find((v) => v.id === sampleId) ?? group.variants[0];
  const mods = new Set(group.variants.map((v) => v.modification_id));
  const align = async (field: "interface" | "smart_890" | "modification", what: string) => {
    setBusy(field);
    try {
      const result = await withReason(`Почему у этих обозначений ${what} должно быть как у «${sample.raw}»?`, (reason) =>
        api.post<{ changed: number; value: string }>("/meter-market/twins/align", {
          type_id: group.type_id,
          key: group.key,
          field,
          source_variant_id: sample.id,
          ...reason,
        }));
      if (result === null) return;
      onDone(`${what[0].toUpperCase()}${what.slice(1)} «${result.value}» — у ${result.changed} обозначений (решение аналитика)`);
    } catch (err) {
      fail(err, "Не удалось выровнять значения");
    } finally {
      setBusy(null);
    }
  };
  const dismiss = async () => {
    setBusy("dismiss");
    try {
      await api.post("/meter-market/twins/dismiss", { type_id: group.type_id, key: group.key, reason: dismissReason.trim() });
      onDone("Расхождение отмечено как настоящее — вернётся, если значения изменятся");
    } catch (err) {
      fail(err, "Не удалось скрыть расхождение");
    } finally {
      setBusy(null);
    }
  };
  const differs = (field: MarketTwinField) => group.fields.includes(field);
  const derived = differs("design") || differs("phase");
  return (
    <>
      <DrawerHeader title={<span className="font-mono">{sample.raw}</span>} description={[group.mit_number, group.notation, group.manufacturer].filter(Boolean).join(" · ")} onClose={onClose}>
        <Chip>поверок под вопросом {fmt(group.at_stake)}</Chip>
        {!group.in_report && <Chip>тип не в отчёте</Chip>}
      </DrawerHeader>
      <DrawerBody>
        <div className="mb-6">
          <Banner tone="warn" icon={GitCompareArrows} title={`Различается: ${group.field_titles.join(", ").toLowerCase()}`}>
            Обозначения ниже отличаются только пробелами, скобками, точками или кириллицей/латиницей — это один прибор. Выберите
            написание со значениями, которые верны, и поставьте их остальным.
          </Banner>
        </div>
        <DrawerSection title="Написания — отметьте образец">
          <TableFrame>
            <THead>
              <tr>
                <Th className="w-8">{""}</Th>
                <Th>Обозначение</Th>
                {group.fields.map((f) => (
                  <Th key={f}>{FIELD_TITLE[f]}</Th>
                ))}
                <Th>Модификация</Th>
                <Th align="right">Поверок</Th>
              </tr>
            </THead>
            <tbody>
              {group.variants.map((v) => (
                <Tr key={v.id} interactive selected={v.id === sampleId} onClick={() => setSampleId(v.id)}>
                  <Td>
                    <input type="radio" name={`twin-sample-${group.key}`} checked={v.id === sampleId} onChange={() => setSampleId(v.id)} aria-label={`Образец: ${v.raw}`} />
                  </Td>
                  <Td className="max-w-[18rem] break-all font-mono text-[12px] text-zinc-100">{v.raw}</Td>
                  {group.fields.map((f) => (
                    <Td key={f} className={cx(v.values[f].value !== sample.values[f].value ? "text-amber-300" : "text-zinc-200")}>
                      {v.values[f].label}
                      {v.values[f].source && <span className="ml-1 text-[11px] text-zinc-500">{SOURCE[v.values[f].source ?? ""] ?? v.values[f].source}</span>}
                    </Td>
                  ))}
                  <Td className={cx("max-w-[14rem] truncate", v.modification_id !== sample.modification_id ? "text-amber-300" : "text-zinc-400")}>
                    {v.modification ?? "не размечено"}
                  </Td>
                  <Td align="right" className="text-zinc-400">{fmt(v.count)}</Td>
                </Tr>
              ))}
            </tbody>
          </TableFrame>
        </DrawerSection>
        <DrawerSection title="Поставить всем, как у образца">
          {!canEdit ? (
            <p className="text-[13px] text-zinc-500">{NO_RIGHT} — у вас просмотр.</p>
          ) : (
            <div className="flex flex-wrap gap-2">
              {differs("interface") && (
                <Button variant="primary" busy={busy === "interface"} disabled={busy !== null} onClick={() => void align("interface", "интерфейс")}>
                  Интерфейс «{sample.values.interface.label}» всем
                </Button>
              )}
              {differs("smart_890") && (
                <Button variant="primary" busy={busy === "smart_890"} disabled={busy !== null} onClick={() => void align("smart_890", "ПП 890")}>
                  ПП 890 «{sample.values.smart_890.label}» всем
                </Button>
              )}
              {mods.size > 1 && sample.modification_id !== null && (
                <Button icon={Link2} busy={busy === "modification"} disabled={busy !== null} onClick={() => void align("modification", "модификация")}>
                  Привязать всех к «{sample.modification}»
                </Button>
              )}
            </div>
          )}
          {derived && (
            <p className="mt-3 text-xs text-zinc-500">
              Исполнение и тип ПУ у написания берутся из «Расшифровки кодов» или из модификации: выровняйте привязку к модификации
              или поправьте код в «Расшифровке кодов» — тогда пересчитаются все такие обозначения сразу.
            </p>
          )}
        </DrawerSection>
        {canEdit && (
          <DrawerSection title="Или разница настоящая">
            <div className="flex flex-wrap items-center gap-2">
              <Input
                className="min-w-[18rem] flex-1"
                placeholder="Почему значения и должны различаться"
                value={dismissReason}
                onChange={(e) => setDismissReason(e.target.value)}
                aria-label="Почему разница настоящая"
              />
              <Button icon={EyeOff} busy={busy === "dismiss"} disabled={busy !== null || dismissReason.trim().length < 5} onClick={() => void dismiss()}>
                Так и должно быть
              </Button>
            </div>
            <p className="mt-2 text-xs text-zinc-500">Группа скроется, пока значения в ней не изменятся.</p>
          </DrawerSection>
        )}
      </DrawerBody>
    </>
  );
}
