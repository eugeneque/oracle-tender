import { AlertTriangle, Check, Loader2, Pencil, RotateCcw, X } from "lucide-react";
import { motion } from "motion/react";
import { useEffect, useMemo, useState } from "react";

import { api } from "../../api/client";
import type { MarketEditScope, MarketEditScopeVariant } from "../../api/types";
import { dialogVariants, scrimVariants } from "../../utils/motion";
import { ReasonFields } from "./EditReason";
import { reasonReady, withReason } from "./reasonPrompt";
import type { EditReasonValue } from "./reasonPrompt";
import { BUTTON, PRIMARY } from "./ModificationForm";
import { fmt } from "./format";

/**
 * Окно правки ПП 890 или интерфейса из таблицы приборов (07.12.2026).
 *
 * Аналитик: «пытаюсь исправить вручную — тянет „нет“ для всех W9». Карандаш в ячейке молча правил модификацию
 * целиком, а значения обозначений складываются по старшинству (решение у обозначения → код → модификация), и
 * угадать результат по таблице было нельзя. Здесь до сохранения видно: откуда значение сейчас, что выбрать —
 * только это обозначение или всю модификацию, — и какие обозначения изменятся, а какие останутся при своём.
 */

export type EditField = "smart_890" | "interface";

// Тот же порядок каналов, что `meter_market_interface.ORDER` на сервере: одна подпись на сочетание.
const CHANNELS = [
  "RS", "RS-232", "CAN", "M-Bus", "USB", "RF", "PLC", "GSM", "NB-IoT", "LTE", "LoRaWAN", "LPWAN", "NB-Fi",
  "ZigBee", "Bluetooth", "Wi-Fi", "Ethernet", "mod",
] as const;
const NO_INTERFACE = "н/д";
const SOURCE: Record<string, string> = { manual: "вручную", ai: "ИИ", script: "скрипт", import: "Excel", rule: "по коду", gisp: "ГИСП" };

function splitLabel(label: string | null | undefined): string[] {
  if (!label) return [];
  return label.split(/,|\s+и\s+|\+/).map((p) => p.replace(/[()]/g, "").trim()).filter((p) => p && p !== NO_INTERFACE);
}

function joinChannels(parts: string[]): string {
  const known = CHANNELS.filter((c) => parts.includes(c));
  return known.length ? known.join(", ") : NO_INTERFACE;
}

function show(field: EditField, value: boolean | string | null | undefined): string {
  if (field === "smart_890") return value === null || value === undefined ? "нет данных" : value ? "да" : "нет";
  return (value as string | null) || "нет данных";
}

/** Откуда значение строки сейчас — ступень лестницы старшинства. */
function currentStep(scope: MarketEditScope): number {
  const v = scope.variant;
  if (v.pick === "v" && v.own_source === "manual") return 0;
  if (scope.field === "smart_890") {
    if (v.pick === "m" && scope.modification?.manual) return 1;
    if (v.pick === "v") return 2;
    return 3;
  }
  return v.pick === "v" ? 1 : 2;
}

function ladder(scope: MarketEditScope): { title: string; hint: string }[] {
  const mod = scope.modification?.name ? `«${scope.modification.name}»` : "";
  return scope.field === "smart_890"
    ? [
        { title: "Решение у этого обозначения", hint: "вручную, только для этой строки — главнее всего" },
        { title: `Ручное решение модификации ${mod}`, hint: "перекрывает правило по коду у всех её обозначений" },
        { title: "Правило по коду в обозначении", hint: "МИРТЕК — протокол Pn и D, Энергомера — SPDs/IEC" },
        { title: `Модификация ${mod}`, hint: "оценка ИИ или файл аналитика" },
      ]
    : [
        { title: "Решение у этого обозначения", hint: "вручную, только для этой строки — главнее всего" },
        { title: "Код интерфейса в обозначении", hint: "«Расшифровка кодов» и таблица кодов типа" },
        { title: `Модификация ${mod}`, hint: "если в обозначении кода интерфейса нет" },
      ];
}

function ownReason(field: EditField, item: MarketEditScopeVariant): string {
  if (item.own_source === "manual") return "решение у обозначения";
  if (field === "interface" && item.own_value !== null) return "задан кодом в обозначении";
  return "";
}

