import { useEffect, useState } from "react";
import { Check, ExternalLink, Info, Loader2, Lock, Pencil, RefreshCw, Trophy, X } from "lucide-react";
import { useAuth } from "../../context/useAuth";
import { MANAGER_LOCK_HINT, isManager } from "../../utils/access";

import { ApiError, api } from "../../api/client";
import type {
  CustomerInnOrigin,
  FederalDistrict,
  PriceVat,
  Region,
  Tender,
  TenderUpdate,
  TenderWinner,
} from "../../api/types";
import { Tooltip } from "../ui/Tooltip";
import { meterKindsSummary } from "../../utils/meterKinds";
import {
  formatDate,
  formatDateTime,
  formatPrice,
  statusLabel,
  tenderTypeLabel,
} from "../../utils/format";

const TENDER_TYPE_OPTIONS = [
  { value: "supply_only", label: "Поставка ИПУ" },
  { value: "complex", label: "Комплекс (ПУ + работы)" },
  { value: "works_only", label: "Работы (СМР и ПНР)" },
  { value: "reverification", label: "Переповерка" },
  { value: "other", label: "Прочее" },
];

function MetaItem({ label, value }: { label: string; value: string | null | undefined }) {
  if (!value) return null;
  return (
    <div>
      <div className="text-xs text-zinc-500">{label}</div>
      <div className="mt-0.5 text-sm text-zinc-200">{value}</div>
    </div>
  );
}

/** Короткое пояснение к ИНН: откуда он и, у филиала, чей это ИНН. */
function innHint(origin: CustomerInnOrigin): string {
  const lines: string[] = [];
  if (origin.parent_name) {
    lines.push(
      origin.source === "none"
        ? `Заказчик — филиал ${origin.parent_name}. У филиала нет своего ИНН — нужен ИНН головной организации.`
        : `Заказчик — филиал ${origin.parent_name}. У филиала нет своего ИНН, поэтому указан ИНН головной организации.`,
    );
  }
  switch (origin.source) {
    case "platform":
      lines.push("Источник — данные площадки.");
      break;
    case "card":
      lines.push("Источник — карточка закупки в ЕИС.");
      break;
    case "rusprofile":
      lines.push(`Найден на rusprofile.ru по наименованию${origin.note ? ` (${origin.note})` : ""}.`);
      break;
    case "manual":
      lines.push(
        ["Указан вручную", origin.by, formatDate(origin.at)].filter(Boolean).join(", ") + ".",
      );
      break;
    default:
      lines.push(
        "Не найден ни у площадки, ни в ЕИС, ни на rusprofile.ru. Укажите его через «Исправить классификацию» — он нужен для выгрузки в Bitrix24.",
      );
  }
  return lines.join("\n");
}

/**
 * ИНН заказчика с подсказкой об источнике (01.12.2026, раздел 147). Если заказчик — филиал,
 * рядом с номером короткая пометка: ИНН головной организации, иначе номер выглядит чужим.
 * Источник — отдельным запросом и заново при смене ИНН (после ручной правки или поиска).
 */
function CustomerInnItem({ tender }: { tender: Tender }) {
  const [origin, setOrigin] = useState<CustomerInnOrigin | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .get<CustomerInnOrigin>(`/tenders/${tender.id}/customer-inn-origin`)
      .then((data) => {
        if (!cancelled) setOrigin(data);
      })
      .catch(() => {
        if (!cancelled) setOrigin(null);
      });
    return () => {
      cancelled = true;
    };
  }, [tender.id, tender.customer_inn]);

  return (
    <div>
      <div className="text-xs text-zinc-500">ИНН заказчика</div>
      <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-sm text-zinc-200">
        <span>{tender.customer_inn ?? "—"}</span>
        {tender.customer_inn && origin?.parent_name && (
          <span className="text-xs text-zinc-500">· ИНН головной организации</span>
        )}
        {origin && (
          <Tooltip content={innHint(origin)}>
            <button
              type="button"
              aria-label="Откуда ИНН"
              className="rounded text-zinc-500 outline-none hover:text-zinc-300 focus-visible:text-zinc-300"
            >
              <Info size={13} />
            </button>
          </Tooltip>
        )}
      </div>
    </div>
  );
}

