import { ShieldCheck } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { api } from "../../api/client";
import type { MarketCodePreview, MarketType } from "../../api/types";
import { Button } from "../board/Button";
import { Checkbox } from "../board/Field";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "../board/Modal";
import { THead, TableFrame, Td, Th, Tr } from "../board/Table";
import { ReasonFields } from "./EditReason";
import { reasonReady, withReason } from "./reasonPrompt";
import type { EditReasonValue } from "./reasonPrompt";
import { fmt } from "./format";

/**
 * Подтверждение «Расшифровки кодов» типа (07.12.2026, раздел 158).
 *
 * Отметка меняет отчёт сразу у всех обозначений типа: интерфейс по коду становится главнее модификации.
 * Поэтому до нажатия показываем, какие обозначения и на сколько поверок поменяют интерфейс («сейчас —
 * модификация → станет — по коду»), и просим сверить с ними справочник, а при снятии отметки — что расхождения
 * вернутся на согласование.
 *
 * Раздел 163: окно — board Modal на react-aria. Оно открывается поверх боковой панели справочника, а самодельное
 * окно под панелью react-aria теряло фокус (ввод причины с клавиатуры не работал).
 *
 * Раздел 201 (16.12.2026, аналитик): «верны все, кроме одной позиции» — у каждого обозначения галочка. Снятая —
 * код дал неверно: у обозначения остаётся интерфейс модификации (решение аналитика), и только тогда нужно «Что не
 * так». Если всё верно, причина не нужна — раньше кнопка без неё была неактивна, и подтвердить было нельзя.
 */
