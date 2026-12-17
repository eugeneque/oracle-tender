export function daysLeft(applicationEnd: string | null): number | null {
  if (!applicationEnd) return null;
  // Сравниваем календарные даты (без времени суток): дедлайн "13.08" должен показывать 0 дн.
  // весь день 13-го, а не уходить в минус после полуночи — сравнение полных timestamp
  // заставляло "сегодня" мигать в "срок истёк" в течение того же дня.
  // Даты — московские (17.12.2026, раздел 226), как в карточке и Excel: раньше бралась дата из
  // строки API, то есть в поясе сессии базы, и срок «12.01 в 01:00 МСК» при UTC на сервере
  // считался по 11-му — на день меньше (2 % открытых закупок).
  const end = moscowDay(applicationEnd);
  const today = moscowDay(new Date().toISOString());
  return Math.round((end - today) / (1000 * 60 * 60 * 24));
}

/** Полночь московской календарной даты момента — в виде числа для разности дней. */
function moscowDay(value: string): number {
  const iso = /^\d{4}-\d{2}-\d{2}$/.test(value)
    ? value
    : new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Moscow" }).format(new Date(value));
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return Date.UTC(y, m - 1, d);
}

export function formatPrice(price: string | null, currency: string): string | null {
  if (price === null) return null;
  const value = Number(price);
  if (Number.isNaN(value)) return null;
  const formatted = new Intl.NumberFormat("ru-RU").format(value);
  // Код валюты бывает строчным («rub» у Тендерплана до 17.12.2026) — сравниваем без регистра.
  const code = (currency || "RUB").toUpperCase();
  return code === "RUB" ? `${formatted} ₽` : `${formatted} ${code}`;
}

/** Время в системе хранится в UTC, а показывается в МСК (раздел 8 ТЗ).
 *
 * Часовой пояс задаётся явно, а не берётся из браузера: пользователи работают из разных
 * регионов, а срок подачи заявки — общий для всех и объявлен по московскому времени. Без
 * этого дедлайн «17:00» превращался бы во «20:00» на дальневосточном ноутбуке, и разница
 * замечалась бы уже после срыва подачи. */
const MOSCOW_TZ = "Europe/Moscow";

/** Дата без времени суток (`date` в БД) приходит как «ГГГГ-ММ-ДД» и пояса не имеет.
 *
 * Такую строку `new Date()` разбирает как полночь UTC, и перевод в МСК сдвинул бы её на
 * следующий день не для всех, а только для части значений — поэтому календарная дата
 * форматируется без участия часовых поясов вовсе. */
const DATE_ONLY_RE = /^\d{4}-\d{2}-\d{2}$/;

export function formatDate(value: string | null): string | null {
  if (!value) return null;
  if (DATE_ONLY_RE.test(value)) {
    const [year, month, day] = value.split("-");
    return `${day}.${month}.${year}`;
  }
  return new Date(value).toLocaleDateString("ru-RU", { timeZone: MOSCOW_TZ });
}

export function formatDateTime(value: string | null): string | null {
  if (!value) return null;
  return new Date(value).toLocaleString("ru-RU", { timeZone: MOSCOW_TZ });
}

const STATUS_LABELS: Record<string, string> = {
  collecting_bids: "Сбор заявок",
  evaluation: "Оценка",
  completed: "Завершено",
  cancelled: "Отменено",
};

export function statusLabel(status: string | null): string {
  if (!status) return "Без статуса";
  return STATUS_LABELS[status] ?? status;
}

const TENDER_TYPE_LABELS: Record<string, string> = {
  supply_only: "Поставка ИПУ",
  complex: "Комплекс (ПУ + работы)",
  works_only: "Работы (СМР и ПНР)",
  reverification: "Переповерка",
  other: "Прочее",
};

/** Тип конкурса — Приложение E ТЗ. */
export function tenderTypeLabel(type: string | null): string | null {
  if (!type) return null;
  return TENDER_TYPE_LABELS[type] ?? type;
}