/**
 * Цена с НДС и без НДС по документации (12.11.2026). Досчитанная цена подписана «расчётно»:
 * её в документе нет, и выдавать её за цену заказчика нельзя. Под строкой — цитата, откуда
 * взято, чтобы сверить по документу.
 */
function PriceVatBlock({ vat, currency }: { vat: PriceVat; currency: string }) {
  const rate = vat.vat_rate ? `НДС ${vat.vat_rate}%${vat.rate_assumed ? " (ставка не указана)" : ""}` : null;
  const row = (label: string, value: string | undefined, computed: boolean) =>
    value ? (
      <div>
        <div className="text-xs text-zinc-500">{label}</div>
        <div className="mt-0.5 text-sm text-zinc-200">
          {formatPrice(value, currency)}
          {computed && <span className="ml-1.5 text-xs text-zinc-500">расчётно</span>}
        </div>
      </div>
    ) : null;
  return (
    <div className="mb-5 rounded-lg border border-white/10 p-3">
      <div className="mb-2 flex flex-wrap items-baseline gap-x-2 text-xs text-zinc-400">
        <span className="font-medium text-zinc-300">НМЦК по документации</span>
        <span>{
          vat.mode === "not_applicable"
            ? "НДС не облагается"
            : vat.mode === "included"
              ? "в документе указана с НДС"
              : "в документе указана без НДС"
        }</span>
        {vat.matches_platform_price === false && (
          <span className="text-amber-400">не совпадает с суммой площадки — сверьте</span>
        )}
      </div>
      {vat.mode === "not_applicable" ? (
        row("Цена", vat.price_with_vat, false)
      ) : (
        <div className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3">
          {row("С НДС", vat.price_with_vat, vat.computed === "with_vat")}
          {row("Без НДС", vat.price_without_vat, vat.computed === "without_vat")}
          {rate && (
            <div>
              <div className="text-xs text-zinc-500">Ставка и сумма НДС</div>
              <div className="mt-0.5 text-sm text-zinc-200">
                {rate}
                {vat.vat_amount ? ` · ${formatPrice(vat.vat_amount, currency)}` : ""}
              </div>
            </div>
          )}
        </div>
      )}
      {vat.quote && (
        <div className="mt-2 text-xs text-zinc-500" title={vat.document ?? undefined}>
          «{vat.quote}»{vat.document ? ` — ${vat.document}` : ""}
        </div>
      )}
    </div>
  );
}

/** Закупка закончилась или вот-вот закончится: срок подачи прошёл, или площадка пишет «Завершено». */
function isFinishedLike(tender: Tender): boolean {
  if (tender.status === "completed" || tender.winner?.name) return true;
  if (tender.status === "cancelled") return false;
  return tender.application_end !== null && new Date(tender.application_end).getTime() < Date.now();
}

/**
 * Итог закупки (раздел «Завершённые», 01.12.2026): победитель из реестра договоров ЕИС или из
 * итогового протокола. Проверяет планировщик раз в час порцией; кнопка — проверить сейчас.
 */
