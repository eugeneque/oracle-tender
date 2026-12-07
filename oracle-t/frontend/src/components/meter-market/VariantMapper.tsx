import { Check } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { ApiError, api } from "../../api/client";
import type { MarketModification } from "../../api/types";
import { Button } from "../board/Button";
import { Select } from "../board/Field";
import { Segmented } from "../board/Segmented";
import { fmt } from "./format";
import { DESIGNS, ModificationForm, NO_RIGHT } from "./ModificationForm";
import { withReason } from "./reasonPrompt";

/**
 * Привязка написания к модификации справочника (очередь «Разметить» и «Переразметить» в детализации).
 *
 * 22.11.2026, замечание аналитика: при выборе привязки не было видно всей модификации (только имя,
 * фаза и интерфейс) и нельзя было выбрать «соответствует / не соответствует ПП 890». Теперь под
 * списком — карточка выбранной модификации со всеми признаками и выбором ПП 890. Признак хранится на
 * модификации, поэтому смена затрагивает все её написания — карточка об этом предупреждает.
 *
 * 07.12.2026 (раздел 163): на компонентах BoardUI и сверху вниз — «Привязать к существующей / Создать новую»,
 * выбор, карточка выбранной, кнопка. Живёт в боковой панели очереди «Неразмеченные» и в детализации.
 */

type Mod = MarketModification & { type_notation?: string };

const DESIGN_LABEL = Object.fromEntries(DESIGNS.map((d) => [d.value, d.label]));

/** Название для «Новая»: не всё написание из ФГИС, а «МИРТЕК-12-РУ SP1 RF433» — как в справочнике. */
export function suggestName(raw: string): string {
  const text = raw.replace(/\s+/g, " ").replace(/^(исполнение|модификация|мод\.)\s*/i, "").trim();
  const tokens = text.split("-");
  const cut = tokens.findIndex((t, i) => i > 1 && (/^[AА][\dOО.,]+[RК]?\d*$/i.test(t) || /^(AIRI|А1R1)$/i.test(t) || /^\d{3}$/.test(t)));
  if (cut < 0) return text;
  const base = tokens.slice(0, cut).join("-").replace(/-(РУ)-/i, "-$1 ");
  const radio = Array.from(new Set(text.toUpperCase().match(/RF\d+/g) ?? []));
  return [base, ...radio].join(" ");
}

function smartText(m: Mod): string {
  if (m.smart_890 === null) return "не определено";
  const verdict = m.smart_890 ? "соответствует" : "не соответствует";
  return `${verdict} (${m.smart_890_source === "manual" ? "решение аналитика" : "вывод ИИ"})`;
}

function ModificationCard({
  mod,
  canEdit,
  onSmart,
}: {
  mod: Mod;
  canEdit: boolean;
  onSmart: (value: boolean | null) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const manual = mod.smart_890_source === "manual";
  const facts: [string, string][] = [
    ["Тип ПУ · исполнение", `${mod.phase ?? "—"} · ${DESIGN_LABEL[mod.design] ?? mod.design}`],
    ["Интерфейс", mod.interface || "н/д"],
    ["МПИ", mod.mpi_years ? `${mod.mpi_years} лет` : "—"],
    [
      "РПП",
      mod.in_rpp
        ? `${mod.score ?? "?"} баллов${mod.rpp_included_at ? ` · с ${mod.rpp_included_at.split("-").reverse().join(".")}` : ""}`
        : "не внесено",
    ],
    ["ПП 890", `${smartText(mod)}${mod.smart_890_note ? ` — ${mod.smart_890_note}` : ""}`],
    ["Уже привязано", `${fmt(mod.variants ?? 0)} написаний · ${fmt(mod.count ?? 0)} поверок`],
  ];
  if (mod.comment) facts.push(["Комментарий", mod.comment]);
  return (
    <div className="rounded-xl border border-white/[0.08] p-4">
      <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-2 text-[13px]">
        {facts.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-zinc-500">{label}</dt>
            <dd className="text-zinc-200">{value}</dd>
          </div>
        ))}
      </dl>
      <Select
        className="mt-4"
        label="ПП 890 модификации"
        isDisabled={!canEdit || busy}
        value={manual ? (mod.smart_890 ? "yes" : "no") : "ai"}
        onChange={async (v) => {
          setBusy(true);
          try {
            await onSmart(v === "ai" ? null : v === "yes");
          } finally {
            setBusy(false);
          }
        }}
        options={[
          { id: "ai", label: "Решает ИИ" },
          { id: "yes", label: "Да — интеллектуальный" },
          { id: "no", label: "Нет — простейший" },
        ]}
      />
      <p className="mt-1.5 text-xs text-zinc-500">Относится ко всем написаниям этой модификации.</p>
    </div>
  );
}

