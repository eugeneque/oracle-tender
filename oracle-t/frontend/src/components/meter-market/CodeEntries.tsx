import { AlertTriangle, Pencil, Plus, Search, ShieldCheck, Trash2 } from "lucide-react";
import { AnimatePresence } from "motion/react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";

import { api } from "../../api/client";
import type { MarketCodeEntry, MarketCodePreview, MarketType } from "../../api/types";
import { ConfirmCodesDialog } from "./ConfirmCodesDialog";
import { reasonQuery, withReason } from "./reasonPrompt";
import { fmt } from "./format";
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
  // Как система поняла каждый код и как читаются обозначения типа (07.12.2026): аналитик добавила «M — +mod»,
  // а интерфейс не изменился — не было видно, что «M(1)» в обозначении забирает другая строка справочника.
  const [preview, setPreview] = useState<MarketCodePreview | null>(null);
  const [probe, setProbe] = useState("");
  const [probed, setProbed] = useState<MarketCodePreview["samples"] | null>(null);
  const [confirming, setConfirming] = useState(false);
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
    try {
      setPreview(await api.get<MarketCodePreview>(`/meter-market/types/${type.id}/code-preview`));
      setProbed(null);
    } catch {
      setPreview(null);
    }
  }, [type.id]);
  const runProbe = async (event: FormEvent) => {
    event.preventDefault();
    if (!probe.trim()) return;
    try {
      const result = await api.get<MarketCodePreview>(`/meter-market/types/${type.id}/code-preview?raw=${encodeURIComponent(probe.trim())}`);
      setProbed(result.samples);
    } catch (err) {
      fail(err, "Не удалось проверить обозначение");
    }
  };
  const roles = new Map((preview?.entries ?? []).map((item) => [item.id, item]));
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
      const done = await withReason(`Почему меняете расшифровку ${editing.code.trim()}?`, (reason) =>
        api.put(`/meter-market/code-entries/${editing.id}`, { code: editing.code, meaning: editing.meaning, ...reason }));
      if (done === null) return;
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
      const done = await withReason(`Почему удаляете расшифровку ${entry.code}?`, (reason) =>
        api.delete(`/meter-market/code-entries/${entry.id}${reasonQuery(reason)}`));
      if (done === null) return;
      await Promise.all([load(), onChanged()]);
      report(`Расшифровка ${entry.code} удалена`);
    } catch (err) {
      fail(err, "Не удалось удалить расшифровку");
    }
  };

  return (
    <div className="space-y-4">
      {(type.title || type.notation) && <p className="text-sm text-zinc-400">{type.title ?? type.notation}</p>}

      {preview && <ConfirmationBar preview={preview} canEdit={canEdit} onOpen={() => setConfirming(true)} />}
      <AnimatePresence>
        {confirming && preview && (
          <ConfirmCodesDialog
            type={type}
            preview={preview}
            onClose={() => setConfirming(false)}
            onSaved={async (confirmed) => {
              setConfirming(false);
              await Promise.all([load(), onChanged()]);
              report(confirmed ? "Расшифровка отмечена проверенной — интерфейс по коду теперь главнее модификации" : "Отметка снята — расхождения с модификацией снова на согласовании");
            }}
            fail={fail}
          />
        )}
      </AnimatePresence>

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
          <p className="text-xs text-zinc-500 md:col-span-3">
            Чтобы код давал <span className="text-zinc-300">интерфейс</span>, назовите канал: RS-485, GSM, NB-IoT, NB-Fi, ZigBee, Bluetooth, PLC, RF,
            LoRaWAN, Wi-Fi, Ethernet или «mod» (место под сменный модуль). <span className="text-zinc-300">Исполнение</span> — словами
            «DIN-рейка», «шкафное», «сплит». «(n)» или «/n» в коде — любой номер. После сохранения строка ниже покажет, как код понят,
            а «Проверка» — как читаются обозначения.
          </p>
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
                <span className="text-sm text-zinc-300">
                  <span className="whitespace-pre-wrap">{entry.meaning}</span>
                  <EntryRoles item={roles.get(entry.id)} />
                </span>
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

      <section className="rounded-xl border border-white/[0.08] p-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h3 className="text-sm font-medium text-zinc-200">Проверка: как читаются обозначения</h3>
            <p className="text-xs text-zinc-500">
              Самые частые обозначения этого типа в поверках — по текущему справочнику. Цветом — группы, в которых найдены коды; серым — не
              расшифрованные.
            </p>
          </div>
          <form onSubmit={(event) => void runProbe(event)} className="flex gap-2">
            <input className={`${FIELD} w-72 font-mono text-xs`} placeholder="Вставьте обозначение из Аршина" value={probe} onChange={(e) => setProbe(e.target.value)} aria-label="Обозначение для проверки" />
            <button type="submit" className={BUTTON} disabled={!probe.trim()}>
              <Search size={12} /> Проверить
            </button>
          </form>
        </div>
        {probed && (
          <div className="mt-3">
            <SampleTable samples={probed} />
            <button type="button" className="mt-1 text-xs text-zinc-500 hover:text-zinc-300" onClick={() => setProbed(null)}>
              ← к частым обозначениям
            </button>
          </div>
        )}
        {!probed && (preview ? (
          preview.samples.length ? <div className="mt-3"><SampleTable samples={preview.samples} /></div> : <p className="mt-3 text-xs text-zinc-600">Поверок с обозначениями этого типа пока нет — проверьте своё обозначение выше.</p>
        ) : (
          <p className="mt-3 text-xs text-zinc-600">Загружаю…</p>
        ))}
      </section>
    </div>
  );
}

