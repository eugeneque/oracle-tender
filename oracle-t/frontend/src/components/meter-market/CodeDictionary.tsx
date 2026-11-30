import { ChevronRight, Plus, Search } from "lucide-react";
import { Fragment, useCallback, useEffect, useState } from "react";

import { api } from "../../api/client";
import type { MarketManufacturer, MarketType } from "../../api/types";
import { BUTTON, INPUT, NO_RIGHT, PRIMARY } from "./ModificationForm";
import { CodeEntries } from "./CodeEntries";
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

const EMPTY_TYPE: TypeDraft = { mit_number: "", manufacturer_id: 0, notation: "", title: "" };

export function CodeDictionary({ canEdit, report, fail }: Props) {
  const [types, setTypes] = useState<MarketType[] | null>(null);
  const [manufacturers, setManufacturers] = useState<MarketManufacturer[]>([]);
  const [manufacturerId, setManufacturerId] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const [draftSearch, setDraftSearch] = useState("");
  const [openId, setOpenId] = useState<number | null>(null);
  const [typeDraft, setTypeDraft] = useState<TypeDraft | null>(null);
  // Несохранённый ввод в раскрытом блоке: перед сворачиванием спрашиваем, чтобы набранное не пропало.
  const [dirty, setDirty] = useState(false);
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

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    api.get<MarketManufacturer[]>("/meter-market/manufacturers").then(setManufacturers).catch(() => undefined);
  }, []);

  const openType = (typeId: number) => {
    if (dirty && !window.confirm("Есть несохранённая расшифровка. Закрыть без сохранения?")) return;
    setDirty(false);
    setOpenId(openId === typeId ? null : typeId);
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
      setDirty(false);
      setOpenId(created.id);
      report(`Код СИ ${created.mit_number} добавлен`);
    } catch (err) {
      fail(err, "Не удалось добавить код СИ");
    } finally {
      setBusy(false);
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
        <div className="max-h-[calc(100vh-10rem)] overflow-auto rounded-xl border border-white/[0.06]">
          <table className="w-full min-w-[820px] text-sm">
            <thead className="sticky top-0 z-10 bg-zinc-950 text-xs text-zinc-500">
              <tr>
                <th className="w-12 px-3 py-3" />
                <th className="w-40 px-4 py-3 text-left font-medium">Код СИ</th>
                <th className="px-4 py-3 text-left font-medium">Обозначение</th>
                <th className="w-[28%] px-4 py-3 text-left font-medium">Производитель</th>
                <th className="w-36 px-4 py-3 text-right font-medium">Расшифровок</th>
                <th className="w-44 px-4 py-3" />
              </tr>
            </thead>
            <tbody>
              {types.map((type) => {
                const isOpen = openId === type.id;
                return (
                  <Fragment key={type.id}>
                    <tr
                      className={`cursor-pointer border-t border-white/[0.05] text-zinc-300 transition-colors ${isOpen ? "bg-indigo-500/10" : "hover:bg-white/[0.04]"}`}
                      onClick={() => {
                        // Выделение текста мышью (скопировать код СИ) не должно раскрывать строку.
                        if (!window.getSelection()?.toString()) openType(type.id);
                      }}
                    >
                      <td className="px-3 py-3 text-zinc-500">
                        <ChevronRight size={16} className={`mx-auto transition-transform ${isOpen ? "rotate-90 text-indigo-300" : ""}`} />
                      </td>
                      <td className="whitespace-nowrap px-4 py-3 font-mono text-zinc-100">{type.mit_number}</td>
                      <td className="px-4 py-3">{type.notation ?? "—"}</td>
                      <td className="px-4 py-3 text-zinc-400">{type.manufacturer ?? "не указан"}</td>
                      <td className={`px-4 py-3 text-right tabular-nums ${type.code_entries ? "text-zinc-200" : "text-zinc-600"}`}>{type.code_entries}</td>
                      <td className="px-4 py-2 text-right">
                        <button
                          type="button"
                          className={`${BUTTON} w-32 justify-center`}
                          aria-expanded={isOpen}
                          aria-label={`${isOpen ? "Свернуть" : "Открыть"} расшифровки ${type.mit_number}`}
                          onClick={(event) => { event.stopPropagation(); openType(type.id); }}
                        >
                          {isOpen ? "Свернуть" : !canEdit ? "Посмотреть" : type.code_entries ? "Редактировать" : "Заполнить"}
                        </button>
                      </td>
                    </tr>
                    {isOpen && (
                      <tr className="bg-indigo-500/[0.03]">
                        <td colSpan={6} className="border-l-2 border-indigo-500 px-6 py-5">
                          <CodeEntries type={type} canEdit={canEdit} report={report} fail={fail} onChanged={load} onDirtyChange={setDirty} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
