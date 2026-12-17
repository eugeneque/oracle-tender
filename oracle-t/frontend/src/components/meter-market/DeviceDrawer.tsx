import { AlertTriangle, ArrowLeft, Check, Pencil, Sparkles, X } from "lucide-react";
import { useState } from "react";
import type { ReactNode } from "react";

import { api } from "../../api/client";
import type { MarketAttributeMetadata, MarketDeviceRow, MarketType } from "../../api/types";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import type { ChipColor } from "../board/Chip";
import { Drawer, DrawerBody, DrawerFooter, DrawerHeader, DrawerSection } from "../board/Drawer";
import { confirmAction } from "../board/Feedback";
import { Select } from "../board/Field";
import { Banner } from "../board/Surface";
import { DESIGNS, ModificationForm, NO_RIGHT } from "./ModificationForm";
import { ValueEditor } from "./ValueEditor";
import type { EditField } from "./ValueEditor";
import { fmt } from "./format";
import { withReason } from "./reasonPrompt";

/**
 * Карточка прибора — боковая панель таблицы «Приборы» (07.12.2026, раздел 163).
 *
 * Раньше правка раскрывалась строкой посреди таблицы: полэкрана пояснений, кнопка «Сохранить» за краем, а
 * подтвердить значение ИИ можно было только крошечными значками в ячейке. Теперь таблица — только чтение и
 * выбор, всё действие — здесь: характеристики с источником, «Подтвердить/Отклонить» у значения ИИ рядом с
 * его основанием, правка значения обозначения и правка модификации. Логика и запросы — прежние.
 */

type Mode = { kind: "view" } | { kind: "modification" } | { kind: "value"; field: EditField };

const DESIGN_LABEL = Object.fromEntries(DESIGNS.map((d) => [d.value, d.label]));
const REVIEW_LABEL: Record<MarketType["review_status"], string> = { new: "тип на решении", included: "в отчёте", excluded: "не в отчёте" };
const REVIEW_COLOR: Record<MarketType["review_status"], ChipColor> = { new: "amber", included: "green", excluded: "neutral" };
const SOURCE_LABEL: Record<string, string> = { script: "скрипт", ai: "ИИ", manual: "вручную", import: "Excel", rule: "по коду", code: "по коду" };
const FIELD_LABEL: Record<string, string> = { phase: "Тип ПУ", design: "Исполнение", interface: "Интерфейс", mpi_years: "МПИ", smart_890: "ПП 890" };

const yesNo = (value: boolean | null) => (value === null ? null : value ? "да" : "нет");
const empty = (value: string | null | undefined) => !value || value === "нет данных";

/** Одна характеристика: откуда значение и что с ним можно сделать. */
interface Attribute {
  field: string;
  value: string | null;
  source: string | null;
  meta?: MarketAttributeMetadata;
  note?: string | null;
  review?: string | null;
  /** Правка: окно значения обозначения или форма модификации. */
  edit: (() => void) | null;
}

