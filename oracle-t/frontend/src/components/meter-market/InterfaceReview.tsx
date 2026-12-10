import { AlertTriangle, Check, FileText, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { api } from "../../api/client";
import type { MarketInterfaceReviewItem, MarketType } from "../../api/types";
import { Button } from "../board/Button";
import { Drawer, DrawerBody, DrawerHeader, DrawerSection } from "../board/Drawer";
import { InfoTip, Input } from "../board/Field";
import { Chip } from "../board/Chip";
import { EmptyState } from "../board/Surface";
import { Pagination, TableFrame, THead, Td, Th, Tr } from "../board/Table";
import { Banner } from "../board/Surface";
import { NO_RIGHT } from "./ModificationForm";
import { PAGE_SIZE, clampPage, fmt, pageSlice } from "./format";
import { withReason } from "./reasonPrompt";
import { SkeletonTable } from "../board/Skeleton";

/**
 * Интерфейс по коду в написании (23.11.2026, раздел 122 ARCHITECTURE.md). Аналитик: «надо, чтобы интерфейсы
 * сверялись с описанием типа и руководством по эксплуатации, и спорные моменты выносились бы на согласование».
 * Таблица кодов типа («RF2400/1 = ZigBee») решает однозначные коды; спорные — в очереди «Интерфейс на
 * согласовании»: подтвердить предложение Совы, исправить или дописать строку в таблицу кодов.
 *
 * 07.12.2026 (раздел 163): очередь — таблица, решение — в боковой панели по щелчку на строку.
 */

const CHANNELS = ["RS", "RF", "PLC", "GSM", "NB-IoT", "LTE", "LoRaWAN", "ZigBee", "Bluetooth", "Wi-Fi", "Ethernet", "н/д"];

interface Fail {
  (err: unknown, fallback: string): void;
}

/** Решение по интерфейсу одного написания: поле с подсказками каналов, «Сохранить», «Снять». */
export function InterfaceChoice({
  variantId,
  raw,
  initial,
  manual,
  canEdit,
  fail,
  onDone,
}: {
  variantId: number;
  raw: string;
  initial: string | null;
  manual: boolean;
  canEdit: boolean;
  fail: Fail;
  onDone: (message: string) => void;
}) {
  const [value, setValue] = useState(initial ?? "");
  const [busy, setBusy] = useState(false);
  const save = async (next: string | null) => {
    setBusy(true);
    try {
      const result = await withReason(`Почему интерфейс «${raw}» другой?`, (reason) =>
        api.put<{ interface: string | null; review: string | null }>(`/meter-market/variants/${variantId}/interface`, {
          interface: next,
          ...reason,
        }));
      if (result === null) return;
      onDone(
        next === null
          ? `Интерфейс «${raw}» — решение снято${result.review ? ", снова на согласовании" : ""}`
          : `Интерфейс «${raw}» — ${result.interface} (решение аналитика)`,
      );
    } catch (err) {
      fail(err, "Не удалось сохранить интерфейс");
    } finally {
      setBusy(false);
    }
  };
  const listId = `iface-channels-${variantId}`;
  if (!canEdit) return <p className="text-[13px] text-zinc-500">{NO_RIGHT} — у вас просмотр.</p>;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Input className="w-56" list={listId} value={value} disabled={busy} placeholder="RS, ZigBee" onChange={(e) => setValue(e.target.value)} aria-label="Интерфейс" />
      <datalist id={listId}>
        {CHANNELS.map((c) => (
          <option key={c} value={c} />
        ))}
      </datalist>
      <Button variant="primary" icon={Check} busy={busy} disabled={!value.trim()} onClick={() => void save(value.trim())} title="Через запятую: «RS, ZigBee»; «н/д» — интерфейса нет">
        {initial && value.trim() === initial ? "Подтвердить" : "Сохранить"}
      </Button>
      {manual && (
        <Button icon={RotateCcw} disabled={busy} onClick={() => void save(null)} title="Вернуть расшифровку по таблице кодов типа">
          Снять решение
        </Button>
      )}
    </div>
  );
}