const COMPLIANCE_LABELS: Record<string, string> = {
  meets: "Соответствует",
  partial: "Частично",
  not_meets: "Не соответствует",
  no_data: "Нет данных",
};

export function complianceLabel(value: string): string {
  return COMPLIANCE_LABELS[value] ?? value;
}

/** Процент победителя приходит строкой (Numeric в БД) — к числу для отрисовки. */
export function percentValue(value: string | null): number | null {
  if (value === null) return null;
  const parsed = Number(value);
  return Number.isNaN(parsed) ? null : Math.round(parsed);
}

const COMPLIANCE_SOURCE_LABELS: Record<string, string> = {
  si_type: "Описание типа (ФГИС)",
  product_catalog: "Каталог продукции",
  user_manual_fallback: "Руководство пользователя",
  ai_semantic: "Вывод ИИ по смыслу",
  upper_software: "Список ПО верхнего уровня",
  admission_registry: "Запись в реестре допуска",
  astra_catalog: "Каталог «Ready for Astra»",
  expert_rule: "Правило тендерного отдела",
  tz_reference: "Эталон ТЗ",
  human_review: "Исправлено специалистом",
};

/** Источник вердикта — три шага сопоставления раздела 5.5 ТЗ. */
export function complianceSourceLabel(value: string | null): string | null {
  if (!value) return null;
  return COMPLIANCE_SOURCE_LABELS[value] ?? value;
}

const RELEVANCE_LABELS: Record<string, string> = {
  new: "Не проверен",
  confirmed: "Релевантный",
  rejected: "Неактуальный",
};

export function relevanceLabel(value: string): string {
  return RELEVANCE_LABELS[value] ?? value;
}

/** Пороги цвета процента победителя — раздел 5.6 ТЗ: зелёный ≥80, жёлтый 50–80, красный <50. */
export function percentTextClass(percent: number): string {
  if (percent >= 80) return "text-emerald-400";
  if (percent >= 50) return "text-amber-400";
  return "text-red-400";
}

// Этап `ai_selected` показывается как «Новая» (04.09.2026), а не «AI отобрал». Прежняя
// подпись обманывала: это значение по умолчанию, которое получает КАЖДАЯ собранная закупка,
// никакого решения модели за ним нет. Решение модели — отдельная метка «Наша тематика»
// (`tenders.ai_relevant`, до 18.09.2026 — «Подобрано ИИ»), и две разные вещи под похожими
// названиями путали работу.
const STAGE_LABELS_MAP: Record<string, string> = {
  ai_selected: "Новая",
  under_review: "На проверке",
  application_submitted: "Заявка подана",
  won: "Выиграли",
  lost: "Проиграли",
  rejected: "Отклонён",
};

/** Этап внутреннего пайплайна (раздел 5.6 ТЗ) — не путать со статусом закупки на площадке. */
export function stageLabel(value: string | null): string {
  if (!value) return "Без этапа";
  return STAGE_LABELS_MAP[value] ?? value;
}

/** Что означает этап — подсказка рядом с полем.
 *
 * Этап отвечает на вопрос «что МЫ с этой закупкой делаем», и ставит его человек. Это
 * ортогонально и статусу закупки на площадке («идёт приём заявок»), и решению модели
 * («Наша тематика»): первое — состояние торгов, второе — мнение системы, а этап — наша работа.
 */
const STAGE_HINTS_MAP: Record<string, string> = {
  ai_selected:
    "Закупка собрана системой, человек её ещё не смотрел. Стартовое состояние — его получает каждый новый тендер.",
  under_review:
    "Взяли в работу: тендерный отдел разбирает документацию и решает, подавать ли заявку.",
  application_submitted:
    "Заявка подана. По этому этапу система потом определяет проигрыши: если контракт достался не нам, участие запишется как проигранное.",
  won: "Контракт наш.",
  lost: "Участвовали и проиграли по существу.",
  rejected: "Не идём: закупка не подходит или решили не участвовать.",
};

export function stageHint(value: string | null): string | null {
  if (!value) return null;
  return STAGE_HINTS_MAP[value] ?? null;
}