export function DeviceDrawer({
  row,
  canEdit,
  busy,
  onClose,
  onChanged,
  onError,
  onMarkupType,
}: {
  row: MarketDeviceRow | null;
  canEdit: boolean;
  busy: boolean;
  onClose: () => void;
  onChanged: (message: string) => void;
  onError: (err: unknown, fallback: string) => void;
  onMarkupType: (typeId: number) => void;
}) {
  const [mode, setMode] = useState<Mode>({ kind: "view" });
  const [lastRow, setLastRow] = useState<MarketDeviceRow | null>(row);
  // Строка меняется — панель снова в режиме просмотра; закрытие — текст остаётся до конца анимации.
  if (row && row !== lastRow) {
    if (row.key !== lastRow?.key) setMode({ kind: "view" });
    setLastRow(row);
  }
  const shown = row ?? lastRow;
  const editing = mode.kind !== "view";

  return (
    <Drawer isOpen={row !== null} onOpenChange={(open) => !open && onClose()} isDismissable={!editing} label="Карточка прибора">
      {shown && (
        <>
          <DrawerHeader
            title={mode.kind === "modification" ? "Модификация" : mode.kind === "value" ? FIELD_LABEL[mode.field] : (shown.raw || "Без поверок")}
            description={
              mode.kind === "view"
                ? [shown.mit_number, shown.notation, shown.manufacturer].filter(Boolean).join(" · ")
                : mode.kind === "modification"
                  ? `«${shown.modification?.name}» — для всех её обозначений, кроме значений по коду`
                  : shown.raw
            }
            onClose={onClose}
            leading={
              editing ? (
                <Button size="sm" variant="ghost" iconOnly icon={ArrowLeft} aria-label="Назад к карточке" onClick={() => setMode({ kind: "view" })} />
              ) : undefined
            }
          >
            {mode.kind === "view" && (
              <>
                <Chip color={REVIEW_COLOR[shown.review_status]}>{REVIEW_LABEL[shown.review_status]}</Chip>
                <Chip>поверок {fmt(shown.count)}</Chip>
              </>
            )}
          </DrawerHeader>
          {mode.kind === "view" && (
            <DeviceView row={shown} canEdit={canEdit} busy={busy} onMode={setMode} onChanged={onChanged} onError={onError} onMarkupType={onMarkupType} />
          )}
          {mode.kind === "modification" && shown.modification && (
            <ModificationForm
              layout="drawer"
              initial={shown.modification}
              submitLabel="Сохранить"
              onCancel={() => setMode({ kind: "view" })}
              onSubmit={async (values) => {
                const modificationId = shown.modification!.id;
                // Форма отдаёт только изменённые поля — имя может не прийти.
                const name = values.name ?? shown.modification!.name;
                try {
                  const done = await withReason(`Почему меняете модификацию «${name}»?`, (reason) =>
                    api.patch(`/meter-market/modifications/${modificationId}`, { ...values, ...reason }),
                  );
                  if (done === null) return;
                  setMode({ kind: "view" });
                  onChanged(`«${name}» сохранена`);
                } catch (err) {
                  onError(err, "Не удалось сохранить модификацию");
                }
              }}
            />
          )}
          {mode.kind === "value" && shown.variant_id !== null && (
            <ValueEditor
              key={`${shown.variant_id}:${mode.field}`}
              variantId={shown.variant_id}
              field={mode.field}
              onClose={() => setMode({ kind: "view" })}
              onDone={onChanged}
              onError={onError}
            />
          )}
        </>
      )}
    </Drawer>
  );
}