export function ConfirmCodesDialog({
  isOpen,
  type,
  preview,
  onClose,
  onSaved,
  fail,
}: {
  isOpen: boolean;
  type: MarketType;
  preview: MarketCodePreview;
  onClose: () => void;
  onSaved: (confirmed: boolean, keptModification: number) => Promise<void>;
  fail: (err: unknown, fallback: string) => void;
}) {
  const target = !preview.confirmed;
  const { conflicts } = preview;
  const rows = conflicts.examples;
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState<EditReasonValue>({ reason: "", reason_kind: null });
  // Обозначения, где код дал неверно (галочка снята): у них остаётся интерфейс модификации.
  const [rejected, setRejected] = useState<Set<number>>(new Set());

  // Каждое открытие — с чистого листа: причина и выбор прошлого раза к новому решению не относятся.
  useEffect(() => {
    if (isOpen) {
      setChecked(false);
      setReason({ reason: "", reason_kind: null });
      setRejected(new Set());
    }
  }, [isOpen]);

  const accepted = useMemo(() => {
    const kept = rows.filter((row) => !rejected.has(row.id));
    // Обозначения сверх показанных (больше 2000) в выбор не попали — они меняются вместе с отметкой.
    const hidden = Math.max(conflicts.variants - rows.length, 0);
    const hiddenCount = conflicts.verifications - rows.reduce((sum, row) => sum + row.count, 0);
    return {
      variants: kept.length + hidden,
      verifications: kept.reduce((sum, row) => sum + row.count, 0) + Math.max(hiddenCount, 0),
    };
  }, [rows, rejected, conflicts.variants, conflicts.verifications]);
  const rejectedVerifications = rows.filter((row) => rejected.has(row.id)).reduce((sum, row) => sum + row.count, 0);
  const selectable = target && rows.length > 0;
  const allSelected = rejected.size === 0;
  const noneSelected = rows.length > 0 && rejected.size === rows.length;
  const needsCheck = target && accepted.variants > 0;
  // Причина — только если что-то не так: снята галочка у обозначения или снимается отметка с типа.
  const reasonNeeded = !target || rejected.size > 0;

  const toggle = (id: number, on: boolean) =>
    setRejected((current) => {
      const next = new Set(current);
      if (on) next.delete(id);
      else next.add(id);
      return next;
    });
  const toggleAll = (on: boolean) => setRejected(on ? new Set() : new Set(rows.map((row) => row.id)));

  const save = async () => {
    setBusy(true);
    try {
      const body = reasonReady(reason) ? { reason: reason.reason.trim(), reason_kind: reason.reason_kind } : {};
      if (target) {
        const keep = [...rejected];
        const done = await withReason("Что не так с расшифровкой у снятых обозначений?", (asked) =>
          api.post<{ kept_modification: number }>(`/meter-market/types/${type.id}/confirm-codes`, {
            keep_modification: keep,
            ...(asked ?? body),
          }),
        );
        if (done !== null) await onSaved(true, done.kept_modification);
      } else {
        const done = await withReason("Почему снимаете отметку?", (asked) =>
          api.patch(`/meter-market/types/${type.id}`, { codes_confirmed: false, ...(asked ?? body) }),
        );
        if (done !== null) await onSaved(false, 0);
      }
    } catch (err) {
      fail(err, "Не удалось сохранить отметку");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal isOpen={isOpen} onOpenChange={(open) => !open && !busy && onClose()} size="xl" isDismissable={false}>
      <ModalHeader
        icon={ShieldCheck}
        title={target ? "Отметить расшифровку проверенной" : "Снять отметку о проверке"}
        description={`${type.mit_number} · ${type.notation ?? type.title ?? ""}`}
        onClose={busy ? undefined : onClose}
      />
      <ModalBody className="space-y-4">
        <p>
          {target ? (
            <>
              Интерфейс в отчёте будет браться <span className="text-white">по коду в обозначении</span>, даже если у модификации записан другой.
              {selectable && <> Снимите галочку там, где код дал неверно, — у такого обозначения останется интерфейс модификации.</>}
            </>
          ) : (
            <>
              Где код даёт другой интерфейс, чем модификация, обозначение снова уйдёт <span className="text-white">«На согласование»</span>, а в отчёте
              будет интерфейс модификации.
            </>
          )}
        </p>

        {conflicts.variants === 0 ? (
          <div className="space-y-1.5 text-zinc-400">
            <p>В отчёте ничего не изменится: расхождений кода с модификацией нет.</p>
            {/* Что именно подтверждается — иначе окно выглядело пустым (раздел 219) */}
            {conflicts.agreed && conflicts.agreed.variants > 0 && (
              <p>
                Код совпадает с модификацией у {fmt(conflicts.agreed.variants)} обозначений ({fmt(conflicts.agreed.verifications)} поверок).
              </p>
            )}
            {conflicts.undecided && conflicts.undecided.variants > 0 && (
              <p>
                У {fmt(conflicts.undecided.variants)} обозначений ({fmt(conflicts.undecided.verifications)} поверок) интерфейс по коду не
                определяется — он и дальше берётся из модификации.
              </p>
            )}
          </div>
        ) : (
          <div>
            <p className="mb-2">
              {target ? (
                <>
                  Изменится {fmt(accepted.variants)} обозначений ({fmt(accepted.verifications)} поверок)
                  {rejected.size > 0 && (
                    <span className="text-amber-300">
                      {" "}· у {fmt(rejected.size)} ({fmt(rejectedVerifications)} поверок) останется модификация
                    </span>
                  )}
                  :
                </>
              ) : (
                <>
                  Изменится {fmt(conflicts.variants)} обозначений ({fmt(conflicts.verifications)} поверок):
                </>
              )}
            </p>
            <TableFrame className="max-h-72">
              <THead>
                <tr>
                  {selectable && (
                    <Th className="w-10">
                      <Checkbox
                        size="sm"
                        isSelected={allSelected}
                        isIndeterminate={!allSelected && !noneSelected}
                        onChange={toggleAll}
                        ariaLabel="Все обозначения верны"
                      />
                    </Th>
                  )}
                  <Th>Обозначение</Th>
                  <Th align="right">Поверок</Th>
                  <Th>{target ? "Сейчас (модификация)" : "Сейчас (по коду)"}</Th>
                  <Th>{target ? "Станет (по коду)" : "Станет (модификация)"}</Th>
                </tr>
              </THead>
              <tbody>
                {rows.map((row) => {
                  const off = selectable && rejected.has(row.id);
                  return (
                    <Tr
                      key={row.id}
                      interactive={selectable}
                      selected={selectable && !off}
                      onClick={selectable ? () => toggle(row.id, off) : undefined}
                    >
                      {selectable && (
                        <Td onClick={(e) => e.stopPropagation()}>
                          <Checkbox size="sm" isSelected={!off} onChange={(on) => toggle(row.id, on)} ariaLabel={`Код верен: ${row.raw}`} />
                        </Td>
                      )}
                      <Td className={off ? "break-all font-mono text-zinc-500" : "break-all font-mono text-zinc-200"}>{row.raw}</Td>
                      <Td align="right" className="text-zinc-500">{fmt(row.count)}</Td>
                      <Td className={off ? "text-white" : "text-zinc-400"}>{target ? row.modification : row.code}</Td>
                      <Td className={off ? "text-zinc-500" : "text-white"}>
                        {off ? (
                          <>
                            <span className="line-through">{row.code}</span>
                            <span className="ml-2 text-xs text-amber-300">останется как сейчас</span>
                          </>
                        ) : target ? (
                          row.code
                        ) : (
                          row.modification
                        )}
                      </Td>
                    </Tr>
                  );
                })}
              </tbody>
            </TableFrame>
            {conflicts.variants > rows.length && (
              <p className="mt-1 text-xs text-zinc-500">Показаны самые частые из {fmt(conflicts.variants)}.</p>
            )}
          </div>
        )}

        {reasonNeeded ? (
          <ReasonFields
            value={reason}
            onChange={setReason}
            required
            placeholder={target ? "Почему код неверен у снятых: например, «по описанию типа PZ1F — PLC, ZigBee, RF»" : undefined}
            hint={
              target
                ? "Причина относится к обозначениям без галочки. Объяснение увидит и ИИ при разметке."
                : "Что в расшифровке оказалось неверным — это увидит и ИИ."
            }
          />
        ) : (
          <ReasonFields comment value={reason} onChange={setReason} required={false} hint="Например: «сверила коды с РЭ 2024 г., G4 — NB-IoT». Комментарий увидит и ИИ при разметке." />
        )}

        {needsCheck && (
          <Checkbox isSelected={checked} onChange={setChecked}>
            Сверил(а) значения «Станет» с документацией производителя — они вернее модификации
          </Checkbox>
        )}
      </ModalBody>
      <ModalFooter>
        <Button variant="ghost" onClick={onClose} disabled={busy}>
          Отмена
        </Button>
        <Button variant="primary" busy={busy} disabled={(needsCheck && !checked) || (reasonNeeded && !reasonReady(reason))} onClick={() => void save()}>
          {target ? "Отметить проверенной" : "Снять отметку"}
        </Button>
      </ModalFooter>
    </Modal>
  );
}