const VERDICT_LABELS_MAP: Record<string, string> = {
  go: "ИДТИ",
  go_with_reservations: "ИДТИ С ОГОВОРКАМИ",
  no_go: "НЕ ИДТИ",
};

export function verdictLabel(value: string | null): string | null {
  if (!value) return null;
  return VERDICT_LABELS_MAP[value] ?? value;
}

/** Цвет бейджа AI-оценки. Те же пороги, что у процента соответствия (раздел 5.6 ТЗ):
 * зелёный ≥80%, жёлтый 50–80%, красный <50%. */
export function scoreBadgeClass(percent: number | null): string {
  if (percent === null) return "border-white/10 bg-white/5 text-zinc-500";
  if (percent >= 80) return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
  if (percent >= 50) return "border-amber-500/30 bg-amber-500/10 text-amber-300";
  return "border-red-500/30 bg-red-500/10 text-red-300";
}

/** Русское склонение существительного при числе: «1 участие», «2 участия», «5 участий».
 *
 * Нужно ровно там, где число подставляется в текст рядом со словом. Без склонения строка
 * читается как машинный вывод («от 1 участий»), а раздел, объясняющий пользователю, откуда
 * взялась цифра, теряет доверие именно на таких мелочах. */
export function plural(count: number, one: string, few: string, many: string): string {
  const mod100 = Math.abs(count) % 100;
  const mod10 = mod100 % 10;
  if (mod100 >= 11 && mod100 <= 14) return many;
  if (mod10 === 1) return one;
  if (mod10 >= 2 && mod10 <= 4) return few;
  return many;
}

const SUPPORT_STATUS_STYLES: Record<string, { label: string; className: string }> = {
  supported: { label: "есть в списке", className: "bg-emerald-500/10 text-emerald-400" },
  not_listed: { label: "в списке нет", className: "bg-red-500/10 text-red-400" },
  protocol_only: { label: "только по протоколу СПОДЭС", className: "bg-amber-500/10 text-amber-400" },
  not_synced: { label: "список не прочитан", className: "bg-zinc-500/10 text-zinc-400" },
};

/** Статус производителя в списке поддерживаемого оборудования ПО верхнего уровня
 * (`PlatformSupportStatus`): подпись и цвет — одни и те же в каталоге и в карточке закупки. */
export function supportStatusStyle(status: string): { label: string; className: string } {
  return SUPPORT_STATUS_STYLES[status] ?? SUPPORT_STATUS_STYLES.not_synced;
}

const REGISTRY_STATE_STYLES: Record<string, { label: string; className: string }> = {
  active: { label: "действует", className: "bg-emerald-500/10 text-emerald-400" },
  expiring: { label: "истекает", className: "bg-amber-500/10 text-amber-400" },
  expired: { label: "истекла", className: "bg-red-500/10 text-red-400" },
  absent: { label: "записи нет", className: "bg-red-500/10 text-red-400" },
  unknown: { label: "не проверялось", className: "bg-zinc-500/10 text-zinc-400" },
};

/** Состояние записи о допуске в реестре (`RegistryRecordState`): подпись и цвет — одни и
 * те же в каталоге и в карточке закупки. «Не проверялось» нарочно серое, а не красное:
 * незаведённая запись — это отсутствие сведений, а не отсутствие допуска. */
export function registryStateStyle(state: string): { label: string; className: string } {
  return REGISTRY_STATE_STYLES[state] ?? REGISTRY_STATE_STYLES.unknown;
}

