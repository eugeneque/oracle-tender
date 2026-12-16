import { AlertTriangle, Pencil, Plus, Search, ShieldCheck, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";

import { api } from "../../api/client";
import type { MarketCodeEffect, MarketCodeEntry, MarketCodePreview, MarketType } from "../../api/types";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import { DrawerSection } from "../board/Drawer";
import { confirmAction } from "../board/Feedback";
import { InfoTip, Input } from "../board/Field";
import { Banner, EmptyState } from "../board/Surface";
import { THead, TableFrame, Td, Th, Tr } from "../board/Table";
import { ConfirmCodesDialog } from "./ConfirmCodesDialog";
import { reasonQuery, withReason } from "./reasonPrompt";
import { fmt } from "./format";
import { plural } from "../../utils/format";
import { SkeletonTable } from "../board/Skeleton";

interface Draft {
  code: string;
  meaning: string;
}

const EMPTY: Draft = { code: "", meaning: "" };
const filled = (draft: Draft) => Boolean(draft.code.trim() && draft.meaning.trim());
const TEXTAREA =
  "block w-full resize-y rounded-[10px] border border-white/10 bg-white/[0.03] px-3 py-2 text-sm text-zinc-100 outline-none placeholder:text-zinc-500 focus:border-indigo-400/60";

/**
 * Расшифровки одного типа СИ — тело боковой панели «Расшифровки кодов».
 *
 * 30.11.2026, замечание пользователя «редактировать неудобно»: добавление сверху (Enter), правка в строке
 * (Enter — сохранить, Esc — отменить), значение — в многострочном поле.
 *
 * 07.12.2026 (раздел 163): на компонентах BoardUI — статус проверки баннером, расшифровки таблицей, длинная
 * памятка «как писать значение» — под «?». Подтверждения — `confirmAction` вместо `window.confirm`.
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
  /** Перечитать список типов — в нём счётчик расшифровок и отметка проверки. */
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
  // Итог последней правки (14.12.2026, раздел 191): «внесла GB04 — не сработала» больше не остаётся загадкой —
  // сразу видно, в скольких обозначениях код найден, что изменилось и почему остальное нет.
  const [effect, setEffect] = useState<{ action: string; data: MarketCodeEffect } | null>(null);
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
  useEffect(() => {
    void load();
  }, [load]);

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

  const original = entries?.find((entry) => entry.id === editing?.id);
  const editChanged = Boolean(editing && original && (editing.code !== original.code || editing.meaning !== original.meaning));
  const dirty = editChanged || Boolean(draft.code.trim() || draft.meaning.trim());
  useEffect(() => {
    onDirtyChange(dirty);
  }, [dirty, onDirtyChange]);

  const add = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || !filled(draft)) return;
    setBusy(true);
    try {
      const saved = await api.post<{ effect?: MarketCodeEffect }>(`/meter-market/types/${type.id}/code-entries`, draft);
      if (saved.effect) setEffect({ action: `Добавлен код ${draft.code.trim()}`, data: saved.effect });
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

  const startEditing = async (entry: MarketCodeEntry) => {
    if (!canEdit || editing?.id === entry.id) return;
    if (
      editChanged &&
      !(await confirmAction({ title: "Отменить несохранённую правку?", description: `Изменения в строке ${editing?.code ?? ""} не сохранены.`, confirmLabel: "Отменить правку", tone: "danger" }))
    )
      return;
    setEditing({ id: entry.id, code: entry.code, meaning: entry.meaning });
  };

  const saveEditing = async () => {
    if (busy || !editing || !filled(editing)) return;
    setBusy(true);
    try {
      const done = await withReason(`Почему меняете расшифровку ${editing.code.trim()}?`, (reason) =>
        api.put<{ effect?: MarketCodeEffect }>(`/meter-market/code-entries/${editing.id}`, { code: editing.code, meaning: editing.meaning, ...reason }));
      if (done === null) return;
      if (done.effect) setEffect({ action: `Изменён код ${editing.code.trim()}`, data: done.effect });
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
      // Esc в строке отменяет только правку строки, а не закрывает всю панель.
      event.preventDefault();
      event.stopPropagation();
      setEditing(null);
    } else if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void saveEditing();
    }
  };

  const remove = async (entry: MarketCodeEntry) => {
    const ok = await confirmAction({
      title: `Удалить расшифровку ${entry.code}?`,
      description: "Обозначения с этим кодом перестанут читаться по нему — интерфейс и исполнение возьмутся из модификации.",
      confirmLabel: "Удалить",
      tone: "danger",
    });
    if (!ok) return;
    try {
      const done = await withReason(`Почему удаляете расшифровку ${entry.code}?`, (reason) =>
        api.delete<{ effect?: MarketCodeEffect }>(`/meter-market/code-entries/${entry.id}${reasonQuery(reason)}`));
      if (done === null) return;
      if (done.effect) setEffect({ action: `Удалён код ${entry.code}`, data: done.effect });
      if (editing?.id === entry.id) setEditing(null);
      await Promise.all([load(), onChanged()]);
      report(`Расшифровка ${entry.code} удалена`);
    } catch (err) {
      fail(err, "Не удалось удалить расшифровку");
    }
  };

  return (
    <div>
      {preview && <ConfirmationBar preview={preview} canEdit={canEdit} onOpen={() => setConfirming(true)} />}
      {preview && (
        <ConfirmCodesDialog
          isOpen={confirming}
          type={type}
          preview={preview}
          onClose={() => setConfirming(false)}
          onSaved={async (confirmed, kept) => {
            setConfirming(false);
            await Promise.all([load(), onChanged()]);
            report(
              confirmed
                ? "Расшифровка отмечена проверенной — интерфейс по коду теперь главнее модификации" +
                    (kept ? `; у ${kept} обозначений оставлен интерфейс модификации` : "")
                : "Отметка снята — расхождения с модификацией снова на согласовании",
            );
          }}
          fail={fail}
        />
      )}

      <DrawerSection
        title={`Расшифровки${entries ? ` · ${entries.length}` : ""}`}
        action={
          <InfoTip label="Как писать значение">
            Чтобы код давал интерфейс, назовите канал: RS-485, GSM, NB-IoT, NB-Fi, ZigBee, Bluetooth, PLC, RF, LoRaWAN, Wi-Fi, Ethernet или «mod»
            (место под сменный модуль). Исполнение — словами «DIN-рейка», «шкафное», «сплит». «(n)» или «/n» в коде — любой номер.
          </InfoTip>
        }
      >
        {canEdit && (
          <form onSubmit={(event) => void add(event)} className="mb-3 flex flex-wrap gap-2">
            {/* Ширину задаёт обёртка: у поля набора своё `w-full`, а классы без tailwind-merge не перекрываются. */}
            <div className="w-40">
              <Input
                ref={codeRef}
                className="font-mono"
                aria-label="Буква / код"
                placeholder="Код, напр. G3E"
                value={draft.code}
                onChange={(event) => setDraft({ ...draft, code: event.target.value })}
              />
            </div>
            <div className="min-w-[14rem] flex-1">
              <Input
                aria-label="Значение"
                placeholder="Значение, напр. NB-IoT и RS-485"
                value={draft.meaning}
                onChange={(event) => setDraft({ ...draft, meaning: event.target.value })}
              />
            </div>
            <Button type="submit" variant="primary" icon={Plus} busy={busy && !editing} disabled={!filled(draft)}>
              Добавить
            </Button>
          </form>
        )}

        {effect && <EffectBanner action={effect.action} effect={effect.data} onDismiss={() => setEffect(null)} />}

        {!entries ? (
          <SkeletonTable rows={8} columns={4} />
        ) : entries.length === 0 ? (
          <EmptyState title="Расшифровок пока нет" description={canEdit ? "Добавьте первый код в строке выше." : undefined} />
        ) : (
          <TableFrame>
            <THead>
              <tr>
                <Th className="w-48">Код</Th>
                <Th>Значение и как понято</Th>
                {canEdit && <Th className="w-24" />}
              </tr>
            </THead>
            <tbody>
              {entries.map((entry) =>
                editing?.id === entry.id ? (
                  <Tr key={entry.id} selected>
                    <Td className="w-48 max-w-[12rem] align-top">
                      <Input
                        autoFocus
                        className="font-mono"
                        aria-label="Буква / код"
                        value={editing.code}
                        onChange={(event) => setEditing({ ...editing, code: event.target.value })}
                        onKeyDown={onEditKey}
                      />
                    </Td>
                    <Td className="align-top">
                      <textarea
                        className={TEXTAREA}
                        aria-label="Значение"
                        rows={Math.max(2, editing.meaning.split("\n").length)}
                        value={editing.meaning}
                        onChange={(event) => setEditing({ ...editing, meaning: event.target.value })}
                        onKeyDown={onEditKey}
                      />
                      <p className="mt-1 text-xs text-zinc-500">Enter — сохранить · Shift+Enter — новая строка · Esc — отменить</p>
                    </Td>
                    <Td className="align-top">
                      <div className="flex flex-col gap-1.5">
                        <Button size="sm" variant="primary" busy={busy} disabled={!filled(editing)} onClick={() => void saveEditing()}>
                          Сохранить
                        </Button>
                        <Button size="sm" variant="ghost" disabled={busy} onClick={() => setEditing(null)}>
                          Отмена
                        </Button>
                      </div>
                    </Td>
                  </Tr>
                ) : (
                  <Tr key={entry.id} interactive={canEdit} onDoubleClick={() => void startEditing(entry)}>
                    <Td className="w-48 max-w-[12rem] align-top">
                      {/* Не Chip: из описаний типа приходят и длинные «коды» вроде «(нет символа — …)» — их переносим. */}
                      <span className="inline-block max-w-full break-words rounded-md bg-white/[0.06] px-1.5 py-0.5 font-mono text-[13px] text-zinc-100">
                        {entry.code}
                      </span>
                    </Td>
                    <Td className="align-top">
                      <span className="whitespace-pre-wrap text-zinc-200">{entry.meaning}</span>
                      <EntryRoles item={roles.get(entry.id)} />
                    </Td>
                    {canEdit && (
                      <Td className="align-top">
                        <div className="flex justify-end gap-0.5">
                          <Button size="sm" variant="ghost" iconOnly icon={Pencil} aria-label={`Изменить ${entry.code}`} title="Изменить" onClick={() => void startEditing(entry)} />
                          <Button size="sm" variant="ghost" iconOnly icon={Trash2} aria-label={`Удалить ${entry.code}`} title="Удалить" className="hover:!text-red-300" onClick={() => void remove(entry)} />
                        </div>
                      </Td>
                    )}
                  </Tr>
                ),
              )}
            </tbody>
          </TableFrame>
        )}
      </DrawerSection>

      <DrawerSection
        title="Проверка: как читаются обозначения"
        action={
          <InfoTip>
            Самые частые обозначения типа в поверках — по текущему справочнику. Цветом — группы, в которых найден код; пунктиром — не расшифрованные.
          </InfoTip>
        }
      >
        <form onSubmit={(event) => void runProbe(event)} className="mb-3 flex gap-2">
          <Input
            className="flex-1 font-mono text-[13px]"
            placeholder="Вставьте обозначение из Аршина"
            value={probe}
            onChange={(e) => setProbe(e.target.value)}
            aria-label="Обозначение для проверки"
          />
          <Button type="submit" icon={Search} disabled={!probe.trim()}>
            Проверить
          </Button>
          {probed && (
            <Button variant="ghost" onClick={() => setProbed(null)}>
              К частым
            </Button>
          )}
        </form>
        {probed ? (
          <SampleTable samples={probed} />
        ) : preview ? (
          preview.samples.length ? (
            <SampleTable samples={preview.samples} />
          ) : (
            <p className="text-[13px] text-zinc-500">Поверок с обозначениями этого типа пока нет — проверьте своё обозначение.</p>
          )
        ) : (
          <p className="text-[13px] text-zinc-500">Загружаю…</p>
        )}
      </DrawerSection>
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
  return (
    <div className="mb-6">
      {confirmed ? (
        <Banner
          tone="success"
          icon={ShieldCheck}
          title="Расшифровка проверена"
          action={
            preview.confirmed_by_table ? undefined : canEdit ? (
              <Button size="sm" variant="ghost" onClick={onOpen}>
                Снять отметку
              </Button>
            ) : undefined
          }
        >
          Интерфейс по коду в обозначении главнее модификации{preview.confirmed_by_table ? " (по таблице кодов интерфейса)" : ""}.
        </Banner>
      ) : (
        <Banner
          tone="warn"
          icon={AlertTriangle}
          title="Расшифровка не проверена"
          action={
            canEdit ? (
              <Button size="sm" variant="primary" onClick={onOpen}>
                Подтвердить
              </Button>
            ) : undefined
          }
        >
          {conflicts.variants
            ? `${fmt(conflicts.variants)} обозначений (${fmt(conflicts.verifications)} поверок) расходятся с модификацией и ждут согласования.`
            : "Расхождений с модификацией нет — найденные коды уже применяются."}
        </Banner>
      )}
    </div>
  );
}

