import {
  Building2,
  CalendarDays,
  Check,
  ChevronDown,
  Coins,
  Database,
  Eye,
  Layers,
  ListChecks,
  MapPin,
  Pencil,
  RotateCcw,
  SlidersHorizontal,
  Star,
  Tag as TagIcon,
  Timer,
  X,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import type { ReactNode } from "react";

import type { Region, Source, TenderFeed, TenderTag, UserRelevanceProfile } from "../../api/types";
import { plural } from "../../utils/format";
import { Button } from "../board/Button";
import { FUTURE_PRESETS, PAST_PRESETS, DateRangePicker } from "../board/DatePicker";
import { Drawer, DrawerFooter, DrawerHeader } from "../board/Drawer";
import { Checkbox, Field, Input, Select } from "../board/Field";
import { Segmented } from "../board/Segmented";
import { cx } from "../board/cx";
import { TagChip } from "../tags/TagChip";
import {
  FEED_OPTIONS,
  MARKED_LISTS,
  MARKED_LIST_HINTS,
  MARKED_LIST_ICONS,
  MARKED_LIST_LABELS,
  METER_KIND_OPTIONS,
  RELEVANCE_OPTIONS,
  STAGE_OPTIONS,
  STATUS_OPTIONS,
  TENDER_TYPE_OPTIONS,
} from "./filtersModel";
import type { TendersFilters } from "./filtersModel";

/**
 * Фильтры «Тендеров» в боковой панели (09.12.2026, упрощение страницы по замечанию заказчика).
 *
 * Раньше над списком стояли четыре кнопки управления выдачей («Ресурсы», «Профиль», «Фильтры», «Только
 * разобранные»), а «Фильтры» раскрывали над списком панель на пол-экрана — список уезжал вниз. Теперь над
 * списком только поиск, сортировка и одна кнопка «Фильтры»: всё остальное — здесь. Устроено как фильтр в
 * образце заказчика: слева разделы (у раздела с выбранным фильтром — галочка), справа — его настройки;
 * группы значений — карточками с общим флажком «все» и счётчиком.
 *
 * Фильтр применяется сразу, как и раньше: список за панелью перестраивается, а кнопка внизу показывает,
 * сколько закупок осталось, — не нужно закрывать панель, чтобы понять, не пусто ли.
 */

type CategoryKey = "section" | "feed" | "profiles" | "sources" | "dates" | "money" | "customer" | "kind" | "tags" | "display";

const ANY_REGION = "any";

export interface TenderFiltersDrawerProps {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  filters: TendersFilters;
  onChange: (patch: Partial<TendersFilters>) => void;
  onReset: () => void;
  onFeedChange: (feed: TenderFeed) => void;
  profiles: UserRelevanceProfile[];
  selectedProfileIds: string[];
  isDefaultProfileSelection: boolean;
  onProfilesChange: (ids: string[]) => void;
  onProfilesReset: () => void;
  onManageProfiles: () => void;
  /** Площадки текущего канала (у Госплана и Тендерплана — пусто: выбирать нечего). */
  sources: Source[];
  sourceNames: Record<string, string>;
  regions: Region[];
  tags: TenderTag[];
  /** Открыть классификатор ОКПД2: окно не может стоять поверх панели — панель закрывается на время выбора. */
  onPickOkpd: () => void;
  analyzedTotal: number | null;
  /** Сколько закупок спрятала галочка «Скрывать закрытые», `null` — ещё считаем. */
  closedHidden: number | null;
  /** Сколько закупок в списке при текущих фильтрах, `null` — считаем. */
  shown: number | null;
}

const toggleIn = (list: string[], value: string) => (list.includes(value) ? list.filter((item) => item !== value) : [...list, value]);

export function TenderFiltersDrawer(props: TenderFiltersDrawerProps) {
  const { filters } = props;

  const categories: { key: CategoryKey; label: string; icon: LucideIcon; active: boolean; hidden?: boolean }[] = [
    { key: "section", label: "Раздел", icon: Layers, active: filters.favouritesOnly || filters.minutesOnly || filters.markedList !== null },
    { key: "feed", label: "Ресурсы", icon: Database, active: filters.feed !== "all" },
    { key: "profiles", label: "Профили отбора", icon: SlidersHorizontal, active: filters.relevanceProfileIds !== null },
    { key: "sources", label: "Площадки", icon: Building2, active: filters.sourceKeys.length > 0, hidden: props.sources.length === 0 },
    { key: "dates", label: "Даты", icon: CalendarDays, active: !!(filters.publishFrom || filters.publishTo || filters.deadlineFrom || filters.deadlineTo) },
    {
      key: "money",
      label: "Сумма и оценки",
      icon: Coins,
      active: !!(filters.priceMin || filters.priceMax || filters.aiScoreMin || filters.aiScoreMax || filters.winPercentMin || filters.winPercentMax),
    },
    { key: "customer", label: "Заказчик и регион", icon: MapPin, active: !!filters.customer.trim() || filters.regionCodes.length > 0 || filters.okpd2.length > 0 },
    {
      key: "kind",
      label: "Вид закупки",
      icon: ListChecks,
      active: [filters.tenderTypes, filters.meterKinds, filters.statuses, filters.stages, filters.relevanceStatuses].some((list) => list.length > 0),
    },
    { key: "tags", label: "Теги", icon: TagIcon, active: filters.tagIds.length > 0 },
    {
      key: "display",
      label: "Показ",
      icon: Eye,
      active: !filters.hideExpired || !filters.hideAiRejected || filters.onlyAiSelected || filters.analyzedOnly,
    },
  ];
  const visible = categories.filter((item) => !item.hidden);

  const [category, setCategory] = useState<CategoryKey>("profiles");
  // При открытии — первый раздел, где что-то выбрано: человек открывает панель, чтобы увидеть, что сужает список.
  useEffect(() => {
    if (!props.isOpen) return;
    const firstActive = visible.find((item) => item.active && item.key !== "feed");
    setCategory((current) => (visible.some((item) => item.key === current) && !firstActive ? current : firstActive?.key ?? "profiles"));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- только на открытии
  }, [props.isOpen]);
  const current = visible.some((item) => item.key === category) ? category : "profiles";

  return (
    <Drawer isOpen={props.isOpen} onOpenChange={props.onOpenChange} size="ml" label="Фильтры">
      {(close) => (
        <>
          <DrawerHeader title="Фильтры" description="Применяются сразу — список за панелью уже обновлён" onClose={close} />
          <div className="flex min-h-0 flex-1">
            <nav className="flex w-[200px] shrink-0 flex-col gap-0.5 overflow-y-auto border-r border-white/[0.06] p-2" aria-label="Разделы фильтров">
              {visible.map((item) => {
                const Icon = item.active ? Check : item.icon;
                const selected = item.key === current;
                return (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => setCategory(item.key)}
                    aria-current={selected ? "true" : undefined}
                    className={cx(
                      "flex h-10 items-center gap-2.5 rounded-[10px] px-2.5 text-left text-sm transition-colors",
                      selected ? "bg-white/[0.07] text-white" : "text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-100",
                    )}
                  >
                    <Icon size={16} className={cx("shrink-0", item.active ? "text-indigo-300" : "text-zinc-500")} aria-hidden />
                    <span className="min-w-0 flex-1 truncate">{item.label}</span>
                    {selected && <ChevronDown size={14} className="-rotate-90 text-zinc-500" aria-hidden />}
                  </button>
                );
              })}
            </nav>
            <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-4 text-sm text-zinc-300">
              <CategoryBody category={current} {...props} />
            </div>
          </div>
          <DrawerFooter className="justify-between">
            <Button variant="ghost" size="sm" icon={RotateCcw} onClick={props.onReset}>
              Сбросить фильтры
            </Button>
            <Button variant="primary" onClick={close}>
              {props.shown === null ? "Показать" : `Показать ${props.shown.toLocaleString("ru-RU")} ${plural(props.shown, "закупку", "закупки", "закупок")}`}
            </Button>
          </DrawerFooter>
        </>
      )}
    </Drawer>
  );
}