export function ValueEditDialog({
  variantId,
  field,
  onClose,
  onDone,
  onError,
}: {
  variantId: number;
  field: EditField;
  onClose: () => void;
  onDone: (message: string) => void;
  onError: (err: unknown, fallback: string) => void;
}) {
  const [scope, setScope] = useState<MarketEditScope | null>(null);
  const [target, setTarget] = useState<"variant" | "modification">("variant");
  const [smart, setSmart] = useState<boolean | null>(null);
  const [channels, setChannels] = useState<string[]>([]);
  const [noInterface, setNoInterface] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  // Причина правки (раздел 160): обязательна, если меняется уже заполненное значение (ИИ, правило по коду, импорт).
  const [reason, setReason] = useState<EditReasonValue>({ reason: "", reason_kind: null });

  useEffect(() => {
    let alive = true;
    api
      .get<MarketEditScope>(`/meter-market/variants/${variantId}/edit-scope?field=${field}`)
      .then((data) => {
        if (!alive) return;
        setScope(data);
        if (field === "smart_890") setSmart(typeof data.variant.value === "boolean" ? data.variant.value : null);
        else {
          const value = (data.variant.value as string | null) ?? "";
          setNoInterface(value.trim() === NO_INTERFACE);
          setChannels(splitLabel(value).filter((c) => (CHANNELS as readonly string[]).includes(c)));
        }
      })
      .catch((err) => {
        onError(err, "Не удалось загрузить сведения об обозначении");
        onClose();
      });
    return () => {
      alive = false;
    };
  }, [variantId, field, onClose, onError]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);
  useEffect(() => setConfirmed(false), [target, smart, channels, noInterface]);

  const label = field === "smart_890" ? "ПП 890" : "Интерфейс";
  const newValue: boolean | string | null = field === "smart_890" ? smart : noInterface ? NO_INTERFACE : joinChannels(channels);
  const valueChosen = field === "smart_890" ? smart !== null : noInterface || channels.length > 0;
  const unknownParts = useMemo(() => {
    if (field !== "interface" || !scope) return [];
    return splitLabel(scope.variant.value as string | null).filter((c) => !(CHANNELS as readonly string[]).includes(c));
  }, [field, scope]);

  const siblings = scope?.siblings ?? [];
  const following = siblings.filter((s) => s.follows);
  const staying = siblings.filter((s) => !s.follows);
  const followingCount = following.reduce((sum, s) => sum + s.count, 0);
  // ПП 890: ручное решение модификации перекроет правило по коду — у каких обозначений результат сменится.
  const overriddenRules = field === "smart_890"
    ? following.filter((s) => s.pick === "v" && s.own_source === "rule" && newValue !== null && s.own_value !== newValue)
    : [];
  const variantSeparate = scope?.variant.pick === "v" && scope.variant.own_source === "manual";
  const needsConfirm = target === "modification" && (overriddenRules.length > 0 || following.length > 1);
  const before = target === "variant" ? scope?.variant.own_value : scope?.modification?.value;
  const reasonRequired = before !== null && before !== undefined && before !== "" && before !== NO_INTERFACE;
  const reasonBody = reasonReady(reason) ? { reason: reason.reason.trim(), reason_kind: reason.reason_kind } : {};
  // Своя причина из окна; если сервер всё же попросит (значение успели заполнить) — спросит отдельным окном.
  const send = (title: string, call: (body: object) => Promise<unknown>) =>
    withReason(title, (asked) => call(asked ?? reasonBody));

  const save = async () => {
    if (!scope || !valueChosen) return;
    setBusy(true);
    try {
      if (target === "variant") {
        const done = await send(`Почему меняете ${label}?`, (body) =>
          api.put(`/meter-market/variants/${variantId}/${field === "smart_890" ? "smart" : "interface"}`,
            { ...(field === "smart_890" ? { smart_890: newValue } : { interface: newValue }), ...body }));
        if (done === null) return;
        onDone(`${label} «${scope.variant.raw}» — ${show(field, newValue)} (только это обозначение)`);
      } else if (scope.modification) {
        const modificationId = scope.modification.id;
        const done = await send(`Почему меняете ${label} модификации?`, (body) =>
          api.patch(`/meter-market/modifications/${modificationId}`, { [field]: newValue, ...body }));
        if (done === null) return;
        onDone(`${label} модификации «${scope.modification.name}» — ${show(field, newValue)}; изменилось обозначений: ${following.length}`);
      }
      onClose();
    } catch (err) {
      onError(err, "Не удалось сохранить");
    } finally {
      setBusy(false);
    }
  };

  const resetVariant = async () => {
    if (!scope) return;
    setBusy(true);
    try {
      const done = await send("Почему снимаете решение?", (body) =>
        api.put(`/meter-market/variants/${variantId}/${field === "smart_890" ? "smart" : "interface"}`,
          { ...(field === "smart_890" ? { smart_890: null } : { interface: null }), ...body }));
      if (done === null) return;
      onDone(`${label} «${scope.variant.raw}»: решение у обозначения снято — значение снова по коду или от модификации`);
      onClose();
    } catch (err) {
      onError(err, "Не удалось снять решение");
    } finally {
      setBusy(false);
    }
  };

  const resetModification = async () => {
    if (!scope?.modification) return;
    setBusy(true);
    try {
      const modificationId = scope.modification.id;
      const done = await send("Почему снимаете решение модификации?", (body) =>
        api.patch(`/meter-market/modifications/${modificationId}`, { smart_890: null, ...body }));
      if (done === null) return;
      onDone(`ПП 890 модификации «${scope.modification.name}»: ручное решение снято — у обозначений снова правило по коду или оценка ИИ`);
      onClose();
    } catch (err) {
      onError(err, "Не удалось снять решение модификации");
    } finally {
      setBusy(false);
    }
  };

  const step = scope ? currentStep(scope) : -1;
  const toggleChannel = (channel: string) => {
    setNoInterface(false);
    setChannels((current) => (current.includes(channel) ? current.filter((c) => c !== channel) : [...current, channel]));
  };

  return (
    <motion.div
      variants={scrimVariants}
      initial="initial"
      animate="animate"
      exit="exit"
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/60 px-4 py-8"
      onClick={() => !busy && onClose()}
    >
      <motion.div
        variants={dialogVariants}
        role="dialog"
        aria-modal="true"
        aria-labelledby="value-edit-title"
        onClick={(e) => e.stopPropagation()}
        className="flex max-h-full w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-white/10 bg-zinc-900 shadow-xl"
      >
        <div className="flex items-start justify-between gap-3 border-b border-white/[0.08] px-5 py-4">
          <div className="flex min-w-0 items-start gap-2">
            <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-indigo-500/10 text-indigo-400">
              <Pencil size={14} />
            </span>
            <div className="min-w-0">
              <h2 id="value-edit-title" className="text-sm font-semibold text-white">Изменить {label === "ПП 890" ? "соответствие ПП 890" : "интерфейс"}</h2>
              {scope && (
                <p className="mt-0.5 break-all font-mono text-xs text-zinc-400">
                  {scope.variant.raw} <span className="font-sans text-zinc-600">· поверок {fmt(scope.variant.count)}</span>
                </p>
              )}
            </div>
          </div>
          <button type="button" className="text-zinc-500 hover:text-zinc-200" onClick={onClose} aria-label="Закрыть" disabled={busy}>
            <X size={16} />
          </button>
        </div>

        {!scope ? (
          <div className="flex items-center justify-center gap-2 py-16 text-sm text-zinc-500">
            <Loader2 size={14} className="animate-spin" /> Загружаю, откуда сейчас значение…
          </div>
        ) : (
          <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4 text-sm">
            {/* 1. Откуда значение сейчас */}
            <section>
              <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-zinc-500">Сейчас</h3>
              <div className="rounded-lg border border-white/[0.08] bg-white/[0.02] p-3">
                <p className="text-zinc-200">
                  <span className="text-base font-semibold">{show(field, scope.variant.value)}</span>
                  <span className="ml-2 text-xs text-zinc-500">— {ladder(scope)[step]?.title.toLowerCase()}</span>
                </p>
                {(scope.variant.pick === "v" ? scope.variant.own_note : scope.modification?.note) && (
                  <p className="mt-1 text-xs text-zinc-500">{scope.variant.pick === "v" ? scope.variant.own_note : scope.modification?.note}</p>
                )}
                {scope.variant.review && (
                  <p className="mt-1 text-xs text-amber-300">На согласовании{scope.variant.suggested ? `: предлагается «${scope.variant.suggested}»` : ""} — {scope.variant.review}</p>
                )}
                <ol className="mt-3 space-y-1">
                  {ladder(scope).map((item, index) => (
                    <li key={item.title} className={`flex items-baseline gap-2 text-xs ${index === step ? "text-indigo-200" : "text-zinc-600"}`}>
                      <span className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px] ${index === step ? "bg-indigo-500 text-white" : "border border-white/10"}`}>{index + 1}</span>
                      <span>
                        <span className={index === step ? "font-medium" : ""}>{item.title}</span> — {item.hint}
                        {index === step && <span className="ml-1 rounded bg-indigo-500/20 px-1 text-[10px]">действует</span>}
                      </span>
                    </li>
                  ))}
                </ol>
                <p className="mt-2 text-[11px] text-zinc-600">Действует верхняя из заполненных ступеней.</p>
              </div>
            </section>

            {/* 2. Где менять */}
            <section>
              <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-zinc-500">Где изменить</h3>
              <div className="grid gap-2 md:grid-cols-2">
                <ScopeCard
                  active={target === "variant"}
                  onSelect={() => setTarget("variant")}
                  title="Только это обозначение"
                  lines={[
                    "Изменится 1 строка — эта.",
                    "Решение у обозначения главнее кода и модификации; остальные обозначения не изменятся.",
                  ]}
                  recommended
                />
                <ScopeCard
                  active={target === "modification"}
                  disabled={!scope.modification}
                  onSelect={() => setTarget("modification")}
                  title={scope.modification ? `Вся модификация «${scope.modification.name}»` : "Модификации нет"}
                  lines={
                    scope.modification
                      ? [
                          `Изменится ${following.length} из ${siblings.length} обозначений (${fmt(followingCount)} поверок).`,
                          staying.length
                            ? `Останутся при своём: ${staying.length} — ${field === "interface" ? "у них интерфейс задан кодом или решением" : "у них решение у обозначения"}.`
                            : "Своего значения нет ни у одного — изменятся все.",
                        ]
                      : ["Обозначение не привязано к модификации — меняется только оно."]
                  }
                />
              </div>
              {target === "variant" && variantSeparate && (
                <p className="mt-2 text-xs text-zinc-500">У этой строки уже есть решение у обозначения — оно будет заменено.</p>
              )}
            </section>

            {/* 3. Значение */}
            <section>
              <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-zinc-500">Новое значение</h3>
              {field === "smart_890" ? (
                <div className="grid gap-2 sm:grid-cols-2">
                  {[true, false].map((option) => (
                    <button
                      key={String(option)}
                      type="button"
                      onClick={() => setSmart(option)}
                      className={`rounded-lg border px-3 py-2.5 text-left ${smart === option ? "border-indigo-500/70 bg-indigo-500/10 text-white" : "border-white/10 text-zinc-300 hover:bg-white/[0.04]"}`}
                    >
                      <span className="block font-medium">{option ? "Да — соответствует" : "Нет — не соответствует"}</span>
                      <span className="block text-xs text-zinc-500">{option ? "интеллектуальный прибор учёта" : "простейший прибор учёта"}</span>
                    </button>
                  ))}
                </div>
              ) : (
                <div>
                  <div className="flex flex-wrap gap-1.5">
                    {CHANNELS.map((channel) => (
                      <button
                        key={channel}
                        type="button"
                        onClick={() => toggleChannel(channel)}
                        aria-pressed={channels.includes(channel) && !noInterface}
                        className={`rounded-full border px-2.5 py-1 text-xs ${channels.includes(channel) && !noInterface ? "border-indigo-500/70 bg-indigo-500/15 text-indigo-100" : "border-white/10 text-zinc-400 hover:bg-white/[0.04]"}`}
                      >
                        {channel}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => {
                        setNoInterface((current) => !current);
                        setChannels([]);
                      }}
                      aria-pressed={noInterface}
                      className={`rounded-full border px-2.5 py-1 text-xs ${noInterface ? "border-indigo-500/70 bg-indigo-500/15 text-indigo-100" : "border-white/10 text-zinc-400 hover:bg-white/[0.04]"}`}
                      title="Кода интерфейса нет — в отчёте столбец «н/д»"
                    >
                      н/д
                    </button>
                  </div>
                  <p className="mt-2 text-xs text-zinc-500">
                    Будет записано: <span className="font-medium text-zinc-200">{valueChosen ? show(field, newValue) : "— выберите каналы или «н/д»"}</span>
                    <span className="text-zinc-600"> · порядок каналов единый для всего отчёта, «mod» — место под сменный модуль связи</span>
                  </p>
                  {unknownParts.length > 0 && (
                    <p className="mt-1 text-xs text-amber-300">
                      В текущем значении есть части не из списка каналов ({unknownParts.join(", ")}) — после сохранения останутся только выбранные каналы.
                    </p>
                  )}
                </div>
              )}
            </section>

            {/* 4. Что изменится */}
            {target === "modification" && scope.modification && (
              <section>
                <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-zinc-500">Что изменится</h3>
                {!siblings.find((s) => s.id === variantId)?.follows && (
                  <div className="mb-2 flex gap-2 rounded-lg border border-amber-500/30 bg-amber-500/[0.07] p-3 text-xs text-amber-200">
                    <AlertTriangle size={14} className="mt-0.5 shrink-0" />
                    <span>
                      У этой строки своё значение ({ownReason(field, scope.variant) || "задано у обозначения"}) — правка модификации её не изменит.
                      Чтобы изменить именно её, выберите «Только это обозначение».
                    </span>
                  </div>
                )}
                {overriddenRules.length > 0 && (
                  <div className="mb-2 flex gap-2 rounded-lg border border-amber-500/30 bg-amber-500/[0.07] p-3 text-xs text-amber-200">
                    <AlertTriangle size={14} className="mt-0.5 shrink-0" />
                    <span>
                      У {overriddenRules.length} обозначений сейчас решение по коду ({overriddenRules.map((s) => `«${s.raw}»`).slice(0, 2).join(", ")}
                      {overriddenRules.length > 2 ? " и др." : ""}) — ручное решение модификации его перекроет. Если правка нужна только одной строке,
                      выберите «Только это обозначение».
                    </span>
                  </div>
                )}
                <div className="max-h-60 overflow-y-auto rounded-lg border border-white/[0.08]">
                  <table className="w-full text-xs">
                    <thead className="sticky top-0 bg-zinc-900 text-zinc-500">
                      <tr>
                        <th className="px-3 py-1.5 text-left font-medium">Обозначение</th>
                        <th className="px-3 py-1.5 text-right font-medium">Поверок</th>
                        <th className="px-3 py-1.5 text-left font-medium">Сейчас</th>
                        <th className="px-3 py-1.5 text-left font-medium">Станет</th>
                      </tr>
                    </thead>
                    <tbody>
                      {siblings.map((item) => {
                        const after = item.follows ? show(field, newValue) : show(field, item.value);
                        const changes = item.follows && valueChosen && show(field, item.value) !== after;
                        return (
                          <tr key={item.id} className={`border-t border-white/[0.05] ${item.id === variantId ? "bg-indigo-500/[0.06]" : ""}`}>
                            <td className="break-all px-3 py-1.5 font-mono text-zinc-300">{item.raw}</td>
                            <td className="px-3 py-1.5 text-right tabular-nums text-zinc-500">{fmt(item.count)}</td>
                            <td className="px-3 py-1.5 text-zinc-400">
                              {show(field, item.value)}
                              <span className="ml-1 text-[10px] text-zinc-600">{item.pick === "v" ? SOURCE[item.own_source ?? ""] ?? "" : "модификация"}</span>
                            </td>
                            <td className={`px-3 py-1.5 ${changes ? "text-indigo-200" : "text-zinc-600"}`}>
                              {item.follows ? (valueChosen ? after : "—") : `без изменений — ${ownReason(field, item)}`}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                {needsConfirm && valueChosen && (
                  <label className="mt-2 flex items-start gap-2 text-xs text-zinc-300">
                    <input type="checkbox" className="mt-0.5 accent-indigo-500" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
                    Понимаю: значение сменится у {following.length} обозначений модификации, не только у этой строки.
                  </label>
                )}
              </section>
            )}

            {/* 5. Причина — в журнал правок и подсказкой ИИ (раздел 160) */}
            <ReasonFields
              value={reason}
              onChange={setReason}
              required={reasonRequired}
              hint={reasonRequired
                ? "Сейчас здесь значение, которое поставила система или вы раньше: без причины правка не сохранится. Причина попадёт в журнал и станет подсказкой ИИ для похожих обозначений."
                : undefined}
            />

            {/* 6. Снять решения */}
            {(variantSeparate || (field === "smart_890" && scope.modification?.manual)) && (
              <section className="rounded-lg border border-white/[0.06] p-3">
                <h3 className="mb-1 text-xs font-medium text-zinc-400">Вернуть автоматическое значение</h3>
                <div className="flex flex-wrap gap-2">
                  {variantSeparate && (
                    <button type="button" className={BUTTON} disabled={busy} onClick={() => void resetVariant()} title="Значение снова по коду в обозначении, а без кода — от модификации">
                      <RotateCcw size={12} /> Снять решение у этого обозначения
                    </button>
                  )}
                  {field === "smart_890" && scope.modification?.manual && (
                    <button type="button" className={BUTTON} disabled={busy} onClick={() => void resetModification()} title="У обозначений снова действует правило по коду, у остальных — оценка ИИ">
                      <RotateCcw size={12} /> Снять ручное решение модификации ({siblings.filter((s) => s.follows).length} обозначений)
                    </button>
                  )}
                </div>
              </section>
            )}
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.08] px-5 py-3">
          <p className="text-xs text-zinc-500">
            {scope && valueChosen
              ? target === "variant"
                ? `Станет «${show(field, newValue)}» только у этой строки`
                : `Станет «${show(field, newValue)}» у ${following.length} обозначений`
              : "Выберите значение"}
          </p>
          <div className="flex gap-2">
            <button type="button" className={BUTTON} onClick={onClose} disabled={busy}>Отмена</button>
            <button
              type="button"
              className={PRIMARY}
              disabled={busy || !scope || !valueChosen || (reasonRequired && !reasonReady(reason)) || (target === "modification" && (!scope.modification || (needsConfirm && !confirmed)))}
              onClick={() => void save()}
            >
              {busy ? <Loader2 size={12} className="animate-spin" /> : <Check size={12} />}
              {target === "variant" ? "Сохранить для обозначения" : `Применить к ${following.length} обозначениям`}
            </button>
          </div>
        </div>
      </motion.div>
    </motion.div>
  );
}

function ScopeCard({
  active,
  disabled,
  onSelect,
  title,
  lines,
  recommended,
}: {
  active: boolean;
  disabled?: boolean;
  onSelect: () => void;
  title: string;
  lines: string[];
  recommended?: boolean;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onSelect}
      aria-pressed={active}
      className={`rounded-lg border p-3 text-left disabled:cursor-not-allowed disabled:opacity-40 ${active ? "border-indigo-500/70 bg-indigo-500/10" : "border-white/10 hover:bg-white/[0.04]"}`}
    >
      <span className="flex items-center gap-2">
        <span className={`h-3.5 w-3.5 shrink-0 rounded-full border ${active ? "border-indigo-400 bg-indigo-500 shadow-[inset_0_0_0_2px_rgb(24_24_27)]" : "border-white/20"}`} />
        <span className="break-all font-medium text-zinc-100">{title}</span>
        {recommended && <span className="shrink-0 rounded bg-white/[0.06] px-1.5 py-0.5 text-[10px] text-zinc-400">по умолчанию</span>}
      </span>
      {lines.map((line) => (
        <span key={line} className="mt-1 block pl-5 text-xs text-zinc-500">{line}</span>
      ))}
    </button>
  );
}
