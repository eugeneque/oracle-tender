import { useId, useState } from "react";

import type { MarketModification } from "../../api/types";
import { Button } from "../board/Button";
import { DrawerBody, DrawerFooter } from "../board/Drawer";
import { Checkbox, Field, Input, Select } from "../board/Field";

/** Общие стили и форма модификации справочника «Рынка ПУ»: очередь «Разметить», справочник и детализация. */

// 07.12.2026 (раздел 163): размеры — как у компонентов BoardUI (`board/Button` sm и `board/Field`), чтобы экраны,
// ещё не переведённые на компоненты, не отличались высотой: поле 36 px, кнопка 32 px.
export const INPUT =
  "h-9 rounded-[10px] border border-white/10 bg-white/[0.03] px-3 text-sm text-zinc-100 outline-none placeholder:text-zinc-500 focus:border-indigo-400/60";
export const BUTTON =
  "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg border border-white/10 bg-white/[0.04] px-2.5 text-[13px] font-medium text-zinc-200 hover:bg-white/[0.08] disabled:cursor-not-allowed disabled:opacity-40";
export const PRIMARY =
  "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg bg-indigo-500 px-2.5 text-[13px] font-medium text-snow hover:bg-indigo-600 disabled:cursor-not-allowed disabled:opacity-40";
export const DESIGNS: { value: string; label: string }[] = [
  { value: "din", label: "DIN-рейка" },
  { value: "cabinet", label: "Шкафное" },
  { value: "split", label: "Сплит" },
  { value: "nd", label: "нет данных" },
];
export const NO_RIGHT = "Справочник правят аналитик и администратор";

export type ModValues = Partial<Pick<MarketModification, "name" | "phase" | "design" | "interface" | "mpi_years" | "comment" | "in_rpp" | "score" | "rpp_included_at" | "smart_890">>;

const SMART_OPTIONS = [
  { id: "ai", label: "Решает ИИ" },
  { id: "yes", label: "Да — интеллектуальный" },
  { id: "no", label: "Нет — простейший" },
];

/**
 * Форма модификации (раздел 163: на полях BoardUI). `layout="drawer"` — тело и подвал боковой панели прибора,
 * кнопки внизу панели; `inline` — блок в очереди «Разметить».
 */