function Hint({ children }: { children: ReactNode }) {
  return <p className="mb-3 text-[13px] leading-relaxed text-zinc-500">{children}</p>;
}

/** Строка выбора одного из нескольких (раздел, канал): подпись, пояснение и галочка у выбранного. */
function ChoiceRow({ active, onPress, icon: Icon, label, hint }: { active: boolean; onPress: () => void; icon?: LucideIcon; label: string; hint?: string }) {
  return (
    <button
      type="button"
      onClick={onPress}
      aria-pressed={active}
      className={cx(
        "flex w-full items-start gap-3 rounded-xl px-3 py-2.5 text-left transition-colors",
        active ? "bg-indigo-500/10 ring-1 ring-inset ring-indigo-400/30" : "hover:bg-white/[0.04]",
      )}
    >
      {Icon && <Icon size={16} className={cx("mt-0.5 shrink-0", active ? "text-indigo-300" : "text-zinc-500")} aria-hidden />}
      <span className="min-w-0 flex-1">
        <span className={cx("block text-sm", active ? "font-medium text-white" : "text-zinc-200")}>{label}</span>
        {hint && <span className="mt-0.5 block text-xs leading-snug text-zinc-500">{hint}</span>}
      </span>
      {active && <Check size={16} className="mt-0.5 shrink-0 text-indigo-300" aria-hidden />}
    </button>
  );
}