function EntryRoles({ item }: { item?: MarketCodePreview["entries"][number] }) {
  if (!item) return null;
  if (item.ignored) {
    return (
      <span className="mt-1 flex items-center gap-1 text-xs text-amber-300">
        <AlertTriangle size={11} /> Код не распознан и не применяется: допустимы буквы и цифры, «(n)» или «/n» для номера.
      </span>
    );
  }
  if (!item.roles.length) return <span className="mt-1 block text-xs text-zinc-500">не влияет на интерфейс, исполнение и тип ПУ</span>;
  return (
    <span className="mt-1 flex flex-wrap gap-1">
      {item.roles.map((role) => (
        <Chip key={role} size="sm" color="blue">
          {role}
        </Chip>
      ))}
    </span>
  );
}

function SampleTable({ samples }: { samples: MarketCodePreview["samples"] }) {
  return (
    <TableFrame>
      <THead>
        <tr>
          <Th>Обозначение и группы кодов</Th>
          <Th align="right">Поверок</Th>
          <Th>Интерфейс</Th>
          <Th>Исполнение</Th>
          <Th>Тип ПУ</Th>
        </tr>
      </THead>
      <tbody>
        {samples.map((sample) => (
          <Tr key={sample.raw}>
            <Td className="align-top">
              <div className="break-all font-mono text-zinc-200">{sample.raw}</div>
              <div className="mt-1 flex flex-wrap gap-1">
                {sample.groups.map((group, index) => (
                  <span
                    key={`${group.text}-${index}`}
                    title={group.codes.length ? `коды справочника: ${group.codes.join(" + ")}` : "в справочнике не найдено"}
                    className={`rounded px-1 font-mono text-[11px] ${group.codes.length ? "bg-sky-500/15 text-sky-200" : "border border-dashed border-white/15 text-zinc-500"}`}
                  >
                    {group.text}
                    {group.codes.length > 0 && <span className="ml-1 text-[10px] opacity-60">{group.codes.join("+")}</span>}
                  </span>
                ))}
              </div>
            </Td>
            <Td align="right" className="align-top text-zinc-500">
              {sample.count === null ? "—" : fmt(sample.count)}
            </Td>
            <Td className="align-top" title={sample.interface_note ?? undefined}>
              {sample.interface ??
                (sample.interface_review ? (
                  <span className="text-amber-300">на согласовании{sample.interface_suggested ? `: ${sample.interface_suggested}` : ""}</span>
                ) : (
                  <span className="text-zinc-500">от модификации</span>
                ))}
            </Td>
            <Td className="align-top" title={sample.design_note ?? undefined}>
              {sample.design ?? <span className="text-zinc-500">—</span>}
            </Td>
            <Td className="align-top">{sample.phase ?? <span className="text-zinc-500">—</span>}</Td>
          </Tr>
        ))}
      </tbody>
    </TableFrame>
  );
}

