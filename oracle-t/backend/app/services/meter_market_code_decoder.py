"""«Рынок ПУ»: разбор написания из поверки по справочнику расшифровки кодов (01.12.2026, раздел 144).

Справочник `meter_market_code_entries` (разделы 139–142) заводился, чтобы его данные работали во всей
аналитике, а не только подсказкой ИИ-разметке. Здесь написание раскладывается на коды своего типа СИ:

- коды с разделителями внутри (`ПСЧ-4ТМ.06.40`, `SP.131RL`) ищутся подстрокой целиком — это строки таблиц
  исполнений;
- остальное режется на группы по `-`, пробелу, `,`, `;`, `.`; группа сопоставляется с кодом целиком
  (`RS485`, `131RAL`, `RF2400/1` по семейству `RF2400/n`) либо раскладывается на коды подряд без остатка
  (`G2RPZ1B` → G2 + R + P + Z1B, `IQORG(4)` → I + Q + O + R + G(4)). Группа, которую не удалось разложить
  целиком, не расшифровывается: угадывать буквы внутри чужого слова нельзя.
- `n` в коде — номер (`G/n`, `M(n)`, `Vn`), коды-пояснения «(нет символа …)», `n`, `n×` в разбор не идут.

Интерфейс. Значение кода часто описывает несколько позиций условного обозначения («Тип интерфейса —
Ethernet; в дополнительных функциях — наружная установка» у МИР). Каналы берутся только из роли
интерфейса (или из значения целиком, если ролей нет), а позиция определяется так: интерфейсы — **первая
подряд идущая серия групп**, в которых есть коды интерфейса. Поэтому у «МИР С-04…-GZ1B-KNQ-E-D» `E`
после функций не считается Ethernet, а у НАРТИС «…-RF2400/2-RS485-P1-…» берутся оба кода. Значение вида
«нет символа W — счётчик с радиомодемом NB-Fi» добавляет канал, когда буквы нет в группе опций.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Iterable

from sqlalchemy import text
from sqlalchemy.engine import Connection

_CYR_TO_LAT = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")
_SEPARATORS = re.compile(r"[-\s,;.]+")
_INNER_SEPARATOR = re.compile(r"[-.\s]")
_COUNT = re.compile(r"^\d+[X×]")  # «2×RS485»

# Каналы в подписи интерфейса — те же, что в таблице кодов (раздел 122).
_CHANNELS: tuple[tuple[re.Pattern[str], str], ...] = (
    # «EIA 485», «EIA-232» — те же интерфейсы под названием стандарта (Ленэлектро, НЕВА МТ; раздел 213)
    (re.compile(r"RS-?485|EIA[- ]?485", re.I), "RS"),
    (re.compile(r"RS-?232|EIA[- ]?232", re.I), "RS-232"),
    (re.compile(r"(?<![A-Za-z])CAN(?![A-Za-z])"), "CAN"),
    (re.compile(r"NB[- ]?IoT", re.I), "NB-IoT"),
    (re.compile(r"NB[- ]?Fi", re.I), "NB-Fi"),
    # «сотовый 2G (GPRS) модем», «3G (UMTS)», «коммуникатор 3G» — сотовая связь, в отчёте — GSM (РОКИП, ТЕ/СЭБ;
    # раздел 213): скобки «(GPRS)» вырезаются до поиска, и «2G» оставался без канала. 4G — LTE (ниже).
    (re.compile(r"GSM|GPRS|UMTS|сотов\w*\s+связ|(?<![\w(])[23]G(?![\w)])", re.I), "GSM"),
    (re.compile(r"(?<![A-Za-z])LTE(?![A-Za-z])|(?<![\w(])4G(?!\w)"), "LTE"),
    (re.compile(r"LoRa", re.I), "LoRaWAN"),
    (re.compile(r"LPWAN", re.I), "LPWAN"),
    (re.compile(r"ZigBee", re.I), "ZigBee"),
    (re.compile(r"Bluetooth", re.I), "Bluetooth"),
    (re.compile(r"Wi-?Fi", re.I), "Wi-Fi"),
    (re.compile(r"Ethernet", re.I), "Ethernet"),
    (re.compile(r"PLC|(?<![A-Za-z])PLRF(?![A-Za-z])", re.I), "PLC"),  # «комбинированный модем PLRF» — PLC и радио
    (re.compile(r"M-?Bus|М-шин", re.I), "M-Bus"),
    (re.compile(r"(?<![A-Za-z])USB(?![A-Za-z])"), "USB"),
    # «MOD/n — универсальный интерфейс для подключения сменного модуля связи» у МИРТЕК: в отчёте «mod»
    # («RF2400/6-MOD» — «Bluetooth, mod», видео аналитика 04.12.2026).
    (re.compile(r"интерфейс\w*\s+для\s+подключения\s+сменного\s+модуля", re.I), "mod"),
    # ФОБОС M(n)/SM(n) — «с возможностью установки сменного модуля связи»: тоже «mod» (аналитик 07.12.2026,
    # «ФОБОС 1 … IQOG(4)LM(1)-C» — «GSM и NB-Fi + mod»). 04.12.2026 мы считали это признаком корпуса — ошибочно.
    # «(нет символа М) — без возможности установки …» сюда не попадает: «с» перед «возможностью» обязательно.
    (re.compile(r"(?<!без\s)(?<![А-Яа-яЁё])с\s+возможностью\s+установки\s+сменного\s+модуля", re.I), "mod"),
    # «mod» латиницей в значении — так аналитик вводит код в «Расшифровке кодов» («M — mod»).
    (re.compile(r"(?<![A-Za-z])mod(?![A-Za-z])", re.I), "mod"),
)
_EXPLICIT_RF = re.compile(r"(?<![A-Za-z])(?:RF|PLRF)(?![A-Za-z0-9])")
# «модем ISM М-4.01 (430 МГц)», «(860 МГц)» у ТЕ/СЭБ/ПСЧ, «Интерфейс — радио» у Пульсара — тоже радиоканал (раздел 213)
_RADIO = re.compile(
    r"433|868|(?<!\d)4[23]0\s*МГц|(?<!\d)8[67]0\s*МГц|(?<![A-Za-z])ISM(?![A-Za-z])|"
    r"радио(?:интерфейс|канал|модем|модул|связ|(?![а-яё]))",
    re.I,
)
_RADIO_2400 = re.compile(r"2400\s*МГц|2,4\s*ГГц", re.I)
# «в дополнительных функциях — …», «в протоколе обмена — …»: роль кода в другой позиции обозначения.
_ROLE = re.compile(r"^\s*(?:в\s+)?([^—–:]{2,60}?)\s*(?:\([^)]*\))?\s*[—–]\s*(.+)$", re.I | re.S)
_INTERFACE_ROLE = re.compile(r"интерфейс|коммуникацион|модул\w*\s+связи|связ", re.I)
_ABSENCE = re.compile(r"нет\s+символа\s+([A-Za-zА-Яа-я0-9]+)\s*[—–-]\s*([^)]*)", re.I)
_NEGATIVE = re.compile(r"(?<!\w)без\s+\w*", re.I)
# Признак, заданный «да/нет» после двоеточия: «внешнее питание RS-485: Нет; радиомодем: Есть» (описания типа
# СЭБ-1ТМ.0x НЗиФ, 17.12.2026). «Нет» — канала нет, «Есть» — признак есть, значение — его название.
_STATED = re.compile(
    r"^(?P<subject>[^:]{2,80}?)\s*:\s*(?:(?P<yes>есть|да|имеется|присутствует)|(?P<no>нет|отсутствует|не\s+имеется))\s*\.?$",
    re.I,
)


def normalize(value: str) -> str:
    return value.upper().translate(_CYR_TO_LAT).replace(" ", "")


def _channels(fragment: str) -> tuple[tuple[str, ...], bool]:
    """Каналы, названные во фрагменте значения; второй флаг — 2400 МГц без названия канала."""

    cleaned = re.sub(r"\((?:GPRS|[2-5]G)\)", "", fragment)  # «GSM (4G)» — это GSM
    cleaned = re.sub(r"оптическ\w*\s+порт\w*|оптопорт\w*", "", cleaned, flags=re.I)
    found = [label for pattern, label in _CHANNELS if pattern.search(cleaned)]
    ambiguous = False
    named_radio = {"ZigBee", "Bluetooth", "Wi-Fi", "NB-IoT", "NB-Fi", "LoRaWAN", "LPWAN", "GSM", "LTE"} & set(found)
    if _RADIO_2400.search(cleaned) and not {"ZigBee", "Bluetooth"} & set(found):
        ambiguous = True
    elif _EXPLICIT_RF.search(cleaned) or (_RADIO.search(cleaned) and not named_radio):
        found.append("RF")  # «оптопорт, RS-485, RF» у НАРТИС-300; «радиоинтерфейс» без названия канала
    return tuple(dict.fromkeys(found)), ambiguous


@dataclass(frozen=True)
class Code:
    code: str  # как в справочнике
    meaning: str
    pattern: re.Pattern[str]
    channels: tuple[str, ...] = ()  # каналы роли интерфейса
    ambiguous: bool = False  # интерфейс 2400 МГц без названия канала
    pure: bool = False  # значение только об интерфейсе (одна роль)
    absence: tuple[str, ...] = ()  # «нет символа <код> — …»: каналы при отсутствии кода
    design: str | None = None  # din | cabinet | split — роль корпуса/установки (раздел 145)
    design_text: str = ""
    phase: str | None = None  # 1ф | 3ф
    phase_text: str = ""
    # «GSM + mod (PLC+RF)» в значении — часть «mod (…)» подписи дословно: сменный модуль, а не встроенные
    # каналы (аналитик 14.12.2026, Энергомера «GB04смPLCRF»; раздел 190)
    extra: str = ""
    # Почему канал не назван, хотя код — об интерфейсе (14.12.2026, раздел 191): «n — стандарт/технология» у
    # общего радиокода («Gn», «Fn» Меркурия) — канал зависит от номера. Такой код идёт на согласование с подсказкой
    # внести точный код («G4 — GSM»), а не даёт «RF».
    vague: str = ""
    # Короткое значение без канала у кода вида «BPL03» — подпись интерфейса как есть («BPL03 — замена брака», аналитик
    # 15.12.2026, раздел 193). Берётся только для кода модуля связи (`module_hits`): в других позициях такое значение
    # чаще описывает исполнение.
    verbatim: str = ""
    # Позиции обозначения, о которых говорит значение («Функции — слаботочное реле; в дополнительных функциях — …
    # DIN-рейку» у МИР: функции и дополнительные функции), и позиция, где код задаёт исполнение (16.12.2026, раздел 201)
    roles: tuple[str, ...] = ()
    design_role: str = ""
    # «R — В начале кода — учёт реактивной энергии; в интерфейсах — RS485» (Меркурий 75755-19, аналитик 17.12.2026,
    # раздел 211): роль кода задаёт позиция. В первой буквенной группе («ARTM2») — не интерфейс, в остальных
    # («PBR.L2») — интерфейс, даже рядом с кодами функций (P, B). Пусто — у значения нет роли «в начале кода».
    leading: str = ""
    # Код-заполнитель «BX — Bluetooth (X — исполнение модема)», у которого та же буква — отдельный код («B — базовое
    # исполнение») — НЕВА СТ4, раздел 213. Читается только в позиции модуля — после «-», как в описании типа
    # («НЕВА СТ4 … XXX – XX»): «B1SPIO22-G3E» — базовое исполнение (RS-485) и GSM, а не Bluetooth.
    shadowed: bool = False

    @property
    def interface(self) -> bool:
        return bool(self.channels) or self.ambiguous or bool(self.extra)

    @property
    def family(self) -> bool:
        """«G/n», «RF2400/n», «M(n)» — общее правило для любого номера; точный код аналитика главнее."""

        return r"\d" in self.pattern.pattern


# Перечень в скобках с «и др.», «и т. д.», «или иные», «например» — примеры каналов, а не каналы прибора
# (14.12.2026, раздел 191): «F — Радиоканал / радиомодем (ZigBee, LoRa, NB-IoT, WiFi, 433 МГц, 868 МГц и др.)» у
# Матрицы давал четыре интерфейса сразу — тот же класс ошибки, что «лишние интерфейсы» у НАРТИС-Р1 (раздел 189).
_EXAMPLES = re.compile(
    r"\((?=[^()]*(?:\bи\s+др|\bи\s+т\.?\s*[дп]|\bили\s+ин\w+|\bи\s+проч|\bнапример|\bи\s+другие))[^()]*\)", re.I
)
# Роль-заполнитель номера в значении: «n — стандарт/технология (1–9)», «xx — вариант модуля связи»
_NUMBER_ROLE = re.compile(r"^(?:n|nn|x{1,3}|y|n×|nx)$", re.I)
_NUMBER_PART = re.compile(r"^\s*(?:n|nn|x{1,3}|y)\s*[—–-]\s*(.+)$", re.I | re.S)
_BY_NUMBER = re.compile(r"стандарт|технолог|тип\w*\s+(?:радио)?модул|вид\w*\s+связ", re.I)


def _without_examples(meaning: str) -> str:
    """Значение без перечня-примеров в скобках — если в скобках названо больше одного канала."""

    def drop(match: re.Match[str]) -> str:
        return "" if len(_channels(match.group(0))[0]) > 1 else match.group(0)

    return _EXAMPLES.sub(drop, meaning)


def _stated_parts(parts: list[str]) -> list[str]:
    """Части «признак: Есть/Нет» — по ответу. До 17.12.2026 из «внешнее питание RS-485: Нет; радиомодем: Нет»
    брались названия каналов, и у СЭБ-1ТМ.04.44 стояло «интерфейс: RS, RF» при обоих «Нет»."""

    kept: list[str] = []
    for part in parts:
        match = _STATED.match(part)
        if match is None:
            kept.append(part)
        elif match.group("yes"):
            kept.append(match.group("subject").strip())
    return kept


def _parse_meaning(code: str, meaning: str) -> tuple[tuple[str, ...], bool, bool, tuple[str, ...], str]:
    absence: tuple[str, ...] = ()
    for letter, tail in _ABSENCE.findall(meaning):
        if normalize(letter) == normalize(code):
            found, _ = _channels(tail)
            absence = found
    body = _without_examples(_ABSENCE.sub("", meaning))
    parts = [p.strip() for p in body.split(";") if p.strip()]
    if any(_STATED.match(p) for p in parts):
        parts = _stated_parts(parts)
        body = "; ".join(parts)
    roles = [(_ROLE.match(p), p) for p in parts]
    labelled = [(m.group(1), m.group(2)) for m, _ in roles if m and len(parts) > 1]
    if len(parts) > 1 and len(labelled) == len(parts):
        # «n — стандарт/технология» описывает номер кода, а не другую роль: код остаётся «только об интерфейсе»
        numbered = [value for role, value in labelled if _NUMBER_ROLE.match(role.strip())]
        named = [(role, value) for role, value in labelled if not _NUMBER_ROLE.match(role.strip())]
        interface_parts = [value for role, value in named if _INTERFACE_ROLE.search(role)]
        channels: list[str] = []
        ambiguous = False
        for value in interface_parts:
            found, amb = _channels(value)
            channels.extend(found)
            ambiguous = ambiguous or amb
        pure = bool(interface_parts) and len(interface_parts) == len(named)
        vague = ""
        if tuple(channels) == ("RF",) and any(_BY_NUMBER.search(v) for v in numbered):
            vague = "канал зависит от номера в коде (" + "; ".join(numbered) + ")"
            return (), True, pure, absence, vague
        return tuple(dict.fromkeys(channels)), ambiguous and not channels, pure, absence, vague
    if _NEGATIVE.search(body) and not re.search(r"[,:]", body):
        return (), False, False, absence, ""  # «модификация без радиомодема»
    # «Радиоинтерфейс RF; n — стандарт/технология беспроводной связи» (Меркурий «Fn»): часть про номер в каналы не
    # идёт, а общий «RF» при номере-технологии — не канал прибора («F04» у модификации — LoRaWAN)
    numbered = [m.group(1) for m in (_NUMBER_PART.match(p) for p in parts) if m]
    rest = "; ".join(p for p in parts if not _NUMBER_PART.match(p)) if numbered else body
    found, ambiguous = _channels(rest)
    if found == ("RF",) and any(_BY_NUMBER.search(v) for v in numbered):
        return (), True, True, absence, "канал зависит от номера в коде (" + "; ".join(numbered) + ")"
    return found, ambiguous, True, absence, ""


# ── Исполнение и тип ПУ (раздел 145) ───────────────────────────────────────────────────────

# Порядок важен: «Сплит-исполнение для установки на опору» — сплит, «на DIN-рейку» раньше «в щиток»
# («счётчик для установки в щиток на DIN-рейку» — DIN). «Наружная установка» у МИР/ТЕ — сплит
# (21 пример аналитика «Телематические решения и МиР», 27.11.2026).
_DESIGN_CLASSES = (
    (re.compile(r"сплит|split|на\s+опор|опор\w*\s+(?:ЛЭП|ВЛ)|наружн\w*\s+установ|для\s+наружн", re.I), "split"),
    (re.compile(r"DIN|дин-?рейк|на\s+рейк", re.I), "din"),
    (re.compile(r"щит|шкаф", re.I), "cabinet"),
)
# Фрагмент значения говорит о корпусе/установке самого счётчика, а не о модеме или функции.
_DESIGN_ROLE = re.compile(r"корпус|исполнени|установк|крепл|архитектур|монтаж|сплит", re.I)
_NOT_METER = re.compile(r"модем|модул|антенн|дисплей|индикатор|пульт", re.I)
_METER = re.compile(r"сч[её]тчик|корпус|исполнени", re.I)
_PHASES = ((re.compile(r"однофазн", re.I), "1ф"), (re.compile(r"тр[её]хфазн", re.I), "3ф"))


def _fragments(meaning: str) -> list[str]:
    body = _ABSENCE.sub("", meaning)
    return [p.strip() for p in body.split(";") if p.strip()]


def _design_of(meaning: str) -> tuple[str | None, str]:
    for fragment in _fragments(meaning):
        if not _DESIGN_ROLE.search(fragment) or _NOT_METER.search(fragment) and not _METER.search(fragment):
            continue  # «модем ethernet (только din-рейка)» — не корпус счётчика
        for pattern, design in _DESIGN_CLASSES:
            if pattern.search(fragment):
                return design, fragment
    return None, ""


_ROLE_STOP = {"в", "во", "на", "для"}


def _role_key(fragment: str) -> str:
    """Позиция обозначения, о которой говорит фрагмент значения: «Функции — …» и «в дополнительных функциях — …» —
    «функци» и «дополн функци», «Тип интерфейса — …» — «тип интерф». Пусто — фрагмент не о позиции: «Класс точности
    0,2S/0,5, интервал между поверками 10 лет — МИР С-07» — это пояснение, а не роль (больше трёх слов до тире)."""

    match = _ROLE.match(fragment)
    if not match:
        return ""
    words = [w for w in re.findall(r"[а-яёa-z]+", re.sub(r"\([^)]*\)", "", match.group(1)).lower()) if w not in _ROLE_STOP]
    if not words or len(words) > 3 or _NUMBER_ROLE.match(match.group(1).strip()):
        return ""
    return " ".join(w[:6] for w in words)


def _phase_of(meaning: str) -> tuple[str | None, str]:
    for fragment in _fragments(meaning):
        if _NOT_METER.search(fragment) and not _METER.search(fragment):
            continue  # «модем PLC M-2.01.01 (однофазный)»
        found = {phase for pattern, phase in _PHASES if pattern.search(fragment)}
        if len(found) == 1:
            return found.pop(), fragment
    return None, ""


# Значение объясняет заглавную X кода как заполнитель: «GX — GSM-модем (X — исполнение модема)», «GSMХ — … (Х —
# исполнение модема)», «IOXX — … первая цифра — входы, вторая — выходы», «X1X2X3X4X5 — пять цифр после интерфейсов»
# (17.12.2026, раздел 213). Без такого слова заглавная X — буква кода («X — улучшенный корпус» у Меркурия).
_PLACEHOLDER_MEANING = re.compile(r"(?:^|[(;,\s])[XХ]{1,2}\s*[—–-]|цифр", re.I)


_PLACEHOLDER_HEAD = re.compile(r"(.*?[A-ZА-Я0-9])[XХ]+")


def _pattern(code: str, meaning: str = "") -> re.Pattern[str] | None:
    raw = code.strip()
    if not raw or raw.startswith("(нет") or raw in {"n", "n×", "nx"} or re.search(r"[а-яё]{3,}", raw):
        return None
    # Заполнители номера заглавной X (латиница или кириллица) — только если значение так и говорит (раздел 213): у НЕВА
    # «BCSPIO22-G3E» и «RF5PC», у РОКИП «4GR1OS00200» коды искались буквально («GX», «X1X2X3X4X5») и группа целиком не
    # читалась — вместе с интерфейсом и исполнением.
    if _PLACEHOLDER_MEANING.search(meaning):
        if re.fullmatch(r"(?:[XХ]\d)+", raw):  # «X1X2X3X4X5» — пять цифр подряд
            return re.compile(rf"\d{{{len(raw) // 2}}}")
        if re.search(r"(?<=[A-ZА-Я0-9])[XХ]+$", raw):
            head, run = re.match(r"(.*?)([XХ]+)$", raw).groups()
            digits = r"\d{1,2}" if len(run) == 1 else rf"\d{{{len(run)}}}"
            return re.compile(re.escape(normalize(head)) + digits)
    # «M(n)»: без номера — базовая модель («нет символа (n) — базовая модель корпуса» у ФОБОС), номер необязателен
    optional = re.fullmatch(r"(.*[A-Za-zА-Яа-я])\(n\)", raw)
    if optional:
        return re.compile(re.escape(normalize(optional.group(1))) + r"(?:\(\d+\))?")
    # «Bx — …; x — антенна: нет символа — встроенная, 1 — внешняя» (Энергомера CE210), «Gxxy — …; xx — вариант модуля
    # связи, y — конструктивная особенность» (Милур), «AxRx» (Ленэлектро): строчные x — необязательные цифры, y — буква
    # исполнения, её не читаем (иначе «H11Z» съел бы и «Z» — радиоинтерфейс). До 15.12.2026 такие коды искались буквально
    # («BX», «GXXY») и не находились ни в одном обозначении — запись аналитика молча не работала (раздел 192).
    # Кириллическая «х» — то же, что латинская x: «GSх — GSM-модем; х — номер модели», «Dх — DIN-рейка» у Ленэлектро
    # (раздел 213; до этого «OR4GS1NB1», «D6» не читались, интерфейс и исполнение по коду терялись).
    if re.search(r"(?<=[A-ZА-Я0-9])[xх]+y?(?=[A-ZА-Я]|$)", raw):
        pieces = re.split(r"(?<=[A-ZА-Я0-9])([xх]+)y?(?=[A-ZА-Я]|$)", raw)
        pattern = ""
        for index, piece in enumerate(pieces):
            pattern += rf"\d{{0,{len(piece)}}}" if index % 2 else re.escape(normalize(piece))
        return re.compile(pattern)
    # «xO — количество выходов телемеханики» (Матрица): число перед кодом необязательно
    lead = re.fullmatch(r"[xх]([A-ZА-Я][A-Za-zА-Яа-я0-9]*)", raw)
    if lead:
        return re.compile(r"\d{0,2}" + re.escape(normalize(lead.group(1))))
    # n — номер: «G/n», «(n)», «Vn», «RF433/n»
    marked = re.sub(r"(?<=[/(])n(?=\)|$)|(?<=[A-ZА-Я])n$", "\x00", raw)
    parts = [re.escape(normalize(p)) for p in marked.split("\x00")]
    return re.compile(r"\d+".join(parts))


@dataclass(frozen=True)
class DesignAbsence:
    """«(нет символа E/S) — счётчик внутренней установки на щит» у МИР: исполнение, если букв нет."""

    letters: tuple[str, ...]
    design: str
    note: str


@dataclass
class Codebook:
    codes: list[Code] = field(default_factory=list)
    design_absence: list[DesignAbsence] = field(default_factory=list)
    # «(все модификации) — во всех модификациях присутствуют RS-485 и Bluetooth» (НАРТИС-Р1/Р3): сведение
    # о типе, не код; в интерфейс написания с 14.12.2026 не идёт (раздел 189)
    baseline: tuple[str, ...] = ()
    baseline_note: str = ""
    # Слова названия модели из обозначения типа («АТОМ», «ПУЛЬСАР», «НЕВА»): не коды (07.12.2026, раздел 158).
    names: frozenset[str] = frozenset()
    # «1–9 — номер модификации интерфейса, добавляется к обозначению основного или дополнительного интерфейса»
    # (НАРТИС-Р1/Р3): «ZB2» — ZigBee, модуль 2 (14.12.2026, раздел 189). Пусто — такой записи у типа нет.
    interface_numbers: str = ""
    # «XXX (последняя группа) — обозначение встроенного модуля связи … PL03, GS01» (Энергомера): код модуля
    # из справочника главнее букв позиции интерфейса (14.12.2026, раздел 190). Пусто — такой записи нет.
    module_group: str = ""
    # «XX/XX — два модуля через «/»» (НЕВА СП111/СП311): «G3/R4» — GSM и RS-485 (раздел 213). Пусто — записи нет.
    module_pair: str = ""
    # Названия моделей из обозначения типа целиком («СЭБ-1ТМ.04», «Меркурий 234»): внутри названия в написании коды
    # интерфейса не читаются (раздел 218).
    models: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.codes)

    @property
    def spaced(self) -> list[Code]:
        return [c for c in self.codes if _INNER_SEPARATOR.search(c.code.strip())]

    @property
    def plain(self) -> list[Code]:
        return [c for c in self.codes if not _INNER_SEPARATOR.search(c.code.strip())]

    @cached_property
    def unshadowed(self) -> list[Code]:
        """`plain` без кодов-заполнителей с той же буквой отдельным кодом (`Code.shadowed`, раздел 213)."""

        return [c for c in self.plain if not c.shadowed]

    @cached_property
    def unbracketed(self) -> list[Code]:
        """Коды `plain`, где номер после буквы можно написать без скобок или косой черты: «M(n)» ловит «M1»,
        «G(2)» — «G2», «G/n» — «G1». Скобки у тока «5(80)А» и «RF2400/n» не трогаем: перед ними цифра."""

        loose, changed = [], False
        for c in self.plain:
            pattern = _OPTIONAL_NUMBER.sub(r"(?:/\\d+)?", _UNSLASH.sub("/?", _UNBRACKET.sub(_unbracket, c.pattern.pattern)))
            changed = changed or pattern != c.pattern.pattern
            loose.append(replace(c, pattern=re.compile(pattern)) if pattern != c.pattern.pattern else c)
        return loose if changed else []  # нечего ослаблять — запасное чтение ничего не даст

    @cached_property
    def module_digits(self) -> bool:
        """Справочник говорит, что цифра после буквы интерфейса — исполнение модуля («G2 — GSM (цифра — исполнение
        модуля)» у МИР): тогда «Z1» в «GRPZ1F» — ZigBee, а не нерасшифрованная группа (раздел 201)."""

        return any(_MODULE_DIGIT.search(c.meaning) for c in self.codes)

    @cached_property
    def counted(self) -> list[tuple[Code, Code]]:
        """Коды с цифрой после буквы (16.12.2026, раздел 201): у функций — количество («S2T2HQ» у МИР — два
        слаботочных реле, два входа ТС, H, Q), у интерфейса — исполнение модуля, если справочник так и пишет
        (`module_digits`). Пары «код с цифрой — код справочника»: в разбор идёт код справочника."""

        return [
            (replace(c, pattern=re.compile(f"(?:{c.pattern.pattern})[1-9]")), c) for c in self.plain
            if (self.module_digits or not c.interface) and re.fullmatch(r"[A-Z]+", normalize(c.code))
        ]


_MODULE_DIGIT = re.compile(r"цифр\w*\s*[—–-]\s*исполнени\w*\s+модул", re.I)


# «\(\d+\)» или «\(2\)» сразу после буквы в шаблоне кода
# (у «M(n)» номер необязателен — в шаблоне перед скобкой ещё «(?:»)
_UNBRACKET = re.compile(r"(?<=[A-Za-zА-Яа-я])(\(\?:)?\\\((\\d\+|\d+)\\\)")


# «G/\d+» или «G/2» — косая черта перед номером сразу после буквы
_UNSLASH = re.compile(r"(?<=[A-Za-zА-Яа-я])/(?=\\d\+|\d)")
# «F2400/\d+» в конце шаблона: номер модификации модуля поверитель часто не пишет («КАСКАД-11-…-S485-F2400-HKMOQ1V3»,
# 96 тыс. поверок; «МИРТЕК-12-РУ-…-RF433»): «/n» необязателен (раздел 213)
_OPTIONAL_NUMBER = re.compile(r"(?<=\d)/\\d\+$")


def _unbracket(match: re.Match[str]) -> str:
    number = match.group(2)
    return rf"{match.group(1) or ''}(?:\({number}\)|{number})"


_NAME_WORD = re.compile(r"[A-Za-zА-Яа-яЁё]{3,}")


def model_names(notation: str | None) -> frozenset[str]:
    """Буквенные слова обозначения типа — название модели, а не коды.

    Проверка данных 07.12.2026: у «АТОМ 1 R7.849.2.OP.QUVLF PL03» слово «АТОМ» раскладывалось на коды
    A + T + O + M (RS-485, Bluetooth, оптопорт, M-Bus) — интерфейс прибора с PLC выходил «RS, M-Bus,
    Bluetooth» на 337 тыс. поверок. Берутся только слова из одних букв (от трёх): «AD13S», «CE207»,
    «И100» — с цифрами — остаются как были, в них буквы бывают кодами исполнения."""

    names = {normalize(w) for w in _NAME_WORD.findall(notation or "")}
    # «СЕ208» — у поверителей и «CE 208»: отдельная группа «CE» — название, а не коды C + E (картоприёмник и
    # RS-232 у CE208; 14.12.2026, раздел 190). Только слово обозначения «буквы + цифры» («СЕ208», «CE307»), не
    # «AD13S» — в нём последняя буква бывает кодом корпуса.
    words = re.findall(r"(?<!\w)([A-Za-zА-Яа-яЁё]{2,})(\d+)(?!\w)", notation or "")
    names |= {normalize(letters) for letters, _ in words}
    # Слово целиком тоже название (14.12.2026, раздел 191): «CE307 R34.543.OAR2…» раскладывался на C + E + 3 + 0 + 7,
    # и интерфейс выходил «RS-232» по букве «E» названия у всех CE307 — у любого производителя так же.
    names |= {normalize(letters + digits) for letters, digits in words}
    # Обозначение типа из двух букв («СЕ» у 93548-24 — СЕ210/СЕ310) — тоже название: «CE210» раскладывался на
    # C (картоприёмник) + E (Ethernet) — у CE210 выходил «Ethernet» (15.12.2026, раздел 192). Только отдельное слово.
    names |= {normalize(w) for w in re.findall(r"(?<![A-Za-zА-Яа-яЁё0-9])([A-Za-zА-Яа-яЁё]{2})(?![A-Za-zА-Яа-яЁё0-9])",
                                                notation or "")}
    return frozenset(names)


def _model_designations(notation: str | None) -> tuple[str, ...]:
    """Обозначение типа по моделям: «Меркурий 204, Mercury 204» → два названия, как они пишутся в написании."""

    return tuple(dict.fromkeys(normalize(m) for m in (notation or "").split(",") if re.search(r"\w", m)))


def _inside_model_name(found: list[Group], value: str, book: Codebook) -> list[Group]:
    """Код интерфейса внутри названия модели — часть названия (17.12.2026, раздел 218).

    «СЭБ-1ТМ.04» (84811-22) раскладывался на «СЭБ» + «1ТМ» + «04», и «04» находился в справочнике как код модуля
    «04 — Коммуникатор 3G» — написание без исполнения получало GSM. Цифры названия кодами быть могут («234» у Меркурия —
    трёхфазный, корпус для помещения), поэтому снимаются только коды интерфейса и только у групп целиком внутри
    названия, которое стоит отдельным словом («СЭБ-1ТМ.04Т» под «СЭБ-1ТМ.04» не подходит)."""

    spans = []
    for model in book.models:
        pattern = r"\s*".join(re.escape(ch) for ch in model)
        for match in re.finditer(rf"(?<![0-9A-ZА-Я]){pattern}(?![0-9A-ZА-Я])", value):
            spans.append((match.start(), match.end()))
    if not spans:
        return found
    kept = []
    for group in found:
        end = group.start + len(group.text)
        # группа — часть названия, не всё название: «СЭТ-4ТМ.03М» целиком — запись аналитика о модели (RS-485: 2)
        inside = any(a <= group.start and end <= b and end - group.start < b - a for a, b in spans)
        if group.codes and inside and any(c.interface for c in group.codes):
            group = replace(group, codes=tuple(c for c in group.codes if not c.interface))
        kept.append(group)
    return kept


# Отметка протокола обмена в конце обозначения: «SPDS», «SPDs», «SPds*» — СПОДЭС (около 4,8 млн поверок, в основном
# Энергомера). Это слово, а не коды: «CE210 C10.746.B SPDS» давал лишний «PLC» по букве P (раздел 192). Если аналитик
# завела такое слово целиком кодом, читается её запись.
_PROTOCOL_WORDS = frozenset({"SPDS", "SPODES", "DLMS"})


def _protocol_word(token: str, book: Codebook) -> bool:
    word = _TRAILING_MARK.sub("", token)
    if word not in _PROTOCOL_WORDS:
        return False
    exact = _whole(word, book.plain)
    return exact is None or exact.family


def _model_word(token: str, book: Codebook) -> bool:
    """«CE210», «НЕВА103» — слово-название типа с номером модели (раздел 192)."""

    match = re.fullmatch(r"([A-ZА-ЯЁ]{2,})\d+", token)
    return bool(match) and match.group(1) in book.names


# «GSM + mod (PLC+RF)»: встроенные каналы и сменный модуль с его каналами в скобках
# «mod (GSM)» без встроенных каналов — запись сменного модуля («GS04 — mod (GSM)», раздел 192)
_MOD_LABEL = re.compile(r"^(?:(?P<base>[^()]*?)\s*\+\s*)?(?P<mod>mod\s*\([^()]*\))\s*$", re.I)


def _mod_label(value: str) -> str:
    inner = re.search(r"\(([^()]*)\)", value).group(1)
    return "mod (" + "+".join(p.strip() for p in re.split(r"\+|,", inner) if p.strip()) + ")"


# Роль «в начале кода/обозначения» во фрагменте значения (раздел 211)
_LEAD_ROLE = re.compile(r"^\s*(?:в\s+)?начал\w*\s+(?:кода|обозначени\w*|условн\w*)\s*[—–]", re.I)


def codebook(entries: Iterable[tuple[str, str]], notation: str | None = None) -> Codebook:
    book = Codebook(names=model_names(notation), models=_model_designations(notation))
    for code, meaning in entries:
        if re.match(r"^\(\s*все\s+(модификации|исполнения)", code.strip(), re.I):
            found, _ = _channels(meaning)
            book.baseline = tuple(dict.fromkeys(book.baseline + found))
            book.baseline_note = f"{code.strip()} — {meaning.strip()}"
            continue
        if re.search(r"последн", code, re.I) and re.search(r"модул\w*\s+связи", meaning, re.I):
            book.module_group = f"{code.strip()} — {meaning.strip()}"
            continue
        if re.fullmatch(r"\d\s*[–—-]\s*\d", code.strip()) and re.search(r"номер", meaning, re.I) and re.search(r"интерфейс", meaning, re.I):
            book.interface_numbers = f"{code.strip()} — {meaning.strip()}"
            continue
        # «XXX (последняя группа) — дополнительные особенности …, например SPDS» (CE210/CE310): слова из примера — не
        # коды, «SPDS» не раскладывается на S + P (PLC) + D + S (15.12.2026, раздел 192). У записи модуля связи примеры —
        # коды модулей («PL03, GS01»), её это не касается (она разобрана выше).
        if re.search(r"последн", code, re.I) and re.search(r"например", meaning, re.I):
            tail = re.split(r"например", meaning, maxsplit=1, flags=re.I)[1]
            book.names = book.names | {normalize(w) for w in re.findall(r"(?<![A-Za-z0-9])[A-Za-z]{3,}(?![A-Za-z0-9])", tail)}
            continue
        if re.fullmatch(r"[XХ]+\s*/\s*[XХ]+", code.strip()):
            book.module_pair = f"{code.strip()} — {meaning.strip()}"
            continue
        absent = re.match(r"^\(\s*нет\s+символ\w*\s+([A-Za-zА-Яа-я/,\s]+?)\s*\)$", code.strip(), re.I)
        if absent:
            design, _ = _design_of(meaning)
            letters = tuple(normalize(l) for l in re.split(r"[/,\s]+|\s+и\s+", absent.group(1)) if l.strip() and l != "и")
            if design and letters and all(len(l) <= 3 for l in letters):
                book.design_absence.append(DesignAbsence(letters, design, f"{code.strip()} — {meaning.strip()}"))
            continue
        pattern = _pattern(code, meaning)
        if pattern is None:
            continue
        # «MOD/n … (для модификации 1 номер допускается не указывать)» — в написании просто «MOD»
        # (МИРТЕК «…-RF2400/6-MOD-P1-…», 04.12.2026). Только для кодов от трёх букв: одиночная «E» из «E/n»
        # слишком часто оказывается чужой буквой в группе опций.
        bare = re.fullmatch(r"([A-Za-zА-Яа-я]{3,})/n", code.strip())
        if bare and re.search(r"номер\s+допускается\s+не\s+указывать", meaning, re.I):
            pattern = re.compile(re.escape(normalize(bare.group(1))) + r"(?:/\d+)?")
        channels, ambiguous, pure, absence, vague = _parse_meaning(code, meaning)
        extra = ""
        with_module = _MOD_LABEL.match(meaning.strip())
        if with_module:
            channels, ambiguous = _channels(with_module.group("base") or "")
            extra, pure = _mod_label(with_module.group("mod")), True
        design, design_text = _design_of(meaning)
        phase, phase_text = _phase_of(meaning)
        verbatim = ""
        label = meaning.strip()
        if not (channels or ambiguous or extra or absence or design or phase) and len(label) <= 40 \
                and not re.search(r"[;—–:]", label) and _MODULE_CODE.fullmatch(normalize(code.strip())) \
                and len(re.findall(r"[A-Z]", normalize(code.strip()))) >= 2:  # «100A» — ток, не код модуля
            verbatim = label
        roles = tuple(dict.fromkeys(k for k in (_role_key(f) for f in _fragments(meaning)) if k))
        leading = next((f for f in _fragments(meaning) if _LEAD_ROLE.match(f)), "") if channels else ""
        book.codes.append(Code(code.strip(), meaning.strip(), pattern, channels, ambiguous, pure, absence,
                               design, design_text, phase, phase_text, extra, vague, verbatim,
                               roles=roles, design_role=_role_key(design_text) if design else "", leading=leading))
    exact = {normalize(c.code) for c in book.codes if not c.family}
    book.codes = [
        replace(c, shadowed=True) if c.family and _PLACEHOLDER_HEAD.fullmatch(c.code) and
        normalize(_PLACEHOLDER_HEAD.fullmatch(c.code).group(1)) in exact else c
        for c in book.codes
    ]
    # длинные коды раньше: «131RAL» раньше «131», «Z1B» раньше «Z»
    book.codes.sort(key=lambda c: -len(c.pattern.pattern))
    return book


def load_codebooks(conn: Connection, type_ids: list[int] | None = None) -> dict[int, Codebook]:
    sql = ("SELECT e.type_id, e.code, e.meaning, t.notation FROM meter_market_code_entries e "
           "JOIN meter_market_types t ON t.id = e.type_id")
    params: dict = {}
    if type_ids is not None:
        sql += " WHERE e.type_id = ANY(:ids)"
        params["ids"] = list(type_ids)
    grouped: dict[int, list[tuple[str, str]]] = {}
    notations: dict[int, str | None] = {}
    for type_id, code, meaning, notation in conn.execute(text(sql + " ORDER BY e.type_id, e.id"), params):
        grouped.setdefault(type_id, []).append((code, meaning))
        notations[type_id] = notation
    return {type_id: codebook(entries, notations[type_id]) for type_id, entries in grouped.items()}


# ── МИРТЕК: обозначение называет свой тип (04.12.2026) ────────────────────────────────────────
#
# Поверитель кладёт прибор под чужой номер ГРСИ: «МИРТЕК-32-РУ-D37-2-…» и «Миртек-32-РУ-W32» — под
# 61891-15 (МИРТЕК-12-РУ), «МИРТЕК-212-РУ-W9-…» и «МИРТЕК-12-РУ-D17-…» — под 65634-16 (МИРТЕК-32-РУ).
# В справочнике 12-РУ нет корпусов D37/W32/SP31, а в справочнике 32-РУ — W9: исполнение выходило «нет данных»,
# тип ПУ брался у модификации («1ф» у трёхфазного). Замечание аналитика: «D37 — 3-фазный ПУ, исполнение
# DIN-рейка», «W32, SP31 — 3-фазный ПУ». Такие написания расшифровываются по справочнику типа из обозначения,
# тип ПУ — по описанию этого типа (12-РУ и 212-РУ однофазные, 32-РУ и 232-РУ трёхфазные).

MIRTEK_MODELS: dict[str, tuple[str, str]] = {
    "12": ("61891-15", "1ф"),
    "212": ("67662-17", "1ф"),
    "32": ("65634-16", "3ф"),
    "232": ("67661-17", "3ф"),
}
MIRTEK_TYPE_NUMBERS = frozenset(mit for mit, _ in MIRTEK_MODELS.values())
_MIRTEK_MODEL = re.compile(r"(?:MИPTEK|MIRTEK)\W*(212|232|12|32)(?![\d.,])")
_PHASE_WORD = {"1ф": "однофазный", "3ф": "трёхфазный"}


@dataclass(frozen=True)
class NamedType:
    mit_number: str
    model: str  # «МИРТЕК-32-РУ»
    phase: str

    @property
    def phase_note(self) -> str:
        return (f"в обозначении {self.model} — {_PHASE_WORD[self.phase]} прибор (описание типа {self.mit_number}), "
                "хотя поверка под другим номером ГРСИ (аналитик 04.12.2026)")


def named_type(raw: str | None, own_mit_number: str | None) -> NamedType | None:
    """Тип МИРТЕК, названный в обозначении, если он не тот, под которым лежит поверка. Только среди
    типов МИРТЕК: у чужих производителей «МИРТЕК» в написании — модем или опечатка."""

    if not raw or own_mit_number not in MIRTEK_TYPE_NUMBERS:
        return None
    match = _MIRTEK_MODEL.search(raw.upper().translate(_CYR_TO_LAT))
    if not match:
        return None
    mit_number, phase = MIRTEK_MODELS[match.group(1)]
    if mit_number == own_mit_number:
        return None
    return NamedType(mit_number, f"МИРТЕК-{match.group(1)}-РУ", phase)


def type_ids_by_number(conn: Connection, numbers: Iterable[str]) -> dict[str, int]:
    return dict(conn.execute(
        text("SELECT mit_number, id FROM meter_market_types WHERE mit_number = ANY(:m)"), {"m": list(numbers)}
    ).all())


def with_related_types(conn: Connection, type_ids: list[int] | None) -> list[int] | None:
    """Пересчёт типа МИРТЕК затрагивает и написания других типов МИРТЕК: в них бывают обозначения этого."""

    if type_ids is None:
        return None
    mirtek = type_ids_by_number(conn, MIRTEK_TYPE_NUMBERS)
    if set(type_ids) & set(mirtek.values()):
        return sorted(set(type_ids) | set(mirtek.values()))
    return type_ids


@dataclass(frozen=True)
class Group:
    text: str  # группа написания (нормализованная)
    codes: tuple[Code, ...]  # пусто — не расшифрована
    start: int
    fixed: str = ""  # прочитано с поправкой на опечатку поверителя — что поправлено (для пояснения)
    swappable: bool = False  # сменный модуль после «см»/«+» («+см.м2GS04»), раздел 192
    counted: tuple[str, ...] = ()  # коды, прочитанные с цифрой-количеством («S2» в «S2T2HQ»), раздел 201

    @property
    def options(self) -> bool:
        return len(self.codes) > 1


def _rank(found: tuple[Code, ...]) -> tuple[int, int]:
    return len(found), sum(c.family for c in found)


def _segment(token: str, codes: list[Code]) -> tuple[Code, ...] | None:
    """Разложить группу на коды подряд без остатка — с наименьшим числом кодов."""

    if len(token) > 40:
        return None
    best: dict[int, tuple[Code, ...]] = {0: ()}
    for position in range(len(token)):
        if position not in best:
            continue
        for code in codes:
            match = code.pattern.match(token, position)
            if not match or match.end() == position:
                continue
            end = match.end()
            candidate = best[position] + (code,)
            # при равном числе кодов точный код главнее семейства: «G4 — GSM» аналитика в склеенной группе «DOHG4»
            # читается раньше общего «Gn» (14.12.2026, раздел 191) — как у группы целиком (`_whole`)
            if end not in best or _rank(candidate) < _rank(best[end]):
                best[end] = candidate
    return best.get(len(token))


def _fix_typos(token: str) -> list[str]:
    """Те же исправления ввода поверителем, что у таблицы кодов (раздел 122)."""

    token = _COUNT.sub("", token)
    # «исполнение "ХК"» (ЭМИС), «"МИРТЕК-12-РУ…» — кавычки вокруг кода не часть кода (раздел 213)
    token = token.strip('"«»“”„')
    token = re.sub(r"^RF2400(\d)$", r"RF2400/\1", token)
    glued = re.match(r"^(RF\d{3,4}/\d+)(P\d)$", token)
    return list(glued.groups()) if glued else [token] if token else []


_BARE_RADIO = re.compile(r"^\d{3,4}/\d+$")  # «2400/6» — код радиомодуля без «RF»


def _whole(token: str, codes: list[Code]) -> Code | None:
    """Код справочника, совпадающий с группой целиком.

    Точный код главнее семейства (04.12.2026, видео аналитика по МИРТЕК): коды отсортированы по длине
    шаблона, и «RF2400/\\d+» из «RF2400/n» оказывался раньше добавленного вручную «RF2400/6 — Bluetooth» —
    расшифровка аналитика молча не применялась. Код, заведённый без «RF» («2400/6», так его вводят в
    «Расшифровке кодов»), — тот же радиомодуль, что «RF2400/6» в написании."""

    found = [c for c in codes if c.pattern.fullmatch(token)]
    exact = next((c for c in found if not c.family), None)
    if exact:
        return exact
    if token.startswith("RF"):
        bare = next((c for c in codes if not c.family and _BARE_RADIO.match(normalize(c.code))
                     and c.pattern.fullmatch(token[2:])), None)
        if bare:
            return bare
    return found[0] if found else None


def _read(token: str, codes: list[Code]) -> tuple[Code, ...]:
    exact = _whole(token, codes)
    return (exact,) if exact else (_segment(token, codes) or ())


_TRAILING_MARK = re.compile(r"[*'\"`]+$")


def _read_typo(token: str, book: Codebook) -> tuple[tuple[Code, ...], str]:
    """Запасное чтение группы, которую строго разобрать не удалось (08.12.2026, раздел 164).

    Только опечатки, которые не меняют смысла кода: пропущенные скобки или косая черта у номера
    («LM1» вместо «LM(1)», «G1» вместо «G/1») и пометка поверителя в конце («SPDS'», «SPDS*»).
    Замены букв на цифры («O» ↔ «0», «I» ↔ «1») и выброс символов сюда сознательно не входят: прогон по
    базе показал, что они «читают» и правильные написания («CE208» → «CE2O8» раскладывался на буквы) —
    такие случаи ловит очередь расхождений, решает человек. Строгое чтение всегда главнее."""

    stripped = _TRAILING_MARK.sub("", token)
    if stripped and stripped != token:
        codes = _read(stripped, book.plain)
        if codes:
            return codes, f"«{token}» прочитано как «{stripped}» — пометка поверителя в конце кода"
    for candidate in dict.fromkeys((token, stripped)):
        codes = _read(candidate, book.unbracketed) if candidate else ()
        if codes:
            return codes, f"«{token}» — номер без скобок или косой черты, прочитано как {' '.join(c.code for c in codes)}"
    # «0PR1» вместо «OPR1» — ноль вместо буквы O в начале группы букв (15.12.2026, раздел 192: «мод. СЕ208 C4.846.2.0PR1.
    # QUDVFZ BPL03»). Только первый знак и только перед буквой: «CE208», «05» так не читаются.
    if re.match(r"^0[A-Z]", token):
        codes = _read("O" + token[1:], book.plain)
        if codes:
            return codes, f"«{token}» прочитано как «O{token[1:]}» — ноль вместо буквы O"
    return (), ""


_COUNTED = re.compile(r"(?<=[A-Z])[1-9](?=[A-Z])")


def _read_counted(token: str, book: Codebook) -> tuple[tuple[Code, ...], tuple[str, ...]]:
    """«S2T2HQ» — цифра после кода функции — количество (16.12.2026, раздел 201). Группа оставалась нерасшифрованной,
    и у МИР С-07 «…-G2R-S2T2HQ-G-D» исполнение бралось из модификации («DIN-рейка»), хотя S здесь — реле, а не
    «установка на DIN-рейку» в дополнительных функциях: аналитик — шкафное. Строгое чтение всегда главнее.

    Узко, по прогону всех написаний базы: цифра нужна между буквами — в конце группы это номер или опечатка
    («R1», «M7», «D3», «BPLO3» — код модуля BPL03 с буквой O); в группе нет кодов только об интерфейсе — у Энергомеры
    «JPQ2VZ» так появлялся бы канал PLC, которого разбор раньше не давал (решает аналитик кодом «Q2»)."""

    if not _COUNTED.search(token) or not book.counted:
        return (), ()
    original = {id(variant): code for variant, code in book.counted}
    found = _segment(token, book.plain + [variant for variant, _ in book.counted])
    if not found or not any(id(c) in original for c in found):
        return (), ()
    # Исполнение модуля у кода интерфейса («Z1» в «GRPZ1F») — только по слову справочника (`module_digits`). Без него —
    # количество хоть у одного кода не в конце группы («S3T1» — да, «A1R2» — класс A1 и «R2» — нет) и ни одного кода
    # только об интерфейсе.
    module = book.module_digits and any(id(c) in original and c.interface for c in found)
    if not module and (not any(id(c) in original for c in found[:-1]) or any(c.interface and c.pure for c in found)):
        return (), ()
    return tuple(original.get(id(c), c) for c in found), tuple(original[id(c)].code for c in found if id(c) in original)


# Буквы в скобках внутри группы: «OR(GN)S», «OR(GR4G)S» у Ротека («(X) — в скобках — сочетание модулей связи»),
# «OR(-)S» — модуля нет (раздел 213). Скобки с цифрами («5(80)», «M(1)») сюда не входят — это ток и номера.
_LETTER_BRACKETS = re.compile(r"\(([A-Z][A-Z0-9]*)?\)|^\)|\($")


def _read_loose(token: str, book: Codebook) -> tuple[tuple[Code, ...], str]:
    """Последнее запасное чтение (раздел 213): скобки с буквами внутри группы и пара модулей «XX/XX» («G3/R4» у НЕВА СП —
    два модуля, если справочник типа так пишет). Строгое чтение и опечатки — раньше."""

    if "(" in token or ")" in token:
        bare = _LETTER_BRACKETS.sub(lambda m: m.group(1) or "", token)
        if bare and bare != token and "(" not in bare and ")" not in bare:
            codes = _read(bare, book.plain)
            if codes:
                return codes, f"«{token}» прочитано без скобок как «{bare}»"
    if book.module_pair and token.count("/") == 1:
        parts = [_read(part, book.plain) for part in token.split("/")]
        if all(parts):
            return parts[0] + parts[1], ""
    # «PBR.G» — код интерфейса «Gn» без номера (Меркурий 75755-19, раздел 216). Буква оставалась нерасшифрованной, код
    # давал один RS, и окно подтверждения справочника предлагало заменить им «GSM» модификации у 80 тыс. поверок. Теперь
    # это тот же «Gn»: у Меркурия «n — стандарт/технология», без номера стандарт не известен — как и у «G7», канал не
    # решается кодом (`vague`), написание остаётся с интерфейсом модификации. Только вся группа из одних букв, только код
    # интерфейса с номером в конце («Gn», «Ln», «Fn») и только если отдельного кода с этими буквами в справочнике нет.
    if token.isalpha():
        bare = [c for c in book.plain if c.interface and re.fullmatch(rf"{re.escape(token)}n", normalize(c.code.strip()), re.I)]
        if len(bare) == 1:
            return (bare[0],), f"«{token}» без номера — прочитано как {bare[0].code}"
    return (), ""


_NUMBERED = re.compile(r"(.*[A-Z])([1-9])")


def _read_numbered(token: str, book: Codebook) -> tuple[Code, ...]:
    """«ZB2», «RS1» — код интерфейса с номером модификации, если справочник типа такой номер описывает
    («1–9 — номер модификации интерфейса, добавляется к обозначению …», НАРТИС-Р1/Р3). Только коды
    интерфейса: «M2» у тех же типов кодом корпуса не становится."""

    match = _NUMBERED.fullmatch(token) if book.interface_numbers else None
    if not match:
        return ()
    codes = _read(match.group(1), book.plain)
    return codes if codes and all(c.interface for c in codes) else ()


def _name_prefix(token: str, book: Codebook) -> str:
    """Название модели «буквы + цифры» в начале склеенной группы («CE307R34» — «CE307» и «R34»)."""

    for name in sorted(book.names, key=len, reverse=True):
        if len(name) >= 4 and re.search(r"\d", name) and token.startswith(name) and len(token) > len(name):
            return name
    return ""


# Сменный модуль в обозначении (15.12.2026, раздел 192): «CE210 C10.746.B SPDS+см.м2GS04» — «Bluetooth + mod (GSM)»,
# «GB04смPLCRF» — «GSM + mod (PLC+RF)». «см» — сменный модуль, «м2» — его место, дальше код модуля или каналы PLC+RF.
_SWAP = re.compile(r"(?:\+\s*CM\.?|(?<=\d)CM\.?|\+)\s*(?:M\d\s*\.?)?(?P<module>PLC\s*\+?\s*RF|[A-Z]{2}\d{2})")


def _swappable(value: str, masked: str, book: Codebook) -> list[tuple[int, int, Group]]:
    """Сменные модули в написании: (начало, конец, группа с кодом модуля из справочника или без него)."""

    found = []
    for match in _SWAP.finditer(masked):
        start, end = match.span()
        # группа, которую аналитик завела целиком («GB04смPLCRF — GSM + mod (PLC+RF)»), читается её записью
        left = max((m.end() for m in re.finditer(r"[-\s,;.]", masked[:start])), default=0)
        right = next((m.start() + start for m in re.finditer(r"[-\s,;.]|$", masked[start:])), len(masked))
        whole = _whole(masked[left:right].replace(" ", ""), book.plain)
        if whole is not None and not whole.family:
            continue
        module = re.sub(r"\s|\+", "", match.group("module"))
        explicit = "CM" in match.group(0)[: match.start("module") - start]
        if module == "PLCRF":
            found.append((start, end, Group(value[start:end].strip(), (), start, swappable=True)))
            continue
        code = _whole(module, book.plain)
        if code is None and not explicit:
            continue  # «+» без «см» — сменный модуль, только если код модуля есть в справочнике
        found.append((start, end, Group(value[start:end].strip(), (code,) if code else (), start, swappable=True)))
    return found


# Служебные слова написаний из букв, похожих на латинские (раздел 213): «Нет модификации» читалось кодами H + E + T, и у
# Матрицы такое написание получало интерфейс LTE. Коды, набранные кириллицей («ОИБ», «РОИБ» у Пульсара), не трогаем.
_SERVICE_WORDS = frozenset({"НЕТ", "ИСП", "БЕЗ", "ВСЕ"})


def groups(raw: str | None, book: Codebook) -> list[Group]:
    """Группы написания по порядку, каждая — с найденными кодами справочника."""

    value = (raw or "").upper().translate(_CYR_TO_LAT)
    found: list[Group] = []
    taken = [False] * len(value)
    for code in book.spaced:  # строки таблиц исполнений с разделителями внутри
        pattern = re.compile(code.pattern.pattern.replace(r"\ ", r"\s*"))
        for match in pattern.finditer(value):
            if any(taken[match.start():match.end()]):
                continue
            before = value[match.start() - 1] if match.start() else " "
            after = value[match.end()] if match.end() < len(value) else " "
            if before.isalnum() and code.code[0].isalnum() or after.isalnum() and code.code[-1].isalnum():
                continue
            for i in range(match.start(), match.end()):
                taken[i] = True
            found.append(Group(match.group(0), (code,), match.start()))
    masked = "".join(" " if t else ch for ch, t in zip(value, taken))
    for start, end, group in _swappable(value, masked, book):
        found.append(group)
        masked = masked[:start] + " " * (end - start) + masked[end:]
    plain = book.plain
    previous: str | None = None
    original = (raw or "").upper()
    for match in re.finditer(r"[^-\s,;.]+", masked):
        # позиция модуля — после «-» («BSPIO22-G3E»): только там читаются и коды-заполнители `shadowed` (раздел 213)
        plain = book.plain if match.start() > 0 and value[match.start() - 1] in "-/" else book.unshadowed
        if original[match.start():match.end()].strip('"«»“”„') in _SERVICE_WORDS:
            found.append(Group(match.group(0), (), match.start()))  # «Нет модификации» — слово, не коды H + E + T
            previous = match.group(0)
            continue
        for token in _fix_typos(match.group(0)):
            if previous == "RF" and re.fullmatch(r"\d{3,4}(/\d+)?", token):  # «RF-868/1»
                found.pop()
                token = "RF" + token
            glued = (previous or "") + token  # «СЕ 307» — название, разорванное пробелом
            after_name = bool(found) and found[-1].text == previous and not found[-1].codes and previous in book.names
            previous = token
            if token in book.names or (after_name and glued in book.names) or _model_word(token, book) \
                    or _protocol_word(token, book):  # «АТОМ», «CE307» — название, «SPDS» — протокол
                found.append(Group(token, (), match.start()))
                continue
            prefix = _name_prefix(token, book)
            if prefix:  # «CE307R34» — название, склеенное с первым кодом
                found.append(Group(prefix, (), match.start()))
                token = token[len(prefix):]
            codes = _read(token, plain)
            fixed = ""
            if not codes:
                codes = _read_numbered(token, book)
            if not codes:
                codes, fixed = _read_typo(token, book)
            counted: tuple[str, ...] = ()
            if not codes:
                codes, counted = _read_counted(token, book)
            if not codes:
                codes, fixed = _read_loose(token, book)
            found.append(Group(token, codes, match.start(), fixed, counted=counted))
    found.sort(key=lambda g: g.start)
    # Одиночная буква — код, только если перед ней уже есть расшифрованная группа или сразу за ней идёт
    # расшифрованная: «С» в «МИР С-04» — часть названия, а не CAN; «R» в «…-5(10)-R-Q-D» — RS-485;
    # «С» в «НАРТИС-Р1-С-1010-…» — сплит (следом класс точности 1010).
    decoded = [bool(g.codes) and not g.swappable for g in found]
    for index, group in enumerate(found):
        following = index + 1 < len(found) and decoded[index + 1]
        if len(group.text) == 1 and group.codes and not any(decoded[:index]) and not following:
            found[index] = Group(group.text, (), group.start)
    # после правила одиночной буквы: «R» в «МИР С-07 R» держится за соседнюю «С» названия (раздел 218)
    return _inside_model_name(found, value, book)


def decoding(raw: str | None, book: Codebook) -> str:
    """Расшифровка написания для детализации: «код — значение» по порядку групп, без повторов."""

    seen: set[str] = set()
    lines: list[str] = []
    for group in groups(raw, book):
        for code in group.codes:
            if code.code in seen:
                continue
            seen.add(code.code)
            lines.append(f"{code.code} — {code.meaning}")
        if group.fixed and group.codes:
            lines.append(f"(опечатка поверителя: {group.fixed})")
    return "\n".join(lines)


@dataclass(frozen=True)
class InterfaceHit:
    token: str  # как в написании
    code: Code | None  # код справочника; None — канал по отсутствию буквы
    channels: tuple[str, ...]
    ambiguous: bool = False
    note: str = ""
    extra: str = ""  # «mod (PLC+RF)» — дописывается к подписи после « + »
    module: bool = False  # код модуля связи (последняя группа), раздел 190
    review: str = ""  # почему по этому коду решение за аналитиком (сменный модуль без записи, раздел 192)
    label: str = ""  # подпись интерфейса дословно из записи кода модуля («замена брака», раздел 193)
    # код интерфейса вне первой серии (раздел 191): сам в подпись не идёт — на согласование, кроме записей аналитика
    stray: bool = False
    group: str = ""  # группа написания, где найден код («G/5P2» для кода «G/5»)


# Код модуля связи: буквы и цифры, от трёх знаков («GB04», «NB02», «PL03»); «R1», «G» — буквы позиции интерфейса.
_MODULE_CODE = re.compile(r"(?=.*[A-Z])(?=.*\d)[A-Z0-9]{3,}")
# «GB04смPLCRf», «GB04+plcrf», «GB04мPLCRF», «GB04cPLCRF» — код модуля и сменный модуль PLC+RF («см» — сменный
# модуль); аналитик 14.12.2026: «GSM + mod (PLC+RF)».
_SWAPPABLE_PLC_RF = re.compile(r"(?P<code>[A-Z]+\d+)(?:CM|M|C)?PLCRF")
_MARKED_MODULE = re.compile(r"([A-Z]+\d+)['*`\"’]")


def module_hits(all_groups: list[Group], book: Codebook) -> list[InterfaceHit]:
    """Коды модуля связи в написании (14.12.2026, раздел 190) — только если справочник типа описывает такую группу.

    У Энергомеры интерфейс задан и буквами позиции («OGR1» — оптопорт, GSM, радио), и кодом встроенного модуля в
    конце («GB04»). Код модуля точнее: аналитик — «если в наименовании есть GB04, то интерфейс GSM», а буквы давали
    «RF, GSM». Раньше разбор брал первую серию кодов интерфейса и до последней группы не доходил — запись «GB04»
    в «Расшифровке кодов» ничего не меняла. Склеенное «QYUDVFZGB01» тоже читается: код модуля — последний в группе."""

    if not book.module_group:
        return []
    hits: list[InterfaceHit] = []
    for group in all_groups:
        if group.codes:
            code = group.codes[-1]
            if (code.interface or code.verbatim) and (code.pure or code.verbatim or len(group.codes) == 1) \
                    and _MODULE_CODE.fullmatch(normalize(code.code)):
                note = f"{code.code} — {code.meaning} (код модуля связи)"
                hits.append(InterfaceHit(code.code, code, code.channels, code.ambiguous, note, code.extra, True,
                                         label=code.verbatim))
            continue
        # «BPL03'изм.бл», «BRP05'изм.бл» — пометка поверителя сразу после кода модуля (95 тыс. поверок у CE208)
        marked = _MARKED_MODULE.match(group.text)
        if marked:
            codes = _read(marked.group(1), book.plain)
            if len(codes) == 1 and (codes[0].interface or codes[0].verbatim) and _MODULE_CODE.fullmatch(normalize(codes[0].code)):
                code = codes[0]
                note = f"{group.text} — {code.code} ({code.meaning}), дальше пометка поверителя (код модуля связи)"
                hits.append(InterfaceHit(group.text, code, code.channels, code.ambiguous, note, code.extra, True,
                                         label=code.verbatim))
                continue
        swappable = _SWAPPABLE_PLC_RF.fullmatch(re.sub(r"[^A-Z0-9]", "", group.text))
        if swappable:
            codes = _read(swappable.group("code"), book.plain)
            if len(codes) == 1 and codes[0].interface and _MODULE_CODE.fullmatch(normalize(codes[0].code)):
                code = codes[0]
                note = f"{group.text} — {code.code} ({code.meaning}) и сменный модуль PLC+RF"
                hits.append(InterfaceHit(group.text, code, code.channels, code.ambiguous, note,
                                         code.extra or "mod (PLC+RF)", True))
    return hits


def interface_hits(raw: str | None, book: Codebook) -> list[InterfaceHit]:
    """Коды интерфейса написания: первая серия групп с кодами интерфейса + каналы «нет символа …»."""

    every = groups(raw, book)
    all_groups = [g for g in every if not g.swappable]
    swaps = [_swap_hit(g) for g in every if g.swappable]
    modules = module_hits(all_groups, book)
    if modules:
        return modules + swaps
    hits: list[InterfaceHit] = []
    started = finished = False
    lead = lead_group(all_groups)
    for group in all_groups:
        if group.codes and not re.search(r"\w", group.text):
            # «.» у Меркурия — разделитель, записанный в справочнике («до точки — встроенные интерфейсы, после — тип
            # сменного модуля»): не позиция обозначения, серию интерфейсов не обрывает («PBR.L2» — RS и PLC; раздел 211).
            # Знак без записи («/» у МИР между вариантами) обрывает, как раньше.
            continue
        # код с ролью «в начале кода» (R у Меркурия): в первой буквенной группе — не интерфейс, в других — только интерфейс
        at_start = group is lead
        interface_codes = [c for c in group.codes if c.interface and not (c.leading and at_start)]
        is_interface = bool(interface_codes) and (
            any(c.pure or c.leading for c in interface_codes)
            or all(c.interface and not (c.leading and at_start) for c in group.codes)
        )
        if not is_interface:
            finished = finished or started
            continue
        if finished:
            # Коды интерфейса после первой серии раньше молча отбрасывались (14.12.2026, раздел 191): у Матрицы
            # «AD11A.M1.1-FLRs-R» «M1» (версия) читалась как M-Bus, а «Rs» (RS-485) и «L» (PLC) терялись; запись
            # аналитика, стоящая не на «той» позиции, «не срабатывала». Теперь такие коды возвращаются с пометкой:
            # решает `decode_with_codebook` — запись аналитика учитывается, прочее идёт на согласование. Только
            # группа целиком из кодов интерфейса и с кодом от двух знаков — одиночные буквы в хвосте («S», «D»)
            # чаще значат другое.
            # Коды из одних цифр («17» у СЭБ — номер исполнения) и полные обозначения исполнений («СЭТ-4ТМ.03М.01»)
            # сюда не идут: это не буквы интерфейса.
            telling = [c for c in interface_codes if len(normalize(c.code)) >= 2 and re.search(r"[A-Z]", normalize(c.code))
                       and not _INNER_SEPARATOR.search(c.code.strip())]
            if all(c.interface for c in group.codes) and telling:
                for code in interface_codes:
                    token = group.text if len(group.codes) == 1 else code.code
                    note = f"{token} — {code.meaning} (вне позиции интерфейса)"
                    hits.append(InterfaceHit(token, code, code.channels, code.ambiguous, note, code.extra,
                                             stray=True, group=group.text))
            continue
        started = True
        for code in interface_codes:
            token = group.text if len(group.codes) == 1 else code.code
            note = f"{token} — {code.meaning}" + (f" ({group.fixed})" if group.fixed else "")
            hits.append(InterfaceHit(token, code, code.channels, code.ambiguous, note, code.extra, group=group.text))
    # «(все модификации) — RS-485 и Bluetooth» (НАРТИС-Р1/Р3) к написанию больше не добавляется (14.12.2026,
    # раздел 189): аналитик — у «НАРТИС-Р1-С-1010-230-100-ZB» интерфейс «ZigBee», а не «RS, ZigBee, Bluetooth»;
    # интерфейс написания — только то, что закодировано в нём самом (как «н/д всегда» у НАРТИС-И, раздел 122).
    present = {normalize(c.code) for g in all_groups for c in g.codes}
    if any(g.options for g in all_groups):
        for code in book.codes:
            if code.absence and normalize(code.code) not in present:
                hits.append(InterfaceHit(
                    f"нет {code.code}", None, code.absence, False, f"нет символа {code.code} — {code.meaning}"
                ))
    return hits + swaps


def lead_group(all_groups: list[Group]) -> Group | None:
    """Первая группа обозначения с буквенными кодами — «начало кода» (раздел 211). Название («Меркурий», «Mercury»)
    кодами не читается, номер модели «234» — без букв: у «Меркурий 234 ARTM2-03 PBR.L2» начало кода — «ARTM2».

    Только если в группе есть коды не об интерфейсе (A, T, M) и нет кодов только об интерфейсе: в коротких написаниях
    без учёта энергии («Меркурий 234 R.L2», «Меркурий 204 r») первая группа — уже интерфейсы, R там — RS485."""

    first = next((g for g in all_groups if not g.swappable
                  and any(re.search(r"[A-Z]", normalize(c.code)) for c in g.codes)), None)
    if first is None or any(c.interface and c.pure for c in first.codes) or all(c.interface for c in first.codes):
        return None
    return first


def _swap_hit(group: Group) -> InterfaceHit:
    """Сменный модуль → «mod (каналы)» к подписи (раздел 192); канал модуля — из записи справочника."""

    module = re.sub(r"^.*?(?=PLC|[A-Z]{2}\d{2}$)", "", re.sub(r"[^A-Z0-9]", "", group.text))
    if not group.codes:
        if module.startswith("PLC"):
            return InterfaceHit(group.text, None, (), False, f"{group.text} — сменный модуль PLC+RF", "mod (PLC+RF)", group=group.text)
        return InterfaceHit(
            group.text, None, (), False, f"{group.text} — сменный модуль {module}", "mod", group=group.text,
            review=f"сменный модуль «{module}» («{group.text}») не расшифрован — внесите код {module} с каналом в "
                   "«Расшифровку кодов» (например «" + module + " — GSM»)",
        )
    code = group.codes[0]
    extra = code.extra or ("mod (" + "+".join(code.channels) + ")" if code.channels else "mod")
    note = f"{group.text} — сменный модуль: {code.code} — {code.meaning}"
    review = "" if code.channels or code.extra else f"сменный модуль {code.code}: в справочнике канал не назван («{code.meaning}»)"
    return InterfaceHit(group.text, code, (), False, note, extra, group=group.text, review=review)


# ── Исполнение и тип ПУ написания (раздел 145) ───────────────────────────────────────────────

DESIGN_TITLES = {"din": "DIN-рейка", "cabinet": "Шкафное", "split": "Сплит"}


@dataclass(frozen=True)
class Attribute:
    value: str | None  # None — справочник не определил или коды противоречат друг другу
    note: str


def _attribute(found: list[tuple[str, str]], title: str, labels: dict[str, str] | None = None) -> Attribute | None:
    if not found:
        return None
    values = list(dict.fromkeys(value for value, _ in found))
    explained = "; ".join(dict.fromkeys(note for _, note in found))
    if len(values) > 1:
        shown = ", ".join((labels or {}).get(v, v) for v in values)
        return Attribute(None, f"коды справочника противоречат друг другу ({shown}): {explained}")
    return Attribute(values[0], "по справочнику расшифровки кодов: " + explained)


def group_role(group: Group) -> str:
    """Позиция обозначения, в которой стоит группа, — по ролям её кодов (16.12.2026, раздел 201).

    У МИР одна буква значит разное в разных позициях: «S — Функции — слаботочное реле; в дополнительных функциях —
    счётчик внутренней установки на DIN-рейку». Аналитик: «первое встречающееся S — реле, вторая S — DIN-рейка»
    («…-RRZ1B-S2T2LQ-SZ-D»). В «S2T2HQ» T, H, Q — только функции, значит и S здесь функция (реле). Позиция берётся,
    только если её называют коды группы с одной ролью и её допускают все остальные коды; иначе — пусто, код решает
    как раньше («215» у НЕВА — три позиции цифрами подряд, «SZ» у МИР — обе буквы о двух позициях)."""

    anchors = {c.roles[0] for c in group.codes if len(c.roles) == 1}
    if len(anchors) != 1:
        return ""
    role = anchors.pop()
    return role if all(role in c.roles for c in group.codes if c.roles) else ""


def attributes(raw: str | None, book: Codebook) -> tuple[Attribute | None, Attribute | None]:
    """Исполнение и тип ПУ написания по справочнику. Код из серии интерфейсов в исполнение не идёт
    (у МИР `E` — Ethernet в интерфейсах и наружная установка в дополнительных функциях)."""

    all_groups = groups(raw, book)
    interface = {id(h.code) for h in interface_hits(raw, book) if h.code is not None and h.code.interface and not h.stray}
    designs: list[tuple[str, str]] = []
    phases: list[tuple[str, str]] = []
    present: set[str] = set()  # коды написания, кроме стоящих не в той позиции, где задают исполнение
    for group in all_groups:
        role = group_role(group)
        for code in group.codes:
            # Код из серии интерфейсов с несколькими ролями (у МИР «E» — Ethernet и наружная установка) в исполнение
            # не идёт. Кроме «только mod»: ФОБОС M(n) — «счётчик шкафного исполнения с возможностью установки
            # сменного модуля связи» — одной фразой и корпус, и место под модуль (07.12.2026).
            mod_only = code.channels == ("mod",)
            # «S2T2HQ» — S здесь слаботочное реле, DIN-рейка — «S» в доп. функциях; «S1», «S3» — число реле: количество
            # бывает у функций, не у исполнения корпуса. Такая буква не считается и для «(нет символа E/S)».
            elsewhere = bool(code.design) and (
                code.code in group.counted or bool(code.design_role and role and code.design_role != role)
            )
            if not elsewhere:
                present.add(normalize(code.code))
            if code.design and not elsewhere and (mod_only or not (id(code) in interface and len(_fragments(code.meaning)) > 1)):
                designs.append((code.design, f"{code.code} — {code.design_text}" + (f" ({group.fixed})" if group.fixed else "")))
            if code.phase:
                phases.append((code.phase, f"{code.code} — {code.phase_text}"))
    if not designs and book.design_absence and (interface or any(g.options for g in all_groups)):
        first = next((i for i, g in enumerate(all_groups) if g.codes), len(all_groups))
        loose = "".join(g.text for g in all_groups[first:] if not g.codes)
        for rule in book.design_absence:
            if not any(letter in present or letter in loose for letter in rule.letters):
                designs.append((rule.design, rule.note))
    return _attribute(designs, "Исполнение", DESIGN_TITLES), _attribute(phases, "Тип ПУ")


def apply_attributes(conn: Connection, type_ids: list[int] | None = None) -> dict[str, int]:
    """Записать исполнение и тип ПУ написаний по справочнику; без справочника значения снимаются
    (отчёт вернётся к модификации). Повторный запуск ничего не меняет."""

    has_columns = conn.execute(text(
        "SELECT count(*) FROM information_schema.columns WHERE table_name = 'meter_market_variants' AND column_name = 'design_note'"
    )).scalar()
    if not has_columns:  # пересчёт интерфейсов из миграций до 0127 — колонок ещё нет
        return {"design": 0, "phase": 0, "changed": 0}
    where = "TRUE"
    params: dict = {}
    type_ids = with_related_types(conn, type_ids)
    if type_ids is not None:
        where = "v.type_id = ANY(:ids)"
        params["ids"] = list(type_ids)
    rows = conn.execute(
        text(f"SELECT v.id, v.raw, v.type_id, t.mit_number, v.design, v.design_note, v.phase, v.phase_note "
             f"FROM meter_market_variants v JOIN meter_market_types t ON t.id = v.type_id WHERE {where}"),
        params,
    ).mappings().all()
    named = {r["id"]: named_type(r["raw"], r["mit_number"]) for r in rows}
    by_number = type_ids_by_number(conn, {n.mit_number for n in named.values() if n}) if any(named.values()) else {}
    book_type = {
        r["id"]: by_number.get(named[r["id"]].mit_number, r["type_id"]) if named[r["id"]] else r["type_id"]
        for r in rows
    }
    books = load_codebooks(conn, sorted(set(book_type.values()))) if rows else {}
    stats = {"design": 0, "phase": 0, "changed": 0}
    for r in rows:
        book = books.get(book_type[r["id"]])
        design, phase = attributes(r["raw"], book) if book else (None, None)
        other = named[r["id"]]
        if other and (phase is None or phase.value is None):
            phase = Attribute(other.phase, other.phase_note)
        new = (
            design.value if design else None, design.note[:1000] if design else None,
            phase.value if phase else None, phase.note[:1000] if phase else None,
        )
        stats["design"] += new[0] is not None
        stats["phase"] += new[2] is not None
        if new == (r["design"], r["design_note"], r["phase"], r["phase_note"]):
            continue
        conn.execute(
            text("UPDATE meter_market_variants SET design = :d, design_note = :dn, phase = :p, phase_note = :pn "
                 "WHERE id = :v"),
            {"d": new[0], "dn": new[1], "p": new[2], "pn": new[3], "v": r["id"]},
        )
        stats["changed"] += 1
    return stats