// Описательная приписка перед обозначением прибора: «Счетчики электрической энергии
// однофазные многофункциональные МИРТЕК-12-РУ-SP17» — так модели называет реестр ФГИС и часть
// сайтов. В справочнике нужна только модель (замечание 14.10.2026): приписка съедала ширину
// карточки, и в матрице вместо «МИРТЕК-12-РУ-SP17» читалось «Счетчики электрическ…».
const DESCRIPTIVE_HEAD = /^(сч[её]тчик|электросч[её]тчик|прибор|устройств|измерител|преобразовател)/i;
// Прилагательные перед описанием: «Многофункциональный однофазный счетчик электроэнергии CE210
// C10.746…» у Энергомеры (замечание 16.12.2026: «сократить наименования модификаций»).
const LEADING_ADJECTIVE = /^(многофункциональн|однофазн|тр[её]хфазн|интеллектуальн|электронн|многотарифн|малогабаритн|статическ)[а-яё]*,?$/i;
const LOWERCASE_WORD = /^(?:[а-яё][а-яё,\-–]*|[-–—])$/;
const QUALIFIER_WORD = /^(?:со?|без|для)$/;
// Обозначение модели начинается с цифры, латиницы или кавычки: «CE210…», ««Пульсар 1Т»», «i-PROM.1».
const MODEL_LIKE = /^[«"0-9A-Za-z]/;
const TRAILING_ADJECTIVE = /[а-яё](?:ый|ий|ой|ая|ое|ые|ие)[,]?$/;

/** Наименование прибора без описательной приписки: «Счетчик электроэнергии трехфазный
 * МИР С-04 малогабаритный» → «МИР С-04». Полное название остаётся в подсказке и в базе —
 * по нему ищут в реестре и сопоставляют с ТЗ. */
// Короткие названия для соседних плашек (замечание 16.12.2026): сокращение не должно склеивать
// разные модели — «Счетчик … наружный МИР С-04» и «Счетчик … МИР С-04 малогабаритный» оба дали
// бы «МИР С-04». Совпавшим возвращается полное название, остальным — короткое.
export function distinctDisplayNames(names: string[]): Map<string, string> {
  const byShort = new Map<string, Set<string>>();
  for (const name of names) {
    const short = productDisplayName(name);
    (byShort.get(short) ?? byShort.set(short, new Set()).get(short)!).add(name.trim());
  }
  const result = new Map<string, string>();
  for (const name of names) {
    const short = productDisplayName(name);
    result.set(name, (byShort.get(short)?.size ?? 0) > 1 ? name.trim() : short);
  }
  return result;
}

export function productDisplayName(name: string): string {
  const trimmed = name.trim();
  const words = trimmed.split(/\s+/);
  let head = 0;
  while (head < words.length - 1 && LEADING_ADJECTIVE.test(words[head])) head += 1;
  if (!DESCRIPTIVE_HEAD.test(words[head] ?? "")) return trimmed;
  let start = head + 1;
  // «… прибор учета электрической энергии со сплит-дисплеем i-PROM.1» — оговорка с предлогом
  // отличает модель от соседней «i-PROM.1» и остаётся: «i-PROM.1 со сплит-дисплеем».
  let qualifier = -1;
  while (start < words.length && LOWERCASE_WORD.test(words[start])) {
    if (qualifier < 0 && QUALIFIER_WORD.test(words[start])) qualifier = start;
    start += 1;
  }
  const modelFirst = MODEL_LIKE.test(words[start] ?? "");
  let end = words.length;
  // Хвостовое прилагательное («МИР С-04 малогабаритный») — приписка; перечень функций после
  // обозначения («Пульсар 1Т ЖКИ оптопорт 5/60 A без кнопки, реле») — различие исполнений.
  while (end > start + 1 && LOWERCASE_WORD.test(words[end - 1]) && (!modelFirst || TRAILING_ADJECTIVE.test(words[end - 1])))
    end -= 1;
  const rest = words.slice(start, end);
  // Описание с моделью в середине («… с функцией диагностирования … ОЗЗ в сетях …») — не
  // приписка, а часть названия: обрезанный кусок читался бы бессмыслицей.
  if (!modelFirst && rest.filter((word) => LOWERCASE_WORD.test(word)).length >= 2) return trimmed;
  // «Электросчетчик «Пульсар 1Т» 4G, RS-485» → «Пульсар 1Т 4G, RS-485»: кавычки — от приписки.
  const model = rest.join(" ").replace(/[«»"]/g, "").replace(/[,\s]+$/, "");
  if (!model) return trimmed;
  return qualifier >= 0 ? `${model} ${words.slice(qualifier, start).join(" ")}` : model;
}