/**
 * Группа значений карточкой (как в образце): общий флажок «все» со счётчиком выбранного, сворачивается.
 * Ничего не отмечено — фильтр не действует.
 */
function OptionGroup({
  title,
  options,
  selected,
  onChange,
  defaultOpen = true,
}: {
  title: string;
  options: { value: string; label: string; title?: string }[];
  selected: string[];
  onChange: (next: string[]) => void;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen || selected.length > 0);
  const all = selected.length === options.length;
  return (
    <div className="mb-2 rounded-xl bg-white/[0.03] ring-1 ring-inset ring-white/[0.05]">
      <div className="flex items-center gap-2 px-3 py-2.5">
        <Checkbox
          isSelected={all}
          isIndeterminate={selected.length > 0 && !all}
          onChange={(on) => onChange(on ? options.map((option) => option.value) : [])}
          className="min-w-0 flex-1 text-sm font-medium text-zinc-100"
        >
          <span className="truncate">{title}</span>
          <span className="text-xs font-normal tabular-nums text-zinc-500">
            {selected.length > 0 ? `${selected.length} из ${options.length}` : options.length}
          </span>
        </Checkbox>
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          aria-expanded={open}
          aria-label={open ? `Свернуть «${title}»` : `Развернуть «${title}»`}
          className="flex h-6 w-6 items-center justify-center rounded-md text-zinc-500 hover:bg-white/[0.06] hover:text-zinc-200"
        >
          <ChevronDown size={15} className={cx("transition-transform duration-200", open && "rotate-180")} />
        </button>
      </div>
      {open && (
        <div className="flex flex-col gap-2.5 px-3 pb-3 pl-9">
          {options.map((option) => (
            <Checkbox
              key={option.value}
              isSelected={selected.includes(option.value)}
              onChange={() => onChange(toggleIn(selected, option.value))}
              className="text-sm"
            >
              <span title={option.title}>{option.label}</span>
            </Checkbox>
          ))}
        </div>
      )}
    </div>
  );
}

function RangeInputs({
  label,
  min,
  max,
  onMin,
  onMax,
  minPlaceholder = "0",
  maxPlaceholder = "без ограничения",
  limit,
}: {
  label: string;
  min: string;
  max: string;
  onMin: (value: string) => void;
  onMax: (value: string) => void;
  minPlaceholder?: string;
  maxPlaceholder?: string;
  limit?: number;
}) {
  return (
    <div className="mb-4">
      <div className="mb-1.5 text-[13px] font-medium text-zinc-300">{label}</div>
      <div className="grid grid-cols-2 gap-2">
        <Input type="number" min={0} max={limit} value={min} onChange={(e) => onMin(e.target.value)} placeholder={`от ${minPlaceholder}`} aria-label={`${label}: от`} />
        <Input type="number" min={0} max={limit} value={max} onChange={(e) => onMax(e.target.value)} placeholder={`до ${maxPlaceholder}`} aria-label={`${label}: до`} />
      </div>
    </div>
  );
}