/**
 * Статус справочника типа (07.12.2026, раздел 158). Справочник заполнялся массово по описаниям типа, и там,
 * где аналитик его ещё не сверял, код молча перекрывал модификацию (у АТОМ «PL03» выходил «RS, M-Bus,
 * Bluetooth»). Теперь без отметки расхождения уходят на согласование — плашка объясняет, что происходит.
 */
function ConfirmationBar({ preview, canEdit, onOpen }: { preview: MarketCodePreview; canEdit: boolean; onOpen: () => void }) {
  const { conflicts, confirmed } = preview;
  if (confirmed) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-500/20 bg-emerald-500/[0.05] px-4 py-3 text-sm">
        <span className="flex items-center gap-2 text-emerald-200">
          <ShieldCheck size={15} /> Расшифровка проверена: интерфейс по коду в обозначении главнее интерфейса модификации.
        </span>
        {preview.confirmed_by_table ? (
          <span className="text-xs text-emerald-200/70">по таблице кодов интерфейса аналитика</span>
        ) : (
          canEdit && <button type="button" className={BUTTON} onClick={onOpen}>Снять отметку…</button>
        )}
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/20 bg-amber-500/[0.05] px-4 py-3 text-sm">
      <div className="text-amber-100">
        <div className="flex items-center gap-2 font-medium">
          <AlertTriangle size={15} /> Расшифровка ещё не проверена
        </div>
        <p className="mt-0.5 text-xs text-amber-100/70">
          {conflicts.variants
            ? `У ${fmt(conflicts.variants)} обозначений (${fmt(conflicts.verifications)} поверок) код даёт другой интерфейс, чем модификация — они на согласовании, в отчёте пока интерфейс модификации.`
            : "Расхождений кода с модификацией нет — где код найден, он уже применяется."}
        </p>
      </div>
      {canEdit && <button type="button" className={PRIMARY} onClick={onOpen}>Проверить и подтвердить…</button>}
    </div>
  );
}

function EntryRoles({ item }: { item?: MarketCodePreview["entries"][number] }) {
  if (!item) return null;
  if (item.ignored) {
    return (
      <span className="mt-1 flex items-center gap-1 text-xs text-amber-300">
        <AlertTriangle size={11} /> Код не распознан и не применяется — проверьте запись: буквы и цифры, «(n)» или «/n» для номера.
      </span>
    );
  }
  if (!item.roles.length) {
    return <span className="mt-1 block text-xs text-zinc-600">Понят как код без влияния на интерфейс, исполнение и тип ПУ</span>;
  }
  return (
    <span className="mt-1 flex flex-wrap gap-1">
      {item.roles.map((role) => (
        <span key={role} className="rounded bg-indigo-500/10 px-1.5 py-0.5 text-[11px] text-indigo-200">{role}</span>
      ))}
    </span>
  );
}

function SampleTable({ samples }: { samples: MarketCodePreview["samples"] }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-white/[0.06]">
      <table className="w-full min-w-[720px] text-xs">
        <thead className="text-zinc-500">
          <tr>
            <th className="px-3 py-1.5 text-left font-medium">Обозначение и группы кодов</th>
            <th className="px-3 py-1.5 text-right font-medium">Поверок</th>
            <th className="px-3 py-1.5 text-left font-medium">Интерфейс</th>
            <th className="px-3 py-1.5 text-left font-medium">Исполнение</th>
            <th className="px-3 py-1.5 text-left font-medium">Тип ПУ</th>
          </tr>
        </thead>
        <tbody>
          {samples.map((sample) => (
            <tr key={sample.raw} className="border-t border-white/[0.05] align-top">
              <td className="px-3 py-2">
                <div className="break-all font-mono text-zinc-200">{sample.raw}</div>
                <div className="mt-1 flex flex-wrap gap-1">
                  {sample.groups.map((group, index) => (
                    <span
                      key={`${group.text}-${index}`}
                      title={group.codes.length ? `коды справочника: ${group.codes.join(" + ")}` : "в справочнике не найдено"}
                      className={`rounded px-1 font-mono text-[11px] ${group.codes.length ? "bg-indigo-500/10 text-indigo-200" : "border border-dashed border-white/10 text-zinc-600"}`}
                    >
                      {group.text}
                      {group.codes.length > 0 && <span className="ml-1 text-[10px] text-indigo-300/60">{group.codes.join("+")}</span>}
                    </span>
                  ))}
                </div>
              </td>
              <td className="px-3 py-2 text-right tabular-nums text-zinc-500">{sample.count === null ? "—" : fmt(sample.count)}</td>
              <td className="px-3 py-2" title={sample.interface_note ?? undefined}>
                {sample.interface ?? (sample.interface_review ? <span className="text-amber-300">на согласовании{sample.interface_suggested ? `: ${sample.interface_suggested}` : ""}</span> : <span className="text-zinc-600">кода нет — от модификации</span>)}
              </td>
              <td className="px-3 py-2" title={sample.design_note ?? undefined}>{sample.design ?? <span className="text-zinc-600">—</span>}</td>
              <td className="px-3 py-2">{sample.phase ?? <span className="text-zinc-600">—</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