function DeviceView({
  row,
  canEdit,
  busy,
  onMode,
  onChanged,
  onError,
  onMarkupType,
}: {
  row: MarketDeviceRow;
  canEdit: boolean;
  busy: boolean;
  onMode: (mode: Mode) => void;
  onChanged: (message: string) => void;
  onError: (err: unknown, fallback: string) => void;
  onMarkupType: (typeId: number) => void;
}) {
  const mod = row.modification;
  const editMod = canEdit && mod ? () => onMode({ kind: "modification" }) : null;
  // ПП 890 и интерфейс правятся у обозначения (с выбором «это обозначение / вся модификация»), остальное — в модификации.
  const editValue = (field: EditField) => (canEdit && row.variant_id !== null ? () => onMode({ kind: "value", field }) : editMod);
  const fromMod = (field: string) => mod?.attributes[field];
  const attributes: Attribute[] = [
    row.phase_by_variant
      ? { field: "phase", value: row.phase, source: "code", note: row.phase_note, edit: null }
      : { field: "phase", value: row.phase, source: fromMod("phase")?.source ?? null, meta: fromMod("phase"), edit: editMod },
    row.design_by_variant
      ? { field: "design", value: row.design && (DESIGN_LABEL[row.design] ?? row.design), source: "code", note: row.design_note, edit: null }
      : { field: "design", value: row.design && (DESIGN_LABEL[row.design] ?? row.design), source: fromMod("design")?.source ?? null, meta: fromMod("design"), edit: editMod },
    row.interface_by_variant
      ? { field: "interface", value: row.interface, source: row.interface_source === "manual" ? "manual" : "code", note: row.interface_note, review: row.interface_review, edit: editValue("interface") }
      : { field: "interface", value: row.interface, source: fromMod("interface")?.source ?? (mod ? "модификация" : null), meta: fromMod("interface"), review: row.interface_review, edit: editValue("interface") },
    { field: "mpi_years", value: mod?.mpi_years == null ? null : `${mod.mpi_years} лет`, source: fromMod("mpi_years")?.source ?? null, meta: fromMod("mpi_years"), edit: editMod },
    row.smart_by_variant
      ? { field: "smart_890", value: yesNo(row.smart_890), source: row.variant_smart_source === "manual" ? "manual" : "code", note: row.variant_smart_note, edit: editValue("smart_890") }
      : { field: "smart_890", value: yesNo(row.smart_890), source: fromMod("smart_890")?.source ?? (mod ? "модификация" : null), meta: fromMod("smart_890"), edit: editValue("smart_890") },
  ];
  const pending = attributes.filter((a) => a.meta?.status === "pending").length;

  return (
    <>
      <DrawerBody>
        {row.excluded_reason && (
          <div className="mb-5">
            <Banner tone="warn" icon={AlertTriangle} title="Не в отчёте">
              {row.excluded_reason}
            </Banner>
          </div>
        )}
        {!mod && (
          <div className="mb-5">
            <Banner tone="info" title="Обозначение не привязано к модификации">
              Привязать — «Задачи → Неразмеченные».
            </Banner>
          </div>
        )}

        <DrawerSection title={pending ? `Характеристики · ${pending} ждут проверки` : "Характеристики"}>
          <dl className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.08]">
            {attributes.map((attribute) => (
              <AttributeRow key={attribute.field} attribute={attribute} modificationId={mod?.id ?? null} canEdit={canEdit} onChanged={onChanged} onError={onError} />
            ))}
          </dl>
        </DrawerSection>

        {mod && (
          <DrawerSection
            title="Модификация"
            action={
              editMod && (
                <Button size="xs" variant="ghost" icon={Pencil} onClick={editMod}>
                  Изменить
                </Button>
              )
            }
          >
            <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-2 text-[13px]">
              <Term>Название</Term>
              <dd className="text-zinc-100">{mod.name}</dd>
              <Term>РПП</Term>
              <dd className="text-zinc-200">
                {mod.in_rpp ? `да${mod.score != null ? ` · ${mod.score} баллов` : ""}${mod.rpp_included_at ? ` · с ${new Date(mod.rpp_included_at).toLocaleDateString("ru-RU")}` : ""}` : "нет"}
              </dd>
              {mod.comment && (
                <>
                  <Term>Комментарий</Term>
                  <dd className="whitespace-pre-line text-zinc-400">{mod.comment}</dd>
                </>
              )}
            </dl>
          </DrawerSection>
        )}

        <DrawerSection title="Тип СИ">
          <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-2 text-[13px]">
            <Term>ГРСИ</Term>
            <dd className="text-zinc-100">{row.mit_number}</dd>
            {row.type_title && (
              <>
                <Term>Наименование</Term>
                <dd className="text-zinc-300">{row.type_title}</dd>
              </>
            )}
            <Term>Производитель</Term>
            <dd className="text-zinc-300">{row.manufacturer ?? "не указан"}</dd>
          </dl>
          <TypeControls row={row} canEdit={canEdit} onChanged={onChanged} onError={onError} />
        </DrawerSection>
      </DrawerBody>
      <DrawerFooter className="justify-between">
        {!canEdit ? (
          <span className="text-xs text-zinc-500">{NO_RIGHT} — у вас просмотр</span>
        ) : (
          <Button variant="ghost" icon={Sparkles} disabled={busy} onClick={() => onMarkupType(row.type_id)} title="ИИ-разметка всех обозначений этого типа — результат придёт в предпросмотр">
            Разметить тип ИИ
          </Button>
        )}
        {editMod && (
          <Button variant="primary" icon={Pencil} onClick={editMod}>
            Изменить модификацию
          </Button>
        )}
      </DrawerFooter>
    </>
  );
}

