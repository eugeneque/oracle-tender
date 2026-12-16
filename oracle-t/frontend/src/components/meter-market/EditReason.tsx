import { MessageSquareText } from "lucide-react";
import { useEffect, useState, useSyncExternalStore } from "react";

import { Button } from "../board/Button";
import { Select } from "../board/Field";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "../board/Modal";
import { REASON_KINDS, getPending, reasonReady, settle, subscribe } from "./reasonPrompt";
import type { EditReasonValue, Pending } from "./reasonPrompt";

/**
 * Причина правки в «Рынке ПУ» (07.12.2026, раздел 160).
 *
 * Справочник заполняет аналитик, и чтобы ИИ-разметка училась на её решениях, каждая правка уже заполненного
 * значения сохраняется с причиной: почему меняю и что система сделала не так. Сервер сам знает, затирает ли
 * правка чужое значение (ИИ, правило по коду, импорт): если да и причины нет — отвечает 422, и `withReason`
 * показывает окно и повторяет запрос с причиной. Пустое значение заполняется без вопросов.
 *
 * Раздел 163: окно — на `board/Modal` (react-aria), иначе поверх боковой панели в него нельзя было бы
 * поставить курсор: панель держит фокус внутри себя. Вид ошибки — выпадающим списком, а не семью кнопками.
 */

/** Поля причины — для окон, где правка и так идёт в модальном окне (правка значения, подтверждение справочника). */
export function ReasonFields({
  value,
  onChange,
  required,
  hint,
  compact = false,
  comment = false,
  placeholder,
}: {
  value: EditReasonValue;
  onChange: (value: EditReasonValue) => void;
  required: boolean;
  hint?: string;
  /** Внутри плотного окна (предпросмотр): поле в две строки. */
  compact?: boolean;
  /** Ошибки нет (подтверждение «всё верно», раздел 201): только комментарий по желанию, без вида ошибки. */
  comment?: boolean;
  placeholder?: string;
}) {
  if (comment) {
    return (
      <section className="space-y-2">
        <p className="text-[13px] font-medium text-zinc-300">
          Комментарий <span className="font-normal text-zinc-500">· по желанию</span>
        </p>
        <textarea
          className="block w-full resize-y rounded-[10px] border border-white/10 bg-white/[0.03] px-3 py-2 text-sm text-zinc-100 outline-none placeholder:text-zinc-500 focus:border-indigo-400/60"
          rows={compact ? 2 : 3}
          placeholder={placeholder ?? "Например: «сверила коды с РЭ 2024 г.»"}
          value={value.reason}
          onChange={(e) => onChange({ ...value, reason: e.target.value })}
          aria-label="Комментарий"
        />
        {hint && <p className="text-xs text-zinc-500">{hint}</p>}
      </section>
    );
  }
  return (
    <section className="space-y-3">
      <Select
        label={<>Что не так {required ? <span className="font-normal text-amber-300">· обязательно</span> : <span className="font-normal text-zinc-500">· по желанию</span>}</>}
        value={value.reason_kind}
        onChange={(kind) => onChange({ ...value, reason_kind: kind })}
        options={REASON_KINDS.map((item) => ({ id: item.kind, label: item.label }))}
        placeholder="Выберите вид ошибки"
      />
      <textarea
        className="block w-full resize-y rounded-[10px] border border-white/10 bg-white/[0.03] px-3 py-2 text-sm text-zinc-100 outline-none placeholder:text-zinc-500 focus:border-indigo-400/60"
        rows={compact ? 2 : 3}
        placeholder={placeholder ?? "Почему: например, «по РЭ код G4 — это NB-IoT, а не GSM»"}
        value={value.reason}
        onChange={(e) => onChange({ ...value, reason: e.target.value })}
        aria-label="Причина правки"
      />
      {hint && <p className="text-xs text-zinc-500">{hint}</p>}
    </section>
  );
}

/** Хост окна — один на приложение (в каркасе страниц). */
export function EditReasonHost() {
  const current = useSyncExternalStore(subscribe, getPending);
  // Последний запрос держим, пока окно закрывается, — текст не пропадает раньше окна.
  const [shown, setShown] = useState<Pending | null>(null);
  useEffect(() => {
    if (current) setShown(current);
  }, [current]);
  return (
    <Modal isOpen={current !== null} onOpenChange={(open) => !open && settle(null)} size="md" isDismissable={false}>
      {shown && <ReasonDialog key={shown.title + shown.detail} pending={shown} onClose={settle} />}
    </Modal>
  );
}

function ReasonDialog({ pending: item, onClose }: { pending: Pending; onClose: (value: EditReasonValue | null) => void }) {
  const [value, setValue] = useState<EditReasonValue>({ reason: "", reason_kind: null });
  return (
    <form
      className="flex min-h-0 flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (reasonReady(value)) onClose({ ...value, reason: value.reason.trim() });
      }}
    >
      <ModalHeader title={item.title} icon={MessageSquareText} description="Значение поставила система или вы раньше. Причина попадёт в журнал и подскажет ИИ." onClose={() => onClose(null)} />
      <ModalBody>
        <ReasonFields value={value} onChange={setValue} required />
      </ModalBody>
      <ModalFooter>
        <Button variant="ghost" onClick={() => onClose(null)}>
          Отмена
        </Button>
        <Button type="submit" variant="primary" disabled={!reasonReady(value)}>
          Сохранить
        </Button>
      </ModalFooter>
    </form>
  );
}