export function WinnerBlock({ tender }: { tender: Tender }) {
  // Проверка итога ходит на площадку и пишет результат — менеджеру только просмотр (раздел 197).
  const readOnly = isManager(useAuth().user);
  const [winner, setWinner] = useState<TenderWinner | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void api
      .get<TenderWinner | null>(`/tenders/${tender.id}/winner`)
      .then((row) => {
        if (!cancelled) setWinner(row);
      })
      .catch(() => {
        if (!cancelled) setWinner(null);
      });
    return () => {
      cancelled = true;
    };
  }, [tender.id]);

  const refresh = async () => {
    setBusy(true);
    setError(null);
    try {
      setWinner(await api.post<TenderWinner | null>(`/tenders/${tender.id}/winner/refresh`));
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "Не удалось проверить итог закупки.");
    } finally {
      setBusy(false);
    }
  };

  if (winner === undefined) return null;
  const price = winner?.price ? formatPrice(winner.price, tender.currency) : null;
  const tone = winner?.is_ours ? "text-emerald-300" : "text-zinc-100";

  return (
    <div className="mb-5 rounded-lg border border-white/10 p-3">
      <div className="mb-2 flex items-center gap-2 text-xs text-zinc-400">
        <Trophy size={13} className={winner?.is_ours ? "text-emerald-400" : "text-amber-300"} />
        <span className="font-medium text-zinc-300">Итог закупки</span>
        {winner?.source_label && <span>по данным: {winner.source_label}</span>}
        {!readOnly && (
        <button
          type="button"
          onClick={() => void refresh()}
          disabled={busy}
          className="ml-auto inline-flex items-center gap-1 rounded-md border border-white/10 px-2 py-0.5 text-[11px] text-zinc-400 hover:text-zinc-200 disabled:opacity-50"
          title="Проверить договор в реестре ЕИС и итоговый протокол сейчас"
        >
          {busy ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />}
          Проверить
        </button>
        )}
      </div>
      {winner?.name ? (
        <div className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3">
          <div className="col-span-2 sm:col-span-1">
            <div className="text-xs text-zinc-500">Победитель</div>
            <div className={`mt-0.5 text-sm ${tone}`}>
              {winner.is_ours ? `Мы — ${winner.name}` : winner.name}
            </div>
          </div>
          <MetaItem label="ИНН победителя" value={winner.inn} />
          <MetaItem label="Цена победителя" value={price} />
          {winner.contract_number && (
            <div>
              <div className="text-xs text-zinc-500">Договор</div>
              <div className="mt-0.5 text-sm text-zinc-200">
                {winner.source_url ? (
                  <a
                    href={winner.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 hover:text-indigo-300"
                  >
                    № {winner.contract_number}
                    <ExternalLink size={11} />
                  </a>
                ) : (
                  `№ ${winner.contract_number}`
                )}
              </div>
            </div>
          )}
          <MetaItem
            label={winner.source === "contract" ? "Заключён" : "Протокол от"}
            value={formatDate(winner.concluded_on)}
          />
        </div>
      ) : (
        <div className="text-sm text-zinc-500">
          Победитель пока не известен
          {winner?.checked_at ? ` — проверено ${formatDateTime(winner.checked_at)}` : " — ещё не проверяли"}
          {winner?.next_check_at ? `, следующая проверка ${formatDate(winner.next_check_at)}` : ""}.
          {winner?.last_error && <span className="block text-xs text-amber-400">ЕИС: {winner.last_error}</span>}
        </div>
      )}
      {error && <div className="mt-2 text-xs text-red-400">{error}</div>}
    </div>
  );
}

const selectClass =
  "w-full rounded-lg border border-white/10 bg-zinc-900 px-3 py-2 text-sm text-white outline-none focus:border-indigo-500";

/**
 * Форма исправления классификации (раздел 5.6 ТЗ, «исправить классификацию»).
 *
 * Отправляются только изменённые поля: пустая строка в селекте — это осознанное «снять
 * значение» (`null`), и слать её вместе с нетронутыми полями значило бы затирать чужие
 * правки, сделанные между открытием карточки и сохранением.
 */