/** Очередь «Интерфейс на согласовании». */
export function InterfaceReviewQueue({ canEdit, report, fail }: { canEdit: boolean; report: (m: string) => void; fail: Fail }) {
  const [data, setData] = useState<{ items: MarketInterfaceReviewItem[]; total: number } | null>(null);
  const [openId, setOpenId] = useState<number | null>(null);
  const [lastOpen, setLastOpen] = useState<MarketInterfaceReviewItem | null>(null);
  const [page, setPage] = useState(0);
  const load = useCallback(() => {
    api
      .get<{ items: MarketInterfaceReviewItem[]; total: number }>("/meter-market/interface-review")
      .then(setData)
      .catch((err) => fail(err, "Не удалось загрузить очередь согласования"));
  }, [fail]);
  useEffect(load, [load]);
  const open = data?.items.find((item) => item.id === openId) ?? null;
  if (open && open !== lastOpen) setLastOpen(open);
  const done = (message: string) => {
    report(message);
    setOpenId(null);
    load();
  };
  if (!data) return <SkeletonTable rows={10} columns={5} />;
  if (data.items.length === 0)
    return <EmptyState icon={Check} title="Спорных интерфейсов нет" description="Сюда попадают написания, где код интерфейса расходится с модификацией или зависит от модуля." />;
  return (
    <>
      <p className="mb-3 text-[13px] text-zinc-400">
        {fmt(data.total)} написаний — код интерфейса в обозначении спорный. Пока решения нет, в отчёте интерфейс модификации.
      </p>
      <TableFrame className="max-h-[calc(100vh-16rem)]">
        <THead>
          <tr>
            <Th>Обозначение</Th>
            <Th>Тип</Th>
            <Th>Предлагает Сова</Th>
            <Th>Сейчас в отчёте</Th>
            <Th align="right">Поверок</Th>
          </tr>
        </THead>
        <tbody>
          {pageSlice(data.items, page).map((item) => (
            <Tr key={item.id} interactive selected={item.id === openId} onClick={() => setOpenId(item.id)}>
              <Td className="max-w-[22rem]">
                <button type="button" className="block w-full truncate text-left text-zinc-100 outline-none focus-visible:ring-2 focus-visible:ring-indigo-400/70" onClick={(e) => { e.stopPropagation(); setOpenId(item.id); }}>
                  {item.raw}
                </button>
              </Td>
              <Td className="max-w-[16rem] truncate text-zinc-400">
                {item.notation ?? item.mit_number} · {item.manufacturer ?? "—"}
              </Td>
              <Td className="text-zinc-100">{item.suggested ?? "—"}</Td>
              <Td className="text-zinc-400">{item.modification_interface ?? "—"}</Td>
              <Td align="right" className="text-zinc-400">{fmt(item.count)}</Td>
            </Tr>
          ))}
        </tbody>
      </TableFrame>
      <Pagination page={clampPage(page, data.items.length)} pageSize={PAGE_SIZE} total={data.items.length} onPage={setPage} />
      <Drawer isOpen={open !== null} onOpenChange={(v) => !v && setOpenId(null)} label="Интерфейс на согласовании">
        {lastOpen && <InterfaceReviewCard key={lastOpen.id} item={lastOpen} canEdit={canEdit} fail={fail} onDone={done} onClose={() => setOpenId(null)} />}
      </Drawer>
    </>
  );
}

function InterfaceReviewCard({
  item,
  canEdit,
  fail,
  onDone,
  onClose,
}: {
  item: MarketInterfaceReviewItem;
  canEdit: boolean;
  fail: Fail;
  onDone: (message: string) => void;
  onClose: () => void;
}) {
  const [type, setType] = useState<MarketType | null>(null);
  const [showCodes, setShowCodes] = useState(false);
  const openCodes = async () => {
    if (showCodes) {
      setShowCodes(false);
      return;
    }
    try {
      const list = await api.get<MarketType[]>(`/meter-market/types`);
      setType(list.find((t) => t.id === item.type_id) ?? null);
      setShowCodes(true);
    } catch (err) {
      fail(err, "Не удалось открыть таблицу кодов");
    }
  };
  return (
    <>
      <DrawerHeader title={item.raw} description={[item.mit_number, item.notation, item.manufacturer].filter(Boolean).join(" · ")} onClose={onClose}>
        <Chip>поверок {fmt(item.count)}</Chip>
        {!item.in_report && <Chip>тип не в отчёте</Chip>}
      </DrawerHeader>
      <DrawerBody>
        <div className="mb-6">
          <Banner tone="warn" icon={AlertTriangle} title="Почему на согласовании">
            {item.review}
          </Banner>
        </div>
        <DrawerSection title="Интерфейс">
          <dl className="grid grid-cols-[9rem_1fr] gap-x-3 gap-y-2 text-[13px]">
            <dt className="text-zinc-500">Предлагает Сова</dt>
            <dd className="font-medium text-zinc-100">{item.suggested ?? "нет предложения"}</dd>
            <dt className="text-zinc-500">Сейчас в отчёте</dt>
            <dd className="text-zinc-200">
              {item.modification_interface ?? "нет данных"} <span className="text-zinc-500">· модификация «{item.modification ?? "не размечено"}»</span>
            </dd>
            {item.note && (
              <>
                <dt className="text-zinc-500">Расшифровка</dt>
                <dd className="text-zinc-400">{item.note}</dd>
              </>
            )}
          </dl>
        </DrawerSection>
        <DrawerSection title="Решение для этого обозначения">
          <InterfaceChoice variantId={item.id} raw={item.raw} initial={item.suggested} manual={false} canEdit={canEdit} fail={fail} onDone={onDone} />
        </DrawerSection>
        <DrawerSection
          title="Или для всех таких обозначений — таблица кодов типа"
          action={
            <Button size="xs" variant="ghost" icon={FileText} onClick={() => void openCodes()}>
              {showCodes ? "Скрыть" : "Открыть"}
            </Button>
          }
        >
          {showCodes && type ? (
            <InterfaceCodes type={type} canEdit={canEdit} report={onDone} fail={fail} onSaved={() => setShowCodes(false)} />
          ) : (
            <p className="text-xs text-zinc-500">Строка в таблице кодов решит все написания типа с этим кодом сразу.</p>
          )}
        </DrawerSection>
      </DrawerBody>
    </>
  );
}