export function VariantMapper({
  typeId,
  variantId,
  raw,
  currentModificationId,
  canEdit,
  fail,
  onDone,
}: {
  typeId: number;
  variantId: number;
  raw: string;
  currentModificationId?: number | null;
  canEdit: boolean;
  fail: (err: unknown, fallback: string) => void;
  onDone: (message: string) => void;
}) {
  const [mods, setMods] = useState<Mod[] | null>(null);
  const [related, setRelated] = useState<Mod[]>([]);
  const [target, setTarget] = useState<string | null>(null);
  const [mode, setMode] = useState<"map" | "create">("map");
  const [busy, setBusy] = useState(false);

  // `fail` в детализации передаётся новой функцией на каждую отрисовку — держим его в ref, иначе загрузка
  // списка шла бы по кругу.
  const failRef = useRef(fail);
  failRef.current = fail;
  // Список грузится сразу: привязка теперь открывается в боковой панели по выбору строки, а не висит в каждой
  // строке очереди — запросов столько же, сколько открытых панелей.
  useEffect(() => {
    let alive = true;
    api
      .get<Mod[]>(`/meter-market/types/${typeId}/modifications`)
      .then((list) => alive && setMods(list))
      .catch((err) => failRef.current(err, "Не удалось загрузить модификации"));
    // Поверитель мог указать номер СИ соседнего типа (в поверке МИРТЕК-12-РУ — номер МИРТЕК-232-РУ):
    // модификации других типов того же производителя — отдельной группой (20.11.2026).
    api
      .get<Mod[]>(`/meter-market/types/${typeId}/modifications?related=true`)
      .then((list) => alive && setRelated(list))
      .catch(() => alive && setRelated([]));
    return () => {
      alive = false;
    };
  }, [typeId]);
  const all = [...(mods ?? []), ...related];
  const selected = all.find((m) => String(m.id) === target) ?? null;
  const relatedIds = new Set(related.map((m) => m.id));
  const options = all.map((m) => ({
    id: String(m.id),
    label: `${m.name}${m.id === currentModificationId ? " · сейчас" : ""}`,
    text: m.name,
    hint: [relatedIds.has(m.id) ? (m.type_notation ? `другой тип: ${m.type_notation}` : "другой тип производителя") : null, m.phase, m.interface]
      .filter(Boolean)
      .join(" · "),
  }));

  const map = async () => {
    setBusy(true);
    try {
      const result = await withReason("Почему меняете привязку к модификации?", (reason) =>
        api.put<{ same_key_mapped: number }>(`/meter-market/variants/${variantId}`, { modification_id: Number(target), ...reason }));
      if (result === null) return;
      onDone(`«${raw}» привязано к «${selected?.name ?? "модификации"}»${result.same_key_mapped ? `, ещё ${result.same_key_mapped} написаний сведено` : ""}`);
    } catch (err) {
      fail(err, "Не удалось привязать");
    } finally {
      setBusy(false);
    }
  };
  const setSmart = async (value: boolean | null) => {
    if (!selected) return;
    try {
      const done = await withReason("Почему меняете ПП 890 модификации?", (reason) =>
        api.patch(`/meter-market/modifications/${selected.id}`, { smart_890: value, ...reason }));
      if (done === null) return;
      const refresh = (m: Mod): Mod =>
        m.id !== selected.id
          ? m
          : { ...m, smart_890: value, smart_890_source: value === null ? null : "manual", smart_890_note: value === null ? null : m.smart_890_note };
      setMods((prev) => prev && prev.map(refresh));
      setRelated((prev) => prev.map(refresh));
    } catch (err) {
      fail(err, "Не удалось изменить соответствие ПП 890");
    }
  };

  if (!canEdit) return <p className="text-[13px] text-zinc-500">{NO_RIGHT} — у вас просмотр.</p>;
  return (
    <div className="flex w-full flex-col gap-4">
      <Segmented
        label="Как разметить"
        value={mode}
        onChange={setMode}
        items={[
          { id: "map", label: "Привязать к существующей" },
          { id: "create", label: "Создать новую" },
        ]}
      />
      {mode === "map" ? (
        <>
          <Select
            label="Модификация"
            placeholder={mods ? (all.length ? "Выберите модификацию" : "У типа нет модификаций — создайте новую") : "Загружаю…"}
            value={target}
            onChange={setTarget}
            options={options}
            isDisabled={!mods || all.length === 0}
          />
          {selected && <ModificationCard mod={selected} canEdit={canEdit} onSmart={setSmart} />}
          <div className="flex justify-end">
            <Button variant="primary" icon={Check} busy={busy} disabled={!target || Number(target) === currentModificationId} onClick={() => void map()}>
              Привязать
            </Button>
          </div>
        </>
      ) : (
        <ModificationForm
          initial={{ name: suggestName(raw) }}
          submitLabel="Создать и привязать"
          onCancel={() => setMode("map")}
          onSubmit={async (values) => {
            try {
              await api.post(`/meter-market/types/${typeId}/modifications`, { ...values, variant_id: variantId });
              onDone(`Модификация «${values.name}» создана, «${raw}» привязано к ней`);
            } catch (err) {
              fail(err, err instanceof ApiError ? err.message : "Не удалось создать модификацию");
            }
          }}
        />
      )}
    </div>
  );
}