export function ModificationForm({
  initial,
  submitLabel,
  onSubmit,
  onCancel,
  layout = "inline",
  note,
}: {
  initial: ModValues;
  submitLabel: string;
  onSubmit: (values: ModValues) => Promise<void>;
  onCancel: () => void;
  layout?: "inline" | "drawer";
  /** Одна строка над полями: что затронет правка. */
  note?: string;
}) {
  const formId = useId();
  const isNew = (initial as Partial<MarketModification>).id === undefined;
  // Исходные значения в виде формы. Тип ПУ не подставляем: до 07.12.2026 пустой тип ПУ показывался как «1ф» и
  // молча записывался при любом сохранении (НАРТИС-100.121RL в отчёте «нет данных», а в форме — «1ф»).
  const [start] = useState<ModValues>(() => ({
    design: "nd",
    ...initial,
    phase: initial.phase || null,
    // В форме — только ручное решение; вердикт ИИ показан в таблице и не должен стать ручным при правке.
    smart_890: (initial as Partial<MarketModification>).smart_890_source === "manual" ? initial.smart_890 : null,
  }));
  const [values, setValues] = useState<ModValues>(start);
  /**
   * У существующей модификации отправляем только изменённые поля. Раньше форма слала всё: правка комментария
   * помечала локализацию (РПП, баллы, дата) ручной — и она переставала обновляться из ГИСП, а в журнал правок
   * попадали «изменения» вида «пусто → пусто».
   */
  const changedValues = (): ModValues => {
    if (isNew) return values;
    const same = (a: unknown, b: unknown) => (a ?? "") === (b ?? "") || (a === "" && b == null) || (a == null && b === "");
    const out: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(values)) {
      if (!same(value, (start as Record<string, unknown>)[key])) out[key] = value;
    }
    // РПП, баллы и дата сохраняются вместе: сервер помечает локализацию ручной целиком.
    if (["in_rpp", "score", "rpp_included_at"].some((key) => key in out)) {
      out.in_rpp = values.in_rpp ?? false;
      out.score = values.score ?? null;
      out.rpp_included_at = values.rpp_included_at ?? null;
    }
    return out as ModValues;
  };
  const [busy, setBusy] = useState(false);
  const set = (patch: ModValues) => setValues((prev) => ({ ...prev, ...patch }));
  const fields = (
    <form
      id={formId}
      className="grid grid-cols-2 gap-x-3 gap-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const payload = changedValues();
        if (Object.keys(payload).length === 0) {
          onCancel();
          return;
        }
        setBusy(true);
        try {
          await onSubmit(payload);
        } finally {
          setBusy(false);
        }
      }}
    >
      {note && <p className="col-span-2 text-xs text-zinc-500">{note}</p>}
      <Field label="Название" className="col-span-2">
        <Input value={values.name ?? ""} onChange={(e) => set({ name: e.target.value })} required />
      </Field>
      <Select
        label="Тип ПУ"
        value={values.phase || "nd"}
        onChange={(phase) => set({ phase: phase === "nd" ? null : phase })}
        options={[
          { id: "nd", label: "Не определено" },
          { id: "1ф", label: "1ф — однофазный" },
          { id: "3ф", label: "3ф — трёхфазный" },
        ]}
      />
      <Select label="Исполнение" value={values.design ?? "nd"} onChange={(design) => set({ design })} options={DESIGNS.map((d) => ({ id: d.value, label: d.label }))} />
      <Field label="Интерфейс" className="col-span-2">
        <Input placeholder="Например: RS, PLC" value={values.interface ?? ""} onChange={(e) => set({ interface: e.target.value })} />
      </Field>
      <Field label="МПИ, лет">
        <Input type="number" value={values.mpi_years ?? ""} onChange={(e) => set({ mpi_years: e.target.value ? Number(e.target.value) : null })} />
      </Field>
      <Select
        label="ПП 890"
        value={values.smart_890 === true ? "yes" : values.smart_890 === false ? "no" : "ai"}
        onChange={(v) => set({ smart_890: v === "ai" ? null : v === "yes" })}
        options={SMART_OPTIONS}
      />
      <Checkbox className="col-span-2" isSelected={!!values.in_rpp} onChange={(in_rpp) => set({ in_rpp })}>
        В реестре российской промышленной продукции (РПП)
      </Checkbox>
      {values.in_rpp && (
        <>
          <Field label="Баллы ПП 719">
            <Input type="number" value={values.score ?? ""} onChange={(e) => set({ score: e.target.value ? Number(e.target.value) : null })} />
          </Field>
          <Field label="Внесено в РПП">
            <Input type="date" value={values.rpp_included_at ?? ""} onChange={(e) => set({ rpp_included_at: e.target.value || null })} />
          </Field>
        </>
      )}
      <Field label="Комментарий" hint="В отчёт не идёт" className="col-span-2">
        <Input value={values.comment ?? ""} onChange={(e) => set({ comment: e.target.value })} />
      </Field>
      {layout === "inline" && (
        <div className="col-span-2 flex justify-end gap-2">
          <Button variant="ghost" onClick={onCancel}>
            Отмена
          </Button>
          <Button type="submit" variant="primary" busy={busy}>
            {submitLabel}
          </Button>
        </div>
      )}
    </form>
  );
  if (layout === "inline") return <div className="mt-3 rounded-xl border border-white/[0.08] bg-white/[0.02] p-4">{fields}</div>;
  return (
    <>
      <DrawerBody>{fields}</DrawerBody>
      <DrawerFooter>
        <Button variant="ghost" onClick={onCancel} disabled={busy}>
          Отмена
        </Button>
        <Button type="submit" form={formId} variant="primary" busy={busy}>
          {submitLabel}
        </Button>
      </DrawerFooter>
    </>
  );
}