/** Таблица кодов интерфейсов типа: по строке на код. Сохранение пересчитывает все написания типа. */
export function InterfaceCodes({
  type,
  canEdit,
  report,
  fail,
  onSaved,
}: {
  type: MarketType;
  canEdit: boolean;
  report: (m: string) => void;
  fail: Fail;
  onSaved: () => void;
}) {
  const [value, setValue] = useState(type.interface_codes ?? "");
  const [busy, setBusy] = useState(false);
  const dirty = value.trim() !== (type.interface_codes ?? "").trim();
  const save = async () => {
    setBusy(true);
    try {
      const done = await withReason(`Почему меняете таблицу кодов ${type.mit_number}?`, (reason) =>
        api.patch(`/meter-market/types/${type.id}`, { interface_codes: value, ...reason }));
      if (done === null) return;
      report(`Таблица кодов интерфейсов ${type.mit_number} сохранена — интерфейсы написаний пересчитаны`);
      onSaved();
    } catch (err) {
      fail(err, "Не удалось сохранить таблицу кодов");
    } finally {
      setBusy(false);
    }
  };
  const draft = async () => {
    setBusy(true);
    try {
      const result = await api.get<{ draft: string }>(`/meter-market/types/${type.id}/interface-codes/draft`);
      setValue((current) => (current.trim() ? `${current.trim()}\n${result.draft}` : result.draft));
    } catch (err) {
      fail(err, "Не удалось взять коды из описания типа");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div>
      <div className="mb-1.5 flex items-center gap-1.5 text-[13px] font-medium text-zinc-300">
        <label htmlFor={`iface-codes-${type.id}`}>Коды интерфейсов в обозначении</label>
        <InfoTip>
          «КОД = канал»; «/n» — любой номер модуля; «= ? канал» — на согласование с предложением; «A + B = ? …» — сочетание
          кодов; после «#» — комментарий («# из описания типа» — строка не от аналитика). Нет кода в написании — «н/д».
          Пустая таблица — интерфейс из модификации.
        </InfoTip>
        {type.interface_review > 0 && <span className="text-xs font-normal text-amber-300">· на согласовании {type.interface_review}</span>}
      </div>
      <textarea
        id={`iface-codes-${type.id}`}
        className="block min-h-[8rem] w-full resize-y rounded-[10px] border border-white/10 bg-white/[0.03] px-3 py-2 font-mono text-xs text-zinc-100 outline-none placeholder:text-zinc-500 focus:border-indigo-400/60"
        placeholder={"RS485 = RS\nRF433/n = RF\nRF2400/1 = ZigBee\nG/n = ? GSM  # канал зависит от модуля"}
        value={value}
        disabled={!canEdit}
        onChange={(e) => setValue(e.target.value)}
      />
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Button variant="primary" disabled={!canEdit || !dirty} busy={busy} title={canEdit ? undefined : NO_RIGHT} onClick={() => void save()}>
          Сохранить и пересчитать
        </Button>
        <Button disabled={!canEdit || busy} title="Черновик из блоков «Основной / Дополнительные интерфейсы» описания типа" onClick={() => void draft()}>
          Заполнить из описания типа
        </Button>
      </div>
    </div>
  );
}