/** Итог правки справочника: где код найден, сколько обозначений изменилось и почему остальные — нет. */
function EffectBanner({ action, effect, onDismiss }: { action: string; effect: MarketCodeEffect; onDismiss: () => void }) {
  const changed = `изменилось ${fmt(effect.changed)} ${plural(effect.changed, "обозначение", "обозначения", "обозначений")}`;
  const title = !effect.code
    ? `${action}: ${changed}`
    : effect.found === 0
      ? `${action}: в обозначениях типа не встретился`
      : `${action}: найден в ${fmt(effect.found)} ${plural(effect.found, "обозначении", "обозначениях", "обозначениях")}, ${changed}`;
  return (
    <div className="mb-3">
      <Banner tone={effect.warning ? "warn" : "success"} icon={effect.warning ? AlertTriangle : ShieldCheck} title={title} onDismiss={onDismiss}>
        {effect.warning && <p>{effect.warning}</p>}
        {effect.kept.length > 0 && (
          <ul className="mt-1 space-y-0.5">
            {effect.kept.map((item) => (
              <li key={item.reason}>
                Без изменений {fmt(item.count)} — {item.reason}
                <span className="block truncate font-mono text-xs opacity-70" title={item.example}>
                  например {item.example}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Banner>
    </div>
  );
}
