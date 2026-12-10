import { Plus, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { api } from "../../api/client";
import type { MarketManufacturer, MarketType } from "../../api/types";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import { Drawer, DrawerBody, DrawerHeader } from "../board/Drawer";
import { confirmAction } from "../board/Feedback";
import { Field, InfoTip, Input, Select } from "../board/Field";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "../board/Modal";
import { SearchField } from "../board/SearchField";
import { EmptyState } from "../board/Surface";
import { Pagination, THead, TableFrame, Td, Th, Tr } from "../board/Table";
import { CodeEntries } from "./CodeEntries";
import { NO_RIGHT } from "./ModificationForm";
import { fmt } from "./format";
import { SkeletonTable } from "../board/Skeleton";

interface Props {
  canEdit: boolean;
  report: (message: string) => void;
  fail: (err: unknown, fallback: string) => void;
}

interface TypeDraft {
  mit_number: string;
  manufacturer_id: string | null;
  notation: string;
  title: string;
}

const EMPTY_TYPE: TypeDraft = { mit_number: "", manufacturer_id: null, notation: "", title: "" };
const ALL = "all";
const PAGE_SIZE = 50;

/**
 * «Расшифровка кодов» — справочник букв и составных кодов в обозначениях по каждому типу СИ (разделы 144–145).
 *
 * 07.12.2026 (раздел 163): было — раскрывающиеся строки, внутри которых форма, список и проверка на всю ширину;
 * таблица уезжала вниз. Теперь таблица типов остаётся на месте, а расшифровки открываются в широкой боковой
 * панели. Несохранённый ввод не теряется: панель не закрывается щелчком мимо, а крестик/Esc спрашивают.
 */
export function CodeDictionary({ canEdit, report, fail }: Props) {
  const [types, setTypes] = useState<MarketType[] | null>(null);
  const [manufacturers, setManufacturers] = useState<MarketManufacturer[]>([]);
  const [manufacturerId, setManufacturerId] = useState<string>(ALL);
  const [draftSearch, setDraftSearch] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [openId, setOpenId] = useState<number | null>(null);
  const [typeDraft, setTypeDraft] = useState<TypeDraft | null>(null);
  // Несохранённый ввод в панели: перед закрытием спрашиваем, чтобы набранное не пропало.
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(draftSearch.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [draftSearch]);
  useEffect(() => setPage(0), [search, manufacturerId]);

  const load = useCallback(async () => {
    const params = new URLSearchParams();
    if (manufacturerId !== ALL) params.set("manufacturer_id", manufacturerId);
    if (search) params.set("search", search);
    try {
      const rows = await api.get<MarketType[]>(`/meter-market/types?${params}`);
      setTypes(
        [...rows].sort((a, b) => (a.manufacturer ?? "Я").localeCompare(b.manufacturer ?? "Я", "ru") || a.mit_number.localeCompare(b.mit_number, "ru")),
      );
    } catch (err) {
      fail(err, "Не удалось загрузить коды СИ");
    }
  }, [manufacturerId, search, fail]);

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    api.get<MarketManufacturer[]>("/meter-market/manufacturers").then(setManufacturers).catch(() => undefined);
  }, []);

  const manufacturerOptions = useMemo(
    () => [{ id: ALL, label: "Все производители" }, ...manufacturers.map((m) => ({ id: String(m.id), label: m.name }))],
    [manufacturers],
  );
  const opened = types?.find((type) => type.id === openId) ?? null;
  const pageRows = (types ?? []).slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);

  const close = async () => {
    if (
      dirty &&
      !(await confirmAction({
        title: "Закрыть без сохранения?",
        description: "В панели есть несохранённая расшифровка.",
        confirmLabel: "Закрыть",
        tone: "danger",
      }))
    )
      return;
    setDirty(false);
    setOpenId(null);
  };

  const createType = async () => {
    if (!typeDraft?.manufacturer_id) return;
    setBusy(true);
    try {
      const created = await api.post<{ id: number; mit_number: string }>("/meter-market/types", {
        mit_number: typeDraft.mit_number.trim(),
        manufacturer_id: Number(typeDraft.manufacturer_id),
        notation: typeDraft.notation.trim() || null,
        title: typeDraft.title.trim() || null,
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
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <SearchField className="min-w-[16rem] flex-1" label="Поиск по кодам СИ" placeholder="ГРСИ, обозначение, производитель" value={draftSearch} onChange={setDraftSearch} />
        <Select ariaLabel="Производитель" className="w-60" value={manufacturerId} onChange={setManufacturerId} options={manufacturerOptions} />
        <span className="flex items-center gap-1 px-1 text-[13px] text-zinc-400">
          Кодов СИ: {types ? fmt(types.length) : "…"}
          <InfoTip>
            Ручные значения букв и кодов в обозначениях по каждому типу. При разборе написаний этот справочник главнее описания типа и
            предположений ИИ.
          </InfoTip>
        </span>
        <Button variant="primary" icon={Plus} disabled={!canEdit} title={canEdit ? undefined : NO_RIGHT} onClick={() => setTypeDraft(EMPTY_TYPE)}>
          Добавить код СИ
        </Button>
      </div>

      {!types ? (
        <SkeletonTable rows={10} columns={4} />
      ) : types.length === 0 ? (
        <EmptyState title="Ничего не найдено" description="Измените поиск или производителя." />
      ) : (
        <>
          <TableFrame className="max-h-[calc(100vh-14rem)]">
            <THead>
              <tr>
                <Th className="w-40">Код СИ</Th>
                <Th>Обозначение</Th>
                <Th>Производитель</Th>
                <Th align="right">Расшифровок</Th>
                <Th>Проверка</Th>
              </tr>
            </THead>
            <tbody>
              {pageRows.map((type) => (
                <Tr
                  key={type.id}
                  interactive
                  selected={type.id === openId}
                  tabIndex={0}
                  aria-label={`Открыть расшифровки ${type.mit_number}`}
                  onClick={() => {
                    // Выделение текста мышью (скопировать код СИ) не должно открывать панель.
                    if (!window.getSelection()?.toString()) setOpenId(type.id);
                  }}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      setOpenId(type.id);
                    }
                  }}
                >
                  <Td className="whitespace-nowrap font-mono text-zinc-100">{type.mit_number}</Td>
                  <Td className="max-w-[22rem]">
                    <span className="block truncate text-zinc-200">{type.notation ?? "—"}</span>
                  </Td>
                  <Td className="text-zinc-400">{type.manufacturer ?? "не указан"}</Td>
                  <Td align="right" className={type.code_entries ? "text-zinc-200" : "text-zinc-500"}>
                    {type.code_entries}
                  </Td>
                  <Td>
                    {type.codes_confirmed ? (
                      <Chip color="green">
                        <ShieldCheck size={12} /> проверена
                      </Chip>
                    ) : type.code_entries ? (
                      <Chip color="amber">не проверена</Chip>
                    ) : (
                      <span className="text-zinc-500">—</span>
                    )}
                  </Td>
                </Tr>
              ))}
            </tbody>
          </TableFrame>
          <Pagination page={page} pageSize={PAGE_SIZE} total={types.length} onPage={setPage} />
        </>
      )}

      <Drawer isOpen={opened !== null} onOpenChange={(open) => !open && void close()} size="xl" isDismissable={!dirty} label="Расшифровки кода СИ">
        {opened && (
          <>
            <DrawerHeader
              title={
                <>
                  <span className="font-mono">{opened.mit_number}</span> · {opened.notation ?? opened.title ?? "без обозначения"}
                </>
              }
              description={[opened.manufacturer, opened.title && opened.title !== opened.notation ? opened.title : null].filter(Boolean).join(" · ")}
              onClose={() => void close()}
            />
            <DrawerBody>
              {!canEdit && <p className="mb-4 text-[13px] text-zinc-500">{NO_RIGHT} — у вас просмотр.</p>}
              <CodeEntries key={opened.id} type={opened} canEdit={canEdit} report={report} fail={fail} onChanged={load} onDirtyChange={setDirty} />
            </DrawerBody>
          </>
        )}
      </Drawer>

      <Modal isOpen={typeDraft !== null} onOpenChange={(open) => !open && setTypeDraft(null)} isDismissable={false}>
        {typeDraft && (
          <>
            <ModalHeader title="Новый код СИ" description="Тип, которого ещё нет в справочнике: потом добавьте ему расшифровки." onClose={() => setTypeDraft(null)} />
            <ModalBody className="grid gap-3">
              <Field label="Код СИ (номер ГРСИ) *">
                <Input autoFocus placeholder="Например, 71234-18" value={typeDraft.mit_number} onChange={(e) => setTypeDraft({ ...typeDraft, mit_number: e.target.value })} />
              </Field>
              <Select
                label="Производитель *"
                placeholder="Выберите производителя"
                value={typeDraft.manufacturer_id}
                onChange={(v) => setTypeDraft({ ...typeDraft, manufacturer_id: v })}
                options={manufacturers.map((m) => ({ id: String(m.id), label: m.name }))}
              />
              <Field label="Обозначение">
                <Input placeholder="МИРТЕК-12-РУ" value={typeDraft.notation} onChange={(e) => setTypeDraft({ ...typeDraft, notation: e.target.value })} />
              </Field>
              <Field label="Наименование">
                <Input placeholder="Счётчики электрической энергии однофазные" value={typeDraft.title} onChange={(e) => setTypeDraft({ ...typeDraft, title: e.target.value })} />
              </Field>
            </ModalBody>
            <ModalFooter>
              <Button variant="ghost" onClick={() => setTypeDraft(null)}>
                Отмена
              </Button>
              <Button variant="primary" busy={busy} disabled={!typeDraft.mit_number.trim() || !typeDraft.manufacturer_id} onClick={() => void createType()}>
                Добавить
              </Button>
            </ModalFooter>
          </>
        )}
      </Modal>
    </div>
  );
}
