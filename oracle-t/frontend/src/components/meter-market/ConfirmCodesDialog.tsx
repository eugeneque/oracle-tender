import { ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";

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
  onSaved: (confirmed: boolean) => Promise<void>;
  fail: (err: unknown, fallback: string) => void;
}) {
  const target = !preview.confirmed;
  const { conflicts } = preview;
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState<EditReasonValue>({ reason: "", reason_kind: null });
  const needsCheck = target && conflicts.variants > 0;

  // Каждое открытие — с чистого листа: причина прошлого раза к новому решению не относится.
  useEffect(() => {
    if (isOpen) {
      setChecked(false);
      setReason({ reason: "", reason_kind: null });
    }
  }, [isOpen]);

  const save = async () => {
    setBusy(true);
    try {
      const body = reasonReady(reason) ? { reason: reason.reason.trim(), reason_kind: reason.reason_kind } : {};
      const done = await withReason(target ? "Почему отмечаете расшифровку проверенной?" : "Почему снимаете отметку?", (asked) =>
        api.patch(`/meter-market/types/${type.id}`, { codes_confirmed: target, ...(asked ?? body) }));
      if (done !== null) await onSaved(target);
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
            </>
          ) : (
            <>
              Где код даёт другой интерфейс, чем модификация, обозначение снова уйдёт <span className="text-white">«На согласование»</span>, а в отчёте
              будет интерфейс модификации.
            </>
          )}
        </p>

        {conflicts.variants === 0 ? (
          <p className="text-zinc-400">В отчёте ничего не изменится: расхождений кода с модификацией нет.</p>
        ) : (
          <div>
            <p className="mb-2">
              Изменится {fmt(conflicts.variants)} обозначений ({fmt(conflicts.verifications)} поверок):
            </p>
            <TableFrame className="max-h-72">
              <THead>
                <tr>
                  <Th>Обозначение</Th>
                  <Th align="right">Поверок</Th>
                  <Th>{target ? "Сейчас (модификация)" : "Сейчас (по коду)"}</Th>
                  <Th>{target ? "Станет (по коду)" : "Станет (модификация)"}</Th>
                </tr>
              </THead>
              <tbody>
                {conflicts.examples.map((row) => (
                  <Tr key={row.raw}>
                    <Td className="break-all font-mono text-zinc-200">{row.raw}</Td>
                    <Td align="right" className="text-zinc-500">{fmt(row.count)}</Td>
                    <Td className="text-zinc-400">{target ? row.modification : row.code}</Td>
                    <Td className="text-white">{target ? row.code : row.modification}</Td>
                  </Tr>
                ))}
              </tbody>
            </TableFrame>
            {conflicts.variants > conflicts.examples.length && (
              <p className="mt-1 text-xs text-zinc-500">Показаны самые частые из {fmt(conflicts.variants)}.</p>
            )}
          </div>
        )}

        <ReasonFields
          value={reason}
          onChange={setReason}
          required
          hint={target ? "Например: «сверила коды с РЭ 2024 г., G4 — NB-IoT». Объяснение увидит и ИИ при разметке." : "Что в расшифровке оказалось неверным — это увидит и ИИ."}
        />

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
        <Button variant="primary" busy={busy} disabled={(needsCheck && !checked) || !reasonReady(reason)} onClick={() => void save()}>
          {target ? "Отметить проверенной" : "Снять отметку"}
        </Button>
      </ModalFooter>
    </Modal>
  );
}