/**
 * Решения по типу целиком (07.12.2026, раздел 163). С 27.11 включить/исключить тип можно было только у новых
 * типов в «Задачах», а отметка «ПП 890 для всех модификаций» пропала из интерфейса — вернули их в карточку.
 */
function TypeControls({
  row,
  canEdit,
  onChanged,
  onError,
}: {
  row: MarketDeviceRow;
  canEdit: boolean;
  onChanged: (message: string) => void;
  onError: (err: unknown, fallback: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const run = async (action: () => Promise<string | null>) => {
    setBusy(true);
    try {
      const message = await action();
      if (message) onChanged(message);
    } catch (err) {
      onError(err, "Не удалось сохранить решение по типу");
    } finally {
      setBusy(false);
    }
  };
  const setReview = (status: MarketType["review_status"]) =>
    run(async () => {
      if (status === row.review_status) return null;
      const done = await withReason(`Почему меняете решение по типу ${row.mit_number}?`, (reason) =>
        api.patch(`/meter-market/types/${row.type_id}`, { review_status: status, ...reason }),
      );
      return done === null ? null : `${row.mit_number}: ${REVIEW_LABEL[status]}`;
    });
  const setTypeSmart = (value: "yes" | "no" | "reset") =>
    run(async () => {
      const smart = value === "reset" ? null : value === "yes";
      const ok = await confirmAction({
        title: value === "reset" ? "Снять ручные решения ПП 890 у всего типа?" : `Отметить все модификации ${row.mit_number}: ${value === "yes" ? "соответствуют" : "не соответствуют"} ПП 890?`,
        description:
          value === "reset"
            ? "У модификаций типа снова будет оценка ИИ. Решения по отдельным обозначениям останутся."
            : "Решение ляжет на каждую модификацию типа как ручное. Решения по отдельным обозначениям главнее и останутся. Модификации других моделей, записанные поверителем под этим ГРСИ (например, «Меркурий 230» у 75755-19), не меняются.",
        confirmLabel: value === "reset" ? "Снять" : "Отметить",
      });
      if (!ok) return null;
      const result = await withReason(`Почему меняете ПП 890 всего типа ${row.mit_number}?`, (reason) =>
        api.post<{ changed: number }>(`/meter-market/types/${row.type_id}/smart`, { smart_890: smart, ...reason }),
      );
      return result === null ? null : `${row.mit_number}: ПП 890 изменён у модификаций — ${fmt(result.changed)}`;
    });
  return (
    <div className="mt-4 grid gap-3 sm:grid-cols-2">
      <Select
        label="В отчёте"
        isDisabled={!canEdit || busy}
        value={row.review_status}
        onChange={(v) => void setReview(v)}
        options={[
          { id: "included", label: "Включён в отчёт" },
          { id: "excluded", label: "Исключён из отчёта" },
          { id: "new", label: "На решении" },
        ]}
      />
      <Select<"yes" | "no" | "reset">
        label="ПП 890 всех модификаций"
        isDisabled={!canEdit || busy}
        placeholder="Не менять"
        value={null}
        onChange={(v) => void setTypeSmart(v)}
        options={[
          { id: "yes", label: "Все соответствуют" },
          { id: "no", label: "Все не соответствуют" },
          { id: "reset", label: "Снять ручные — решает ИИ" },
        ]}
      />
    </div>
  );
}

function Term({ children }: { children: ReactNode }) {
  return <dt className="text-zinc-500">{children}</dt>;
}

function AttributeRow({
  attribute,
  modificationId,
  canEdit,
  onChanged,
  onError,
}: {
  attribute: Attribute;
  modificationId: number | null;
  canEdit: boolean;
  onChanged: (message: string) => void;
  onError: (err: unknown, fallback: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const { field, value, source, meta, note, review, edit } = attribute;
  const pending = meta?.status === "pending";
  const unresolved = meta?.status === "unresolved";
  const basis = meta
    ? [meta.reason, ...meta.evidence.map((e) => [e.code, e.page && `лист ${e.page}`, e.quote].filter(Boolean).join(" · "))].filter(Boolean).join("\n")
    : note ?? "";
  // Те же запросы, что у значков в ячейке до 07.12.2026 (AttributeCell): подтверждение — без причины, отклонение — с причиной.
  const decide = async (action: "confirm" | "reject") => {
    if (modificationId === null) return;
    setBusy(true);
    try {
      const done = await withReason("Почему отклоняете предложение ИИ?", (reason) =>
        api.post(`/meter-market/modifications/${modificationId}/attributes/${field}/${action}`, reason ?? {}),
      );
      if (done === null) return;
      onChanged(action === "confirm" ? `${FIELD_LABEL[field]}: «${value}» подтверждено` : `${FIELD_LABEL[field]}: предложение ИИ отклонено`);
    } catch (err) {
      onError(err, "Не удалось сохранить решение");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={pending ? "bg-amber-400/[0.04] px-4 py-3" : "px-4 py-3"}>
      <div className="flex items-center gap-3">
        <dt className="w-24 shrink-0 text-[13px] text-zinc-500">{FIELD_LABEL[field]}</dt>
        <dd className="flex min-w-0 flex-1 items-center gap-2">
          <span className={empty(value) || value === "н/д" ? "text-zinc-500" : "font-medium text-zinc-100"}>
            {empty(value) ? "нет данных" : value === "н/д" ? "н/д — кода нет" : value}
          </span>
          {pending ? (
            <Chip size="sm" color="amber">
              ИИ · проверить
            </Chip>
          ) : unresolved ? (
            <Chip size="sm">не определено</Chip>
          ) : (
            source && <span className="text-xs text-zinc-500">{SOURCE_LABEL[source] ?? source}</span>
          )}
        </dd>
        {edit && (
          <Button size="xs" variant="ghost" iconOnly icon={Pencil} aria-label={`Изменить: ${FIELD_LABEL[field]}`} title="Изменить" onClick={edit} />
        )}
      </div>
      {basis && (pending || unresolved || source === "ai") && <p className="mt-1.5 whitespace-pre-line pl-[6.75rem] text-xs leading-relaxed text-zinc-500">{basis}</p>}
      {review && (
        <p className="mt-1.5 pl-[6.75rem] text-xs text-amber-300">На согласовании: {review}</p>
      )}
      {/* Значение по коду в обозначении главнее модификации — форма модификации его не поменяет; объясняем, где править. */}
      {source === "code" && !edit && (
        <p className="mt-1.5 pl-[6.75rem] text-xs text-zinc-500">
          {note ? `${note}. ` : ""}По коду в обозначении — меняется в «Расшифровке кодов» типа.
        </p>
      )}
      {pending && canEdit && modificationId !== null && (
        <div className="mt-2 flex gap-2 pl-[6.75rem]">
          <Button size="xs" variant="secondary" icon={Check} busy={busy} onClick={() => void decide("confirm")}>
            Подтвердить
          </Button>
          <Button size="xs" variant="ghost" icon={X} disabled={busy} onClick={() => void decide("reject")}>
            Отклонить
          </Button>
        </div>
      )}
    </div>
  );
}