function CategoryBody({ category, ...props }: TenderFiltersDrawerProps & { category: CategoryKey }) {
  const { filters, onChange } = props;

  switch (category) {
    case "section":
      return (
        <>
          <Hint>На что смотреть: все закупки или отдельный список. Раздел — не сужение выборки, а другой список.</Hint>
          <div className="flex flex-col gap-1">
            <ChoiceRow
              active={!filters.favouritesOnly && !filters.minutesOnly && !filters.markedList}
              onPress={() => onChange({ favouritesOnly: false, minutesOnly: false, markedList: null })}
              icon={Layers}
              label="Все закупки"
            />
            <ChoiceRow
              active={filters.favouritesOnly}
              onPress={() => onChange({ favouritesOnly: true, minutesOnly: false, markedList: null })}
              icon={Star}
              label="Избранное"
              hint="Отмеченные звёздочкой — независимо от срока подачи и профиля"
            />
            <ChoiceRow
              active={filters.minutesOnly}
              onPress={() => onChange({ minutesOnly: true, favouritesOnly: false, markedList: null })}
              icon={Timer}
              label="Минутки"
              hint="Срок подачи заявок истекает в день размещения"
            />
            {MARKED_LISTS.map((value) => (
              <ChoiceRow
                key={value}
                active={filters.markedList === value}
                onPress={() => onChange({ markedList: value, favouritesOnly: false, minutesOnly: false })}
                icon={MARKED_LIST_ICONS[value]}
                label={MARKED_LIST_LABELS[value]}
                hint={MARKED_LIST_HINTS[value]}
              />
            ))}
          </div>
        </>
      );

    case "feed": {
      const current = FEED_OPTIONS.find((option) => option.value === filters.feed);
      return (
        <>
          <Hint>Откуда показывать закупки. Каналы не смешиваются, выбор запоминается.</Hint>
          <Segmented
            label="Ресурсы"
            value={filters.feed}
            onChange={props.onFeedChange}
            items={FEED_OPTIONS.map((option) => ({
              id: option.value,
              label: option.value === "standard" ? "Стандартные" : option.label,
            }))}
          />
          {current && <p className="mt-3 text-[13px] leading-relaxed text-zinc-400">{current.hint}</p>}
        </>
      );
    }

    case "profiles": {
      const shared = props.profiles.filter((profile) => profile.is_default);
      const personal = props.profiles.filter((profile) => !profile.is_default);
      const toggle = (id: string) =>
        props.onProfilesChange(props.selectedProfileIds.includes(id) ? props.selectedProfileIds.filter((item) => item !== id) : [...props.selectedProfileIds, id]);
      const row = (profile: UserRelevanceProfile) => (
        <Checkbox
          key={profile.id}
          isSelected={props.selectedProfileIds.includes(profile.id)}
          onChange={() => toggle(profile.id)}
          className={cx("w-full items-start py-1", !profile.is_active && "opacity-50")}
        >
          <span className="-mt-px min-w-0">
            <span className="block truncate text-sm text-zinc-100">{profile.name}</span>
            <span className="block truncate text-xs text-zinc-500">
              {/* Названия площадок, а не «площадок: 1» (29.10.2026): по счётчику не понять, что профиль на Тендерплан. */}
              {profile.source_keys.length === 0
                ? "на всех площадках"
                : profile.source_keys.length <= 2
                  ? `только ${profile.source_keys.map((key) => props.sourceNames[key] ?? key).join(", ")}`
                  : `площадок: ${profile.source_keys.length}`}
              {!profile.is_default && profile.owner_name ? ` · ${profile.owner_name}` : ""}
              {!profile.is_active ? " · выключен" : ""}
            </span>
          </span>
        </Checkbox>
      );
      const group = (title: string, items: UserRelevanceProfile[], empty: string) => (
        <div className="mb-2 rounded-xl bg-white/[0.03] px-3 py-2.5 ring-1 ring-inset ring-white/[0.05]">
          <div className="mb-1.5 text-[13px] font-medium text-zinc-300">{title}</div>
          {items.length === 0 ? <div className="text-xs text-zinc-500">{empty}</div> : <div className="flex flex-col gap-1">{items.map(row)}</div>}
        </div>
      );
      return (
        <>
          <Hint>Какие собранные закупки показывать: ключевые слова и коды ОКПД2. Можно выбрать несколько.</Hint>
          {group("Общие — действуют по умолчанию", shared, "Общих профилей нет.")}
          {group("Личные", personal, "Своих профилей пока нет — создайте в «Управлять профилями».")}
          {/* Общие профили по умолчанию — альтернативы, сочетаются только «любым» (17.12.2026). */}
          {!props.isDefaultProfileSelection && props.selectedProfileIds.length > 1 && (
            <div className="mb-3 mt-3 flex items-center gap-3">
              <span className="text-[13px] text-zinc-400">Сочетать на одной площадке:</span>
              <Segmented
                label="Как сочетаются профили"
                size="sm"
                value={filters.relevanceProfileMode}
                onChange={(mode) => onChange({ relevanceProfileMode: mode })}
                items={[
                  { id: "any", label: "любой" },
                  { id: "all", label: "все" },
                ]}
              />
            </div>
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            <Button size="sm" icon={Pencil} onClick={props.onManageProfiles}>
              Управлять профилями…
            </Button>
            {!props.isDefaultProfileSelection && (
              <Button size="sm" variant="ghost" icon={RotateCcw} onClick={props.onProfilesReset}>
                По умолчанию
              </Button>
            )}
            {props.selectedProfileIds.length > 0 && (
              <Button size="sm" variant="ghost" onClick={() => props.onProfilesChange([])}>
                Без профилей
              </Button>
            )}
          </div>
        </>
      );
    }

    case "sources":
      return (
        <>
          <Hint>Ничего не отмечено — все площадки канала.</Hint>
          <OptionGroup
            title="Площадки"
            options={props.sources.map((source) => ({ value: source.key, label: source.name }))}
            selected={filters.sourceKeys}
            onChange={(sourceKeys) => onChange({ sourceKeys })}
          />
        </>
      );

    case "dates":
      return (
        <>
          {/* Не `Field`: тот оборачивает поле в <label>, а кнопку календаря внутри подписи браузер
              нажимает повторно — по щелчку на подпись панель открывалась и тут же закрывалась. */}
          <div className="mb-1.5 text-[13px] font-medium text-zinc-300">Размещён</div>
          <div className="mb-4">
            <DateRangePicker
              label="Дата размещения"
              presets={PAST_PRESETS}
              value={{ start: filters.publishFrom, end: filters.publishTo }}
              onChange={(range) => onChange({ publishFrom: range.start, publishTo: range.end })}
            />
          </div>
          <div className="mb-1.5 text-[13px] font-medium text-zinc-300">Срок подачи заявок</div>
          <div>
            <DateRangePicker
              label="Срок подачи заявок"
              placeholder="Любой срок"
              presets={FUTURE_PRESETS}
              value={{ start: filters.deadlineFrom, end: filters.deadlineTo }}
              onChange={(range) => onChange({ deadlineFrom: range.start, deadlineTo: range.end })}
            />
          </div>
        </>
      );

    case "money":
      return (
        <>
          <RangeInputs label="Сумма, ₽" min={filters.priceMin} max={filters.priceMax} onMin={(priceMin) => onChange({ priceMin })} onMax={(priceMax) => onChange({ priceMax })} />
          <RangeInputs
            label="AI-оценка"
            limit={100}
            maxPlaceholder="100"
            min={filters.aiScoreMin}
            max={filters.aiScoreMax}
            onMin={(aiScoreMin) => onChange({ aiScoreMin })}
            onMax={(aiScoreMax) => onChange({ aiScoreMax })}
          />
          <RangeInputs
            label="% соответствия"
            limit={100}
            maxPlaceholder="100"
            min={filters.winPercentMin}
            max={filters.winPercentMax}
            onMin={(winPercentMin) => onChange({ winPercentMin })}
            onMax={(winPercentMax) => onChange({ winPercentMax })}
          />
          <p className="text-xs leading-relaxed text-zinc-500">Оценка и соответствие есть только у разобранных закупок — остальные с таким фильтром не показываются.</p>
        </>
      );

    case "customer":
      return (
        <>
          <Field label="Организация-заказчик" className="mb-4">
            <Input value={filters.customer} onChange={(e) => onChange({ customer: e.target.value })} placeholder="Наименование организации" maxLength={300} />
          </Field>
          <Select
            className="mb-4"
            label="Регион (заказчик или поставка)"
            value={filters.regionCodes[0] ?? ANY_REGION}
            onChange={(code) => onChange({ regionCodes: code === ANY_REGION ? [] : [code] })}
            options={[{ id: ANY_REGION, label: "Любой регион" }, ...props.regions.map((region) => ({ id: region.code, label: region.name }))]}
          />
          <div className="mb-1.5 text-[13px] font-medium text-zinc-300">Коды ОКПД2</div>
          <div className="flex items-center gap-2">
            <Button className="min-w-0 flex-1 justify-start" onClick={props.onPickOkpd}>
              <span className="min-w-0 truncate">
                {filters.okpd2.length === 0
                  ? "Выбрать в классификаторе"
                  : filters.okpd2.length <= 3
                    ? filters.okpd2.join(", ")
                    : `${filters.okpd2.slice(0, 3).join(", ")} и ещё ${filters.okpd2.length - 3}`}
              </span>
            </Button>
            {filters.okpd2.length > 0 && <Button iconOnly variant="ghost" icon={X} aria-label="Сбросить коды ОКПД2" onClick={() => onChange({ okpd2: [] })} />}
          </div>
        </>
      );

    case "kind":
      return (
        <>
          <Hint>Ничего не отмечено в группе — она не сужает список.</Hint>
          <OptionGroup title="Тип конкурса" options={TENDER_TYPE_OPTIONS} selected={filters.tenderTypes} onChange={(tenderTypes) => onChange({ tenderTypes })} />
          <OptionGroup title="Тип прибора учёта" options={METER_KIND_OPTIONS} selected={filters.meterKinds} onChange={(meterKinds) => onChange({ meterKinds })} defaultOpen={false} />
          <OptionGroup title="Статус на площадке" options={STATUS_OPTIONS} selected={filters.statuses} onChange={(statuses) => onChange({ statuses })} />
          <OptionGroup title="Этап" options={STAGE_OPTIONS} selected={filters.stages} onChange={(stages) => onChange({ stages })} defaultOpen={false} />
          <OptionGroup
            title="Релевантность"
            options={RELEVANCE_OPTIONS}
            selected={filters.relevanceStatuses}
            onChange={(relevanceStatuses) => onChange({ relevanceStatuses })}
            defaultOpen={false}
          />
        </>
      );

    case "tags":
      return (
        <>
          <Hint>Закупка проходит, если у неё есть хотя бы один из отмеченных тегов.</Hint>
          {props.tags.length === 0 ? (
            <p className="text-[13px] text-zinc-500">Тегов пока нет — заведите в карточке закупки кнопкой «Добавить тег».</p>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {props.tags.map((tag) => (
                <TagChip
                  key={tag.id}
                  tag={tag}
                  active={filters.tagIds.includes(tag.id)}
                  onClick={() => onChange({ tagIds: toggleIn(filters.tagIds, tag.id) })}
                  title={filters.tagIds.includes(tag.id) ? `${tag.name} — снять фильтр` : `Показать закупки с тегом «${tag.name}»`}
                />
              ))}
            </div>
          )}
        </>
      );

    case "display":
      return (
        <div className="flex flex-col gap-4">
          <Checkbox isSelected={filters.hideExpired} onChange={(hideExpired) => onChange({ hideExpired })} className="items-start text-sm">
            <span>
              Скрывать закрытые
              {/* Число спрятанного (08.12.2026): без него закупка с истёкшим сроком «не находилась». */}
              {filters.hideExpired && props.closedHidden !== null && props.closedHidden > 0 && (
                <span className="ml-2 rounded-full bg-white/[0.06] px-2 py-0.5 text-xs tabular-nums text-zinc-400">скрыто {props.closedHidden.toLocaleString("ru-RU")}</span>
              )}
              <span className="block text-xs text-zinc-500">Истёкший срок подачи, завершённые и отменённые</span>
            </span>
          </Checkbox>
          <Checkbox isSelected={filters.hideAiRejected} onChange={(hideAiRejected) => onChange({ hideAiRejected })} className="items-start text-sm">
            <span>
              Скрывать отклонённые ИИ
              <span className="block text-xs text-zinc-500">Модель отсекает похожее по словам, но не наше: «счётчик монет». Непроверенное остаётся.</span>
            </span>
          </Checkbox>
          <Checkbox isSelected={filters.onlyAiSelected} onChange={(onlyAiSelected) => onChange({ onlyAiSelected })} className="items-start text-sm">
            <span>
              Только подобранные ИИ
              <span className="block text-xs text-zinc-500">Только те, что модель подтвердила как профильные</span>
            </span>
          </Checkbox>
          <Checkbox isSelected={filters.analyzedOnly} onChange={(analyzedOnly) => onChange({ analyzedOnly })} className="items-start text-sm">
            <span>
              Только разобранные
              {props.analyzedTotal !== null && (
                <span className="ml-2 rounded-full bg-white/[0.06] px-2 py-0.5 text-xs tabular-nums text-zinc-400">{props.analyzedTotal.toLocaleString("ru-RU")}</span>
              )}
              <span className="block text-xs text-zinc-500">Документация прочитана, требования извлечены</span>
            </span>
          </Checkbox>
        </div>
      );
  }
}
