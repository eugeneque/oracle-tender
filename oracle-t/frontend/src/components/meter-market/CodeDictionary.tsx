import { ChevronDown, ChevronRight, Plus, Search, Trash2 } from "lucide-react";
import { Fragment, useCallback, useEffect, useState } from "react";

import { api } from "../../api/client";
import type { MarketCodeEntry, MarketManufacturer, MarketType } from "../../api/types";
import { BUTTON, INPUT, NO_RIGHT, PRIMARY } from "./ModificationForm";
import { Panel } from "./common";

interface Props {
  canEdit: boolean;
  report: (message: string) => void;
  fail: (err: unknown, fallback: string) => void;
}

interface TypeDraft {
  mit_number: string;
  manufacturer_id: number;
  notation: string;
  title: string;
}

interface EntryDraft {
  code: string;
  meaning: string;
}

const EMPTY_TYPE: TypeDraft = { mit_number: "", manufacturer_id: 0, notation: "", title: "" };
const EMPTY_ENTRY: EntryDraft = { code: "", meaning: "" };

export function CodeDictionary({ canEdit, report, fail }: Props) {
  const [types, setTypes] = useState<MarketType[] | null>(null);
  const [manufacturers, setManufacturers] = useState<MarketManufacturer[]>([]);
  const [manufacturerId, setManufacturerId] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const [draftSearch, setDraftSearch] = useState("");
  const [openId, setOpenId] = useState<number | null>(null);
  const [entries, setEntries] = useState<MarketCodeEntry[]>([]);
  const [entriesLoading, setEntriesLoading] = useState(false);
  const [typeDraft, setTypeDraft] = useState<TypeDraft | null>(null);
  const [entryDraft, setEntryDraft] = useState<EntryDraft>(EMPTY_ENTRY);
  const [editing, setEditing] = useState<(EntryDraft & { id: number }) | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const params = new URLSearchParams();
    if (manufacturerId !== null) params.set("manufacturer_id", String(manufacturerId));
    if (search) params.set("search", search);
    try {
      const rows = await api.get<MarketType[]>(`/meter-market/types?${params}`);
      setTypes([...rows].sort((a, b) =>
        (a.manufacturer ?? "Я").localeCompare(b.manufacturer ?? "Я", "ru")
        || a.mit_number.localeCompare(b.mit_number, "ru"),
      ));
    } catch (err) {
      fail(err, "Не удалось загрузить коды СИ");
    }
  }, [manufacturerId, search, fail]);

  const loadEntries = useCallback(async (typeId: number) => {
    setEntriesLoading(true);
    try {
      setEntries(await api.get<MarketCodeEntry[]>(`/meter-market/types/${typeId}/code-entries`));
    } catch (err) {
      fail(err, "Не удалось загрузить расшифровки");
    } finally {
      setEntriesLoading(false);
    }
  }, [fail]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    api.get<MarketManufacturer[]>("/meter-market/manufacturers").then(setManufacturers).catch(() => undefined);
  }, []);

  const openType = (typeId: number) => {
    if (openId === typeId) {
      setOpenId(null);
      setEditing(null);
      return;
    }
    setOpenId(typeId);
    setEntries([]);
    setEntryDraft(EMPTY_ENTRY);
    setEditing(null);
    void loadEntries(typeId);
  };

  const createType = async () => {
    if (!typeDraft) return;
    setBusy(true);
    try {
      const created = await api.post<{ id: number; mit_number: string }>("/meter-market/types", {
        ...typeDraft,
        notation: typeDraft.notation || null,
        title: typeDraft.title || null,
      });
      setTypeDraft(null);
      await load();
      setOpenId(created.id);
      setEntries([]);
      report(`Код СИ ${created.mit_number} добавлен`);
    } catch (err) {
      fail(err, "Не удалось добавить код СИ");
    } finally {
      setBusy(false);
    }
  };

  const saveEntry = async () => {
    if (openId === null) return;
    setBusy(true);
    try {
      await api.post(`/meter-market/types/${openId}/code-entries`, entryDraft);
      setEntryDraft(EMPTY_ENTRY);
      await Promise.all([loadEntries(openId), load()]);
      report(`Расшифровка ${entryDraft.code} сохранена`);
    } catch (err) {
      fail(err, "Не удалось сохранить расшифровку");
    } finally {
      setBusy(false);
    }
  };

  const saveEditing = async () => {
    if (!editing || openId === null) return;
    setBusy(true);
    try {
      await api.put(`/meter-market/code-entries/${editing.id}`, { code: editing.code, meaning: editing.meaning });
      setEditing(null);
      await Promise.all([loadEntries(openId), load()]);
      report(`Расшифровка ${editing.code} изменена`);
    } catch (err) {
      fail(err, "Не удалось изменить расшифровку");
    } finally {
      setBusy(false);
    }
  };

  const deleteEntry = async (entry: MarketCodeEntry) => {
    if (openId === null || !window.confirm(`Удалить расшифровку ${entry.code}?`)) return;
    try {
      await api.delete(`/meter-market/code-entries/${entry.id}`);
      await Promise.all([loadEntries(openId), load()]);
      report(`Расшифровка ${entry.code} удалена`);
    } catch (err) {
      fail(err, "Не удалось удалить расшифровку");
    }
  };

  return (
    <Panel
      title="Расшифровка кодов"
      subtitle="Ручные значения букв и составных кодов для каждого типа СИ. При разборе написаний ИИ ставит этот справочник выше описания типа и своих предположений."
      actions={
        <button type="button" className={PRIMARY} disabled={!canEdit} title={canEdit ? undefined : NO_RIGHT} onClick={() => setTypeDraft(EMPTY_TYPE)}>
          <Plus size={13} /> Добавить код СИ
        </button>
      }
    >
      <div className="mb-4 flex flex-wrap gap-2">
        <form className="relative" onSubmit={(event) => { event.preventDefault(); setSearch(draftSearch.trim()); }}>
          <Search size={13} className="absolute left-2.5 top-2.5 text-zinc-500" />
          <input className={`${INPUT} w-72 pl-7`} placeholder="ГРСИ, обозначение, производитель" value={draftSearch} onChange={(event) => setDraftSearch(event.target.value)} />
        </form>
        <select className={INPUT} value={manufacturerId ?? ""} onChange={(event) => setManufacturerId(event.target.value ? Number(event.target.value) : null)} aria-label="Производитель">
          <option value="" className="bg-zinc-900">Все производители</option>
          {manufacturers.map((manufacturer) => <option key={manufacturer.id} value={manufacturer.id} className="bg-zinc-900">{manufacturer.name}</option>)}
        </select>
        <span className="ml-auto self-center text-xs text-zinc-500">Кодов СИ: {types?.length ?? "…"}</span>
      </div>

      {typeDraft && (
        <div className="mb-4 grid gap-2 rounded-xl border border-indigo-500/20 bg-indigo-500/[0.04] p-3 lg:grid-cols-[10rem_16rem_1fr_1fr_auto]">
          <input className={INPUT} placeholder="Код СИ *" value={typeDraft.mit_number} onChange={(event) => setTypeDraft({ ...typeDraft, mit_number: event.target.value })} />
          <select className={INPUT} value={typeDraft.manufacturer_id} onChange={(event) => setTypeDraft({ ...typeDraft, manufacturer_id: Number(event.target.value) })} aria-label="Производитель нового кода">
            <option value={0} className="bg-zinc-900">Производитель *</option>
            {manufacturers.map((manufacturer) => <option key={manufacturer.id} value={manufacturer.id} className="bg-zinc-900">{manufacturer.name}</option>)}
          </select>
          <input className={INPUT} placeholder="Обозначение" value={typeDraft.notation} onChange={(event) => setTypeDraft({ ...typeDraft, notation: event.target.value })} />
          <input className={INPUT} placeholder="Наименование" value={typeDraft.title} onChange={(event) => setTypeDraft({ ...typeDraft, title: event.target.value })} />
          <div className="flex gap-2">
            <button type="button" className={BUTTON} onClick={() => setTypeDraft(null)}>Отмена</button>
            <button type="button" className={PRIMARY} disabled={busy || !typeDraft.mit_number.trim() || !typeDraft.manufacturer_id} onClick={() => void createType()}>Сохранить</button>
          </div>
        </div>
      )}

      {!canEdit && <p className="mb-3 text-xs text-zinc-500">{NO_RIGHT} — у вас просмотр.</p>}
      {!types ? (
        <div className="py-12 text-center text-sm text-zinc-600">Загружаю коды СИ…</div>
      ) : types.length === 0 ? (
        <p className="py-8 text-center text-sm text-zinc-500">По текущим фильтрам кодов СИ нет</p>
      ) : (
        <div className="max-h-[46rem] overflow-auto rounded-xl border border-white/[0.06]">
          <table className="w-full min-w-[760px] text-xs">
            <thead className="sticky top-0 z-10 bg-zinc-950 text-zinc-500">
              <tr>
                <th className="px-3 py-2 text-left font-medium">Код СИ</th>
                <th className="px-3 py-2 text-left font-medium">Обозначение</th>
                <th className="px-3 py-2 text-left font-medium">Производитель</th>
                <th className="px-3 py-2 text-right font-medium">Расшифровок</th>
                <th className="w-10 px-2 py-2" />
              </tr>
            </thead>
            <tbody>
              {types.map((type) => (
                <Fragment key={type.id}>
                  <tr className="border-t border-white/[0.05] text-zinc-300">
                    <td className="px-3 py-2 font-mono text-zinc-100">
                      <button type="button" className="hover:text-indigo-300" onClick={() => openType(type.id)}>{type.mit_number}</button>
                    </td>
                    <td className="px-3 py-2">{type.notation ?? "—"}</td>
                    <td className="px-3 py-2 text-zinc-400">{type.manufacturer ?? "не указан"}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{type.code_entries}</td>
                    <td className="px-2 py-2">
                      <button type="button" className="text-zinc-500 hover:text-zinc-200" aria-label={`${openId === type.id ? "Скрыть" : "Открыть"} расшифровки ${type.mit_number}`} onClick={() => openType(type.id)}>
                        {openId === type.id ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                      </button>
                    </td>
                  </tr>
                  {openId === type.id && (
                    <tr className="border-t border-white/[0.05] bg-white/[0.015]">
                      <td colSpan={5} className="px-5 py-4">
                        <div className="mb-2 text-xs text-zinc-500">{type.title ?? type.notation ?? type.mit_number}</div>
                        {entriesLoading ? (
                          <div className="py-5 text-center text-xs text-zinc-600">Загружаю расшифровки…</div>
                        ) : (
                          <table className="w-full text-xs">
                            <thead className="text-zinc-500">
                              <tr>
                                <th className="w-48 px-3 py-2 text-left font-medium">Буква / код</th>
                                <th className="px-3 py-2 text-left font-medium">Значение</th>
                                <th className="w-36 px-3 py-2 text-left font-medium">Действия</th>
                              </tr>
                            </thead>
                            <tbody>
                              {entries.map((entry) => (
                                <tr key={entry.id} className="border-t border-white/[0.05]">
                                  {editing?.id === entry.id ? (
                                    <>
                                      <td className="px-3 py-2"><input className={`${INPUT} w-full`} value={editing.code} onChange={(event) => setEditing({ ...editing, code: event.target.value })} /></td>
                                      <td className="px-3 py-2"><input className={`${INPUT} w-full`} value={editing.meaning} onChange={(event) => setEditing({ ...editing, meaning: event.target.value })} /></td>
                                      <td className="px-3 py-2">
                                        <div className="flex gap-2">
                                          <button type="button" className="text-indigo-300" disabled={busy || !editing.code.trim() || !editing.meaning.trim()} onClick={() => void saveEditing()}>Сохранить</button>
                                          <button type="button" className="text-zinc-500" onClick={() => setEditing(null)}>Отмена</button>
                                        </div>
                                      </td>
                                    </>
                                  ) : (
                                    <>
                                      <td className="px-3 py-2 font-mono text-zinc-100">{entry.code}</td>
                                      <td className="whitespace-pre-wrap px-3 py-2 text-zinc-300">{entry.meaning}</td>
                                      <td className="px-3 py-2">
                                        <div className="flex items-center gap-3">
                                          <button type="button" className="text-zinc-500 hover:text-zinc-200 disabled:opacity-40" disabled={!canEdit} onClick={() => setEditing({ id: entry.id, code: entry.code, meaning: entry.meaning })}>изменить</button>
                                          <button type="button" className="text-zinc-600 hover:text-red-400 disabled:opacity-40" disabled={!canEdit} aria-label={`Удалить ${entry.code}`} onClick={() => void deleteEntry(entry)}><Trash2 size={13} /></button>
                                        </div>
                                      </td>
                                    </>
                                  )}
                                </tr>
                              ))}
                              {entries.length === 0 && (
                                <tr className="border-t border-white/[0.05]"><td colSpan={3} className="px-3 py-4 text-center text-zinc-600">Для этого кода СИ расшифровок пока нет</td></tr>
                              )}
                              {canEdit && (
                                <tr className="border-t border-white/[0.08] bg-white/[0.02]">
                                  <td className="px-3 py-2"><input className={`${INPUT} w-full`} placeholder="Например, G3E" value={entryDraft.code} onChange={(event) => setEntryDraft({ ...entryDraft, code: event.target.value })} /></td>
                                  <td className="px-3 py-2"><input className={`${INPUT} w-full`} placeholder="Например, NB-IoT и RS-485" value={entryDraft.meaning} onChange={(event) => setEntryDraft({ ...entryDraft, meaning: event.target.value })} /></td>
                                  <td className="px-3 py-2"><button type="button" className={BUTTON} disabled={busy || !entryDraft.code.trim() || !entryDraft.meaning.trim()} onClick={() => void saveEntry()}><Plus size={13} /> Добавить</button></td>
                                </tr>
                              )}
                            </tbody>
                          </table>
                        )}
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
