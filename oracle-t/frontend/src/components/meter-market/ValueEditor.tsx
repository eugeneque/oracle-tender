import { AlertTriangle, Loader2, RotateCcw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { api } from "../../api/client";
import type { MarketEditScope, MarketEditScopeVariant } from "../../api/types";
import { Banner } from "../board/Surface";
import { Button } from "../board/Button";
import { Checkbox, InfoTip } from "../board/Field";
import { DrawerBody, DrawerFooter, DrawerSection } from "../board/Drawer";
import { Segmented } from "../board/Segmented";
import { cx } from "../board/cx";
import { ReasonFields } from "./EditReason";
import { reasonReady, withReason } from "./reasonPrompt";
import type { EditReasonValue } from "./reasonPrompt";
import { fmt } from "./format";
import { plural } from "../../utils/format";

/**
 * Правка ПП 890 или интерфейса обозначения (07.12.2026) — с 07.12.2026 (раздел 163) внутри боковой панели
 * прибора, а не отдельным окном: тело и подвал панели, логика прежняя.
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
        { title: "Решение у этого обозначения", hint: "вручную, для этой строки и её двойников — главнее всего" },
        { title: `Ручное решение модификации ${mod}`, hint: "перекрывает правило по коду у всех её обозначений" },
        { title: "Правило по коду в обозначении", hint: "МИРТЕК — протокол Pn и D, Энергомера — SPDs/IEC" },
        { title: `Модификация ${mod}`, hint: "оценка ИИ или файл аналитика" },
      ]
    : [
        { title: "Решение у этого обозначения", hint: "вручную, для этой строки и её двойников — главнее всего" },
        { title: "Код интерфейса в обозначении", hint: "«Расшифровка кодов» и таблица кодов типа" },
        { title: `Модификация ${mod}`, hint: "если в обозначении кода интерфейса нет" },
      ];
}

function ownReason(field: EditField, item: MarketEditScopeVariant): string {
  if (item.own_source === "manual") return "решение у обозначения";
  if (field === "interface" && item.own_value !== null) return "задан кодом в обозначении";
  return "";
}

export function ValueEditor({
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
  const [showRows, setShowRows] = useState(false);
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

  useEffect(() => setConfirmed(false), [target, smart, channels, noInterface]);

  const label = field === "smart_890" ? "ПП 890" : "Интерфейс";
  const newValue: boolean | string | null = field === "smart_890" ? smart : noInterface ? NO_INTERFACE : joinChannels(channels);
  const valueChosen = field === "smart_890" ? smart !== null : noInterface || channels.length > 0;
  const unknownParts = useMemo(() => {
    if (field !== "interface" || !scope) return [];
    return splitLabel(scope.variant.value as string | null).filter((c) => !(CHANNELS as readonly string[]).includes(c));
  }, [field, scope]);

  const siblings = scope?.siblings ?? [];
  // Двойники — то же обозначение с другими пробелами/регистром (раздел 189): решение у строки достаётся и им.
  const twins = scope?.twins ?? [];
  const twinsFollowing = twins.filter((t) => t.follows);
  const twinsStaying = twins.filter((t) => !t.follows);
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
        onDone(
          `${label} «${scope.variant.raw}» — ${show(field, newValue)}` +
            (twinsFollowing.length ? ` (и ещё ${twinsFollowing.length} ${plural(twinsFollowing.length, "такое же написание", "таких же написания", "таких же написаний")})` : " (только это обозначение)"),
        );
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
      onDone(`${label} «${scope.variant.raw}»: решение у обозначения снято — значение снова по коду или от модификации` +
        (twinsFollowing.some((t) => t.own_source === "manual") ? " (и у таких же написаний)" : ""));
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

  if (!scope) {
    return (
      <DrawerBody className="flex items-center justify-center gap-2 text-zinc-500">
        <Loader2 size={14} className="animate-spin" /> Загружаю…
      </DrawerBody>
    );
  }
  const ladderItems = ladder(scope);
  const currentNote = scope.variant.pick === "v" ? scope.variant.own_note : scope.modification?.note;
  const saveDisabled =
    busy || !valueChosen || (reasonRequired && !reasonReady(reason)) || (target === "modification" && (!scope.modification || (needsConfirm && !confirmed)));

  return (
    <>
      <DrawerBody>
        <DrawerSection title={`${label}: сейчас`}>
          <div className="flex items-center gap-2">
            <span className="text-[15px] font-semibold text-white">{show(field, scope.variant.value)}</span>
            <span className="text-[13px] text-zinc-500">— {ladderItems[step]?.title.toLowerCase()}</span>
            <InfoTip label="Откуда берётся значение">
              <span className="block font-medium">Действует верхняя заполненная ступень:</span>
              {ladderItems.map((item, index) => (
                <span key={item.title} className={cx("mt-1 block", index === step && "text-indigo-200")}>
                  {index + 1}. {item.title} — {item.hint}
                </span>
              ))}
            </InfoTip>
          </div>
          {currentNote && <p className="mt-1 text-xs text-zinc-500">{currentNote}</p>}
          {scope.variant.review && (
            <div className="mt-3">
              <Banner tone="warn" icon={AlertTriangle}>
                На согласовании{scope.variant.suggested ? `: предлагается «${scope.variant.suggested}»` : ""} — {scope.variant.review}
              </Banner>
            </div>
          )}
        </DrawerSection>

        <DrawerSection title="Где изменить">
          <Segmented
            label="Где изменить"
            value={target}
            onChange={setTarget}
            items={[
              { id: "variant", label: twinsFollowing.length ? `Это обозначение · ${twinsFollowing.length + 1}` : "Только это обозначение" },
              ...(scope.modification ? [{ id: "modification" as const, label: `Вся модификация · ${following.length}` }] : []),
            ]}
          />
          <p className="mt-2 text-xs text-zinc-500">
            {target === "variant"
              ? (variantSeparate ? "У строки уже есть своё решение — оно будет заменено. " : "") +
                (twinsFollowing.length
                  ? `Изменится эта строка и ещё ${twinsFollowing.length} ${plural(twinsFollowing.length, "написание", "написания", "написаний")} того же обозначения — отличаются только пробелами, регистром или кириллицей/латиницей.`
                  : "Изменится только эта строка.") +
                (variantSeparate ? "" : " Решение у обозначения главнее кода и модификации.") +
                (twinsStaying.length
                  ? ` ${plural(twinsStaying.length, "Не изменится", "Не изменятся", "Не изменятся")} ${twinsStaying.length} ${plural(twinsStaying.length, "такое же написание", "таких же написания", "таких же написаний")} со своим ручным решением.`
                  : "")
              : `Изменится ${following.length} из ${siblings.length} обозначений (${fmt(followingCount)} поверок).` +
                (staying.length ? ` ${staying.length} останутся при своём значении.` : "")}
          </p>
          {target === "variant" && twins.length > 0 && (
            <ul className="mt-2 space-y-1 rounded-xl border border-white/[0.08] px-3 py-2 text-xs">
              {twins.map((twin) => (
                <li key={twin.id} className="flex items-baseline justify-between gap-3">
                  <span className={cx("whitespace-pre-wrap break-all", twin.follows ? "text-zinc-300" : "text-zinc-600")}>
                    {/* пробелы в начале и внутри — то, чем двойник и отличается; показываем как есть */}
                    «{twin.raw}»
                  </span>
                  <span className="shrink-0 tabular-nums text-zinc-500">
                    {twin.follows ? `${fmt(twin.count)} пов.` : `своё: ${show(field, twin.own_value)}`}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </DrawerSection>

        <DrawerSection title="Новое значение">
          {field === "smart_890" ? (
            <Segmented
              label="Соответствие ПП 890"
              value={smart === null ? "none" : smart ? "yes" : "no"}
              onChange={(v) => setSmart(v === "none" ? null : v === "yes")}
              items={[
                { id: "yes", label: "Да — интеллектуальный" },
                { id: "no", label: "Нет — простейший" },
                ...(smart === null ? [{ id: "none" as const, label: "не выбрано" }] : []),
              ]}
            />
          ) : (
            <>
              <div className="flex flex-wrap gap-1.5">
                {CHANNELS.map((channel) => (
                  <ChannelChip key={channel} active={channels.includes(channel) && !noInterface} onClick={() => toggleChannel(channel)}>
                    {channel}
                  </ChannelChip>
                ))}
                <ChannelChip
                  active={noInterface}
                  onClick={() => {
                    setNoInterface((current) => !current);
                    setChannels([]);
                  }}
                >
                  н/д
                </ChannelChip>
              </div>
              <p className="mt-2 text-xs text-zinc-500">
                Будет записано: <span className="font-medium text-zinc-200">{valueChosen ? show(field, newValue) : "выберите каналы или «н/д»"}</span>
              </p>
              {unknownParts.length > 0 && (
                <p className="mt-1 text-xs text-amber-300">Части не из списка ({unknownParts.join(", ")}) после сохранения уйдут.</p>
              )}
            </>
          )}
        </DrawerSection>

        {target === "modification" && scope.modification && (
          <DrawerSection
            title="Что изменится"
            action={
              <Button size="xs" variant="ghost" onClick={() => setShowRows((v) => !v)}>
                {showRows ? "Скрыть строки" : `Показать ${siblings.length}`}
              </Button>
            }
          >
            <div className="space-y-2">
              {!siblings.find((s) => s.id === variantId)?.follows && (
                <Banner tone="warn" icon={AlertTriangle}>
                  У этой строки своё значение ({ownReason(field, scope.variant) || "задано у обозначения"}) — правка модификации её не изменит.
                </Banner>
              )}
              {overriddenRules.length > 0 && (
                <Banner tone="warn" icon={AlertTriangle}>
                  У {overriddenRules.length} обозначений решение по коду — ручное решение модификации его перекроет.
                </Banner>
              )}
            </div>
            {showRows && (
              <div className="mt-2 max-h-72 overflow-y-auto rounded-xl border border-white/[0.08]">
                <table className="w-full text-xs">
                  <thead className="sticky top-0 bg-zinc-900 text-zinc-500">
                    <tr>
                      <th className="h-8 px-3 text-left font-medium">Обозначение</th>
                      <th className="h-8 px-3 text-right font-medium">Поверок</th>
                      <th className="h-8 px-3 text-left font-medium">Сейчас → станет</th>
                    </tr>
                  </thead>
                  <tbody>
                    {siblings.map((item) => {
                      const after = item.follows ? show(field, newValue) : show(field, item.value);
                      const changes = item.follows && valueChosen && show(field, item.value) !== after;
                      return (
                        <tr key={item.id} className={cx("border-t border-white/[0.05]", item.id === variantId && "bg-indigo-500/[0.06]")}>
                          <td className="break-all px-3 py-1.5 text-zinc-300">{item.raw}</td>
                          <td className="px-3 py-1.5 text-right tabular-nums text-zinc-500">{fmt(item.count)}</td>
                          <td className="px-3 py-1.5 text-zinc-400">
                            {show(field, item.value)}
                            {item.follows ? (
                              <span className={changes ? "text-indigo-200" : "text-zinc-600"}> → {valueChosen ? after : "—"}</span>
                            ) : (
                              <span className="text-zinc-600"> · без изменений ({ownReason(field, item) || SOURCE[item.own_source ?? ""] || "своё"})</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            {needsConfirm && valueChosen && (
              <Checkbox isSelected={confirmed} onChange={setConfirmed} className="mt-3">
                Понимаю: изменится {following.length} обозначений, не только эта строка
              </Checkbox>
            )}
          </DrawerSection>
        )}

        <DrawerSection title="Причина">
          <ReasonFields value={reason} onChange={setReason} required={reasonRequired} />
        </DrawerSection>

        {(variantSeparate || (field === "smart_890" && scope.modification?.manual)) && (
          <DrawerSection title="Вернуть автоматическое значение">
            <div className="flex flex-wrap gap-2">
              {variantSeparate && (
                <Button size="sm" icon={RotateCcw} disabled={busy} onClick={() => void resetVariant()}>
                  Снять решение у обозначения
                </Button>
              )}
              {field === "smart_890" && scope.modification?.manual && (
                <Button size="sm" icon={RotateCcw} disabled={busy} onClick={() => void resetModification()}>
                  Снять решение модификации
                </Button>
              )}
            </div>
          </DrawerSection>
        )}
      </DrawerBody>
      <DrawerFooter>
        <Button variant="ghost" onClick={onClose} disabled={busy}>
          Отмена
        </Button>
        <Button variant="primary" busy={busy} disabled={saveDisabled} onClick={() => void save()}>
          {target === "variant" ? "Сохранить" : `Применить к ${following.length}`}
        </Button>
      </DrawerFooter>
    </>
  );
}

function ChannelChip({ active, onClick, children }: { active: boolean; onClick: () => void; children: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cx(
        "h-8 rounded-lg border px-2.5 text-[13px] transition-colors",
        active ? "border-indigo-400/60 bg-indigo-500/15 text-indigo-100" : "border-white/10 text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-200",
      )}
    >
      {children}
    </button>
  );
}