function ClassificationForm({
  tender,
  regions,
  onSave,
  onCancel,
}: {
  tender: Tender;
  regions: Region[];
  onSave: (changes: TenderUpdate) => Promise<void>;
  onCancel: () => void;
}) {
  const [tenderType, setTenderType] = useState(tender.tender_type ?? "");
  const [organizerRegion, setOrganizerRegion] = useState(tender.region_organizer_code ?? "");
  const [deliveryRegion, setDeliveryRegion] = useState(tender.region_delivery_code ?? "");
  const [okpd2, setOkpd2] = useState(tender.okpd2_code ?? "");
  const [customerInn, setCustomerInn] = useState(tender.customer_inn ?? "");
  const [isSaving, setIsSaving] = useState(false);

  const submit = async () => {
    const changes: TenderUpdate = {};
    if (tenderType !== (tender.tender_type ?? "")) changes.tender_type = tenderType || null;
    if (organizerRegion !== (tender.region_organizer_code ?? ""))
      changes.region_organizer_code = organizerRegion || null;
    if (deliveryRegion !== (tender.region_delivery_code ?? ""))
      changes.region_delivery_code = deliveryRegion || null;
    if (okpd2.trim() !== (tender.okpd2_code ?? "")) changes.okpd2_code = okpd2.trim() || null;
    if (customerInn.trim() !== (tender.customer_inn ?? ""))
      changes.customer_inn = customerInn.trim() || null;

    if (Object.keys(changes).length === 0) {
      onCancel();
      return;
    }
    setIsSaving(true);
    try {
      await onSave(changes);
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="mb-5 rounded-xl border border-indigo-500/25 bg-indigo-500/[0.04] p-4">
      <div className="mb-3 text-sm font-semibold text-indigo-300">Исправление классификации</div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label className="mb-1 block text-xs text-zinc-500">Тип конкурса</label>
          <select
            value={tenderType}
            onChange={(e) => setTenderType(e.target.value)}
            className={selectClass}
          >
            <option value="">— не определён —</option>
            {TENDER_TYPE_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-xs text-zinc-500">Код ОКПД2</label>
          <input
            value={okpd2}
            onChange={(e) => setOkpd2(e.target.value)}
            placeholder="26.51.63.130"
            className="w-full rounded-lg border border-white/10 bg-zinc-900 px-3 py-2 text-sm text-white placeholder-zinc-600 outline-none focus:border-indigo-500"
          />
        </div>
        <div>
          <label className="mb-1 block text-xs text-zinc-500">ИНН заказчика</label>
          <input
            value={customerInn}
            onChange={(e) => setCustomerInn(e.target.value.replace(/\D/g, "").slice(0, 12))}
            placeholder="10 или 12 цифр"
            inputMode="numeric"
            className="w-full rounded-lg border border-white/10 bg-zinc-900 px-3 py-2 text-sm text-white placeholder-zinc-600 outline-none focus:border-indigo-500"
          />
        </div>
        <div>
          <label className="mb-1 block text-xs text-zinc-500">Регион заказчика</label>
          <select
            value={organizerRegion}
            onChange={(e) => setOrganizerRegion(e.target.value)}
            className={selectClass}
          >
            <option value="">— не определён —</option>
            {regions.map((region) => (
              <option key={region.code} value={region.code}>
                {region.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-xs text-zinc-500">Регион поставки</label>
          <select
            value={deliveryRegion}
            onChange={(e) => setDeliveryRegion(e.target.value)}
            className={selectClass}
          >
            <option value="">— не определён —</option>
            {regions.map((region) => (
              <option key={region.code} value={region.code}>
                {region.name}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="mt-3 flex items-center gap-2">
        <button
          onClick={() => void submit()}
          disabled={isSaving}
          className="flex items-center gap-1.5 rounded-lg bg-indigo-500 px-3 py-1.5 text-xs font-medium text-snow hover:bg-indigo-400 disabled:opacity-50"
        >
          {isSaving ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />}
          Сохранить
        </button>
        <button
          onClick={onCancel}
          disabled={isSaving}
          className="flex items-center gap-1.5 rounded-lg border border-white/10 px-3 py-1.5 text-xs text-zinc-300 hover:bg-white/5"
        >
          <X size={13} />
          Отмена
        </button>
        <span className="text-[11px] text-zinc-600">
          Федеральный округ подставится по региону заказчика
        </span>
      </div>
    </div>
  );
}

export function TenderOverviewTab({
  tender,
  onSave,
  readOnly = false,
}: {
  tender: Tender;
  onSave: (changes: TenderUpdate) => Promise<void>;
  /** Менеджер (раздел 197): классификацию правит тендерный специалист. */
  readOnly?: boolean;
}) {
  const [regions, setRegions] = useState<Region[]>([]);
  const [districts, setDistricts] = useState<FederalDistrict[]>([]);
  const [isEditing, setIsEditing] = useState(false);

  // Справочники грузятся один раз на открытие карточки: 85 регионов меняются раз в
  // пятилетку, дробить их запросом на каждое открытие селекта незачем.
  useEffect(() => {
    let cancelled = false;
    void api.get<Region[]>("/dictionaries/regions").then((rows) => {
      if (!cancelled) setRegions(rows);
    });
    void api.get<FederalDistrict[]>("/dictionaries/federal-districts").then((rows) => {
      if (!cancelled) setDistricts(rows);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const regionName = (code: string | null) =>
    code ? (regions.find((region) => region.code === code)?.name ?? code) : null;
  const districtName = tender.federal_district_code
    ? (districts.find((district) => district.code === tender.federal_district_code)?.name ??
      String(tender.federal_district_code))
    : null;

  return (
    <div>
      <div className="mb-5 grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3">
        <MetaItem label="Статус" value={statusLabel(tender.status)} />
        <MetaItem label="Способ закупки" value={tender.procurement_method} />
        <MetaItem label="Сумма" value={formatPrice(tender.price, tender.currency)} />
        <MetaItem label="Заказчик" value={tender.customer_name} />
        <CustomerInnItem tender={tender} />
        <MetaItem label="Организатор" value={tender.organizer_name} />
        <MetaItem label="Размещён" value={formatDate(tender.publish_date)} />
        <MetaItem label="Срок подачи заявок" value={formatDateTime(tender.application_end)} />
        <MetaItem label="Код ОКПД2" value={tender.okpd2_code} />
        <MetaItem label="Тип конкурса" value={tenderTypeLabel(tender.tender_type)} />
        <MetaItem label="Тип прибора учёта" value={meterKindsSummary(tender.meter_kinds)} />
        <MetaItem label="Регион заказчика" value={regionName(tender.region_organizer_code)} />
        <MetaItem label="Регион поставки" value={regionName(tender.region_delivery_code)} />
        <MetaItem label="Федеральный округ" value={districtName} />
      </div>

      {tender.price_vat && <PriceVatBlock vat={tender.price_vat} currency={tender.currency} />}

      {isFinishedLike(tender) && <WinnerBlock tender={tender} />}

      {isEditing ? (
        <ClassificationForm
          tender={tender}
          regions={regions}
          onCancel={() => setIsEditing(false)}
          onSave={async (changes) => {
            await onSave(changes);
            setIsEditing(false);
          }}
        />
      ) : (
        <button
          onClick={() => setIsEditing(true)}
          disabled={readOnly}
          title={readOnly ? `Классификацию исправляет тендерный специалист. ${MANAGER_LOCK_HINT}` : undefined}
          className="mb-5 flex items-center gap-1.5 rounded-lg border border-white/10 px-3 py-1.5 text-xs text-zinc-300 hover:bg-white/5 disabled:cursor-not-allowed disabled:text-zinc-500 disabled:hover:bg-transparent"
        >
          {readOnly ? <Lock size={13} /> : <Pencil size={13} />}
          Исправить классификацию
        </button>
      )}

      {/* «Оценка соответствия МИРТЕК» и «Комментарий ИИ» убраны 28.09.2026: соответствие
          прибора и вывод по закупке теперь даёт «Заключение ИИ» выше, а комментарий пересказывал
          наименование закупки. */}
      {tender.source_url && (
        <a
          href={tender.source_url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1.5 text-sm text-indigo-400 hover:underline"
        >
          <ExternalLink size={14} />
          Открыть на сайте источника
        </a>
      )}
    </div>
  );
}
