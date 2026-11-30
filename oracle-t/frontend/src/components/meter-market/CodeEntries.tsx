import { Pencil, Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";

import { api } from "../../api/client";
import type { MarketCodeEntry, MarketType } from "../../api/types";
import { BUTTON, INPUT, PRIMARY } from "./ModificationForm";

interface Draft {
  code: string;
  meaning: string;
}

const EMPTY: Draft = { code: "", meaning: "" };
const FIELD = `${INPUT} w-full placeholder:text-zinc-600 focus:border-indigo-500/60 focus:outline-none`;
const filled = (draft: Draft) => Boolean(draft.code.trim() && draft.meaning.trim());

/**
 * Раскрытый тип СИ в «Расшифровке кодов»: добавление сверху, ниже — список с правкой в строке.
 *
 * 30.11.2026, замечание пользователя «редактировать неудобно»: форма добавления с подписями и
 * Enter вместо последней строки таблицы (у типов с десятками кодов до неё приходилось листать),
 * заметные кнопки «Изменить» / «Удалить», значение правится в многострочном поле, Esc отменяет.
 */
export function CodeEntries({
  type,
  canEdit,
  report,
  fail,
  onChanged,
  onDirtyChange,
}: {
  type: MarketType;
  canEdit: boolean;
  report: (message: string) => void;
  fail: (err: unknown, fallback: string) => void;
  /** Перечитать список типов — в нём счётчик расшифровок. */
  onChanged: () => Promise<void>;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const [entries, setEntries] = useState<MarketCodeEntry[] | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [editing, setEditing] = useState<(Draft & { id: number }) | null>(null);
  const [busy, setBusy] = useState(false);
  const codeRef = useRef<HTMLInputElement>(null);
  // `fail` пересоздаётся на каждом рендере справочника — держим в ref, чтобы не перезагружать список.
  const failRef = useRef(fail);
  failRef.current = fail;

  const load = useCallback(async () => {
    try {
      setEntries(await api.get<MarketCodeEntry[]>(`/meter-market/types/${type.id}/code-entries`));
    } catch (err) {
      setEntries((current) => current ?? []);
      failRef.current(err, "Не удалось загрузить расшифровки");
    }
  }, [type.id]);
  useEffect(() => { void load(); }, [load]);

  const original = entries?.find((entry) => entry.id === editing?.id);
  const editChanged = Boolean(editing && original && (editing.code !== original.code || editing.meaning !== original.meaning));
  const dirty = editChanged || Boolean(draft.code.trim() || draft.meaning.trim());
  useEffect(() => { onDirtyChange(dirty); }, [dirty, onDirtyChange]);

  const add = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || !filled(draft)) return;
    setBusy(true);
    try {
      await api.post(`/meter-market/types/${type.id}/code-entries`, draft);
      setDraft(EMPTY);
      // Коды вносят пачкой — курсор сразу в поле следующего.
      codeRef.current?.focus();
      await Promise.all([load(), onChanged()]);
      report(`Расшифровка ${draft.code.trim()} добавлена`);
    } catch (err) {
      fail(err, "Не удалось сохранить расшифровку");
    } finally {
      setBusy(false);
    }
  };

  const startEditing = (entry: MarketCodeEntry) => {
    if (!canEdit || editing?.id === entry.id) return;
    if (editChanged && !window.confirm("Изменения в открытой строке не сохранены. Отменить их?")) return;
    setEditing({ id: entry.id, code: entry.code, meaning: entry.meaning });
  };

  const saveEditing = async () => {
    if (busy || !editing || !filled(editing)) return;
    setBusy(true);
    try {
      await api.put(`/meter-market/code-entries/${editing.id}`, { code: editing.code, meaning: editing.meaning });
      await Promise.all([load(), onChanged()]);
      setEditing(null);
      report(`Расшифровка ${editing.code.trim()} изменена`);
    } catch (err) {
      fail(err, "Не удалось изменить расшифровку");
    } finally {
      setBusy(false);
    }
  };

  const onEditKey = (event: KeyboardEvent) => {
    if (event.key === "Escape") {
      event.preventDefault();
      setEditing(null);
    } else if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void saveEditing();
    }
  };

  const remove = async (entry: MarketCodeEntry) => {
    if (!window.confirm(`Удалить расшифровку ${entry.code}?`)) return;
    try {
      await api.delete(`/meter-market/code-entries/${entry.id}`);
      await Promise.all([load(), onChanged()]);
      report(`Расшифровка ${entry.code} удалена`);
    } catch (err) {
      fail(err, "Не удалось удалить расшифровку");
    }
  };

  return (
    <div className="space-y-4">
      {(type.title || type.notation) && <p className="text-sm text-zinc-400">{type.title ?? type.notation}</p>}

      {canEdit && (
        <form onSubmit={(event) => void add(event)} className="grid items-end gap-3 rounded-xl border border-white/[0.08] bg-white/[0.02] p-4 md:grid-cols-[16rem_minmax(0,1fr)_auto]">
          <label className="text-xs text-zinc-500">
            Буква / код
            <input ref={codeRef} className={`${FIELD} mt-1 font-mono`} placeholder="Например, G3E" value={draft.code} onChange={(event) => setDraft({ ...draft, code: event.target.value })} />
          </label>
          <label className="text-xs text-zinc-500">
            Значение
            <input className={`${FIELD} mt-1`} placeholder="Например, NB-IoT и RS-485" value={draft.meaning} onChange={(event) => setDraft({ ...draft, meaning: event.target.value })} />
          </label>
          <button type="submit" className={`${PRIMARY} h-[34px] justify-center`} disabled={busy || !filled(draft)}>
            <Plus size={13} /> Добавить расшифровку
          </button>
        </form>
      )}

      {!entries ? (
        <div className="py-6 text-center text-sm text-zinc-600">Загружаю расшифровки…</div>
      ) : entries.length === 0 ? (
        <p className="py-4 text-center text-sm text-zinc-500">Для этого кода СИ расшифровок пока нет</p>
      ) : (
        <ul className="divide-y divide-white/[0.06] overflow-hidden rounded-xl border border-white/[0.08]">
          {entries.map((entry) =>
            editing?.id === entry.id ? (
              <li key={entry.id} className="grid items-start gap-3 bg-indigo-500/[0.07] p-4 md:grid-cols-[16rem_minmax(0,1fr)_auto]">
                <input autoFocus className={`${FIELD} font-mono`} aria-label="Буква / код" value={editing.code} onChange={(event) => setEditing({ ...editing, code: event.target.value })} onKeyDown={onEditKey} />
                <div>
                  <textarea className={`${FIELD} block resize-y`} aria-label="Значение" rows={Math.max(2, editing.meaning.split("\n").length)} value={editing.meaning} onChange={(event) => setEditing({ ...editing, meaning: event.target.value })} onKeyDown={onEditKey} />
                  <p className="mt-1 text-xs text-zinc-500">Enter — сохранить, Shift+Enter — новая строка, Esc — отменить</p>
                </div>
                <div className="flex gap-2">
                  <button type="button" className={`${PRIMARY} h-[34px]`} disabled={busy || !filled(editing)} onClick={() => void saveEditing()}>Сохранить</button>
                  <button type="button" className={`${BUTTON} h-[34px]`} disabled={busy} onClick={() => setEditing(null)}>Отмена</button>
                </div>
              </li>
            ) : (
              <li
                key={entry.id}
                className="grid items-center gap-3 px-4 py-2.5 hover:bg-white/[0.03] md:grid-cols-[16rem_minmax(0,1fr)_auto]"
                onDoubleClick={() => startEditing(entry)}
              >
                <span className="justify-self-start rounded-md bg-white/[0.06] px-2 py-1 font-mono text-sm text-zinc-100">{entry.code}</span>
                <span className="whitespace-pre-wrap text-sm text-zinc-300">{entry.meaning}</span>
                {canEdit && (
                  <div className="flex gap-2">
                    <button type="button" className={BUTTON} aria-label={`Изменить ${entry.code}`} onClick={() => startEditing(entry)}>
                      <Pencil size={12} /> Изменить
                    </button>
                    <button type="button" className={`${BUTTON} hover:border-red-500/40 hover:text-red-400`} aria-label={`Удалить ${entry.code}`} onClick={() => void remove(entry)}>
                      <Trash2 size={12} /> Удалить
                    </button>
                  </div>
                )}
              </li>
            ),
          )}
        </ul>
      )}
    </div>
  );
}
