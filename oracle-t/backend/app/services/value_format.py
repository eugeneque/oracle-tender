"""Единый формат показа характеристик приборов учёта в каталоге (замечание тендерного
специалиста 16.12.2026: «в части того, что данные у разных производителей отличаются,
вопросов нет, но нужно прописать единый формат их показа в каталоге продукции»).

Значения приходят из разных источников — сайт производителя, руководство, «Описание типа»,
ручной ввод — и каждый пишет по-своему: «есть», «Есть», «да», «+», «поддерживается»; «от минус
40 до плюс 70 °С», «- 40°С..+ 60°С», «от -40 до +70»; «5 (100)», «5(100) А», «5/100»;
«3х230/400», «3 x 230/400 В», «3*230/400». Для тендерного отдела это одно и то же, но рядом
в карточках выглядело как разные данные.

Модуль приводит значение к одному виду **только для показа**: хранимое значение не меняется
(его правит человек и по нему сверяет матрица соответствия — `compliance_service` разбирает
числа и корпуса из исходной записи). Формат по видам параметров описан в Сова Wiki, статья
«Единый формат характеристик» (`frontend/src/content/wiki/catalog.ts`); правило здесь и текст
там меняются вместе.

`display_value` возвращает `None`, если значения по сути нет («не указано», «нет информации»,
«см. приложение Б») — карточка показывает прочерк, а не такую запись.
"""

from __future__ import annotations

import re

from app.services import characteristic_values

# ——— Нет значения ——————————————————————————————————————————————————————————————————

# Отсылка вместо значения: «см. приложение Б», «указаны на габаритных чертежах», «разные в
# зависимости от модификации», «зависит от модификации».
_REFERENCE_RE = re.compile(
    r"^(?:см\.?\s.+|указаны?\s+на\s+.*чертеж\w*|разн\w+\s+в\s+зависимост\w*\s+от\s+\w+|"
    r"(?:в\s+зависимост\w*|завис\w*)\s+от\s+(?:тип\w*\s+)?(?:корпус\w*|исполнени\w*|модификаци\w*))\.?$",
    re.IGNORECASE,
)


def _no_value(text: str) -> bool:
    return characteristic_values.is_no_data(text) or bool(_REFERENCE_RE.match(text))


# ——— Есть / нет ————————————————————————————————————————————————————————————————————

# Параметры «есть или нет»: интерфейсы, протоколы, датчики, конструктивные признаки. Значение —
# «Есть», «Нет», «В отдельных исполнениях» или «Опционально», уточнение — после тире.
PRESENCE_FIELDS = frozenset(
    {
        "RS-485", "PLC", "RF-канал", "GSM/GPRS/3G/4G", "NB-IoT", "LoRaWAN", "Ethernet",
        "Оптический порт", "Bluetooth", "Wi-Fi", "ZigBee", "Сменный модуль связи",
        "СПОДЭС", "DLMS/COSEM", "Modbus RTU", "IEC 62056", "ГОСТ Р МЭК 62056", "IEC 61107",
        "Неразрушаемый корпус", "Невыпадающие винты клеммной колодки", "Невыпадающие винты крышек",
        "Прозрачная крышка отсека модуля связи", "Собственный корпус модуля связи",
        "Переключение реле без инструмента", "Реле управления нагрузкой", "Автономное питание часов",
        "Внешняя антенна", "Контроль вскрытия", "Датчик ВЧ-поля", "Датчик наклона",
        "Мобильное приложение", "Индикация", "Контроль магнитного поля", "Подсветка дисплея",
        "Часы реального времени", "Импульсный выход", "Контроль тока в нейтрали",
        "Автоматическая самодиагностика", "Управление нагрузкой", "Измерение активной энергии",
        "Измерение реактивной энергии", "Измерение параметров сети", "Контроль качества электроэнергии",
        "Отображение даты и времени", "Протокол Меркурий",
    }
)

YES = "Есть"
NO = "Нет"
PARTIAL = "В отдельных исполнениях"
OPTIONAL = "Опционально"

_YES_RE = re.compile(
    r"^(?:есть|да|имеется|присутствует|поддерживается|поддерживает|поддержка|\+)(?![\w-])\s*[,:;.\-—–]?\s*",
    re.IGNORECASE,
)
_NO_RE = re.compile(r"^(?:нет|отсутствует|не\s+поддерживается|не\s+предусмотрен\w*|-)(?![\w-])\s*[,:;.\-—–]?\s*", re.IGNORECASE)
_PARTIAL_RE = re.compile(
    r"(?:в\s+некоторых|в\s+отдельных)\s+(?:модификаци\w*|исполнени\w*)|для\s+некоторых\s+моделей|"
    r"зависит\s+от\s+(?:модификаци\w*|исполнени\w*)",
    re.IGNORECASE,
)
_OPTIONAL_RE = re.compile(r"\(?\s*(?:опционально|опция|по\s+заказу)\s*\)?|может\s+быть\s+оснащ\w*", re.IGNORECASE)
# Слова, которые сами по себе ничего не уточняют: «есть RF-канал» — это просто «Есть».
_FILLER_WORDS = frozenset(
    {
        "протокол", "протокола", "обмена", "интерфейс", "интерфейса", "проводной", "встроенный",
        "встроенное", "встроенная", "модуль", "модуля", "канал", "радиоканал", "поддержка", "есть",
        "через", "в", "с", "по", "и", "для", "установку", "установки", "наличие",
    }
)


def _field_words(field_name: str) -> set[str]:
    return {word for word in re.split(r"[\s/()\-]+", field_name.lower()) if word}


def _detail(rest: str, field_name: str) -> str:
    """Уточнение после «Есть»: без скобок и знаков в начале, без повтора имени поля
    («есть RF-канал» → ничего), с маленькой буквы (если это не аббревиатура)."""

    text = rest.strip(" ,;:.—–-").strip()
    # Уточнение целиком в скобках — «есть (через встроенный модем)»; скобку внутри («2G (GPRS)») не трогаем.
    if re.fullmatch(r"\([^()]*\)", text):
        text = text[1:-1].strip()
    if not text:
        return ""
    words = [word for word in re.split(r"[\s,;/()\-]+", text.lower()) if word]
    if all(word in _FILLER_WORDS or word in _field_words(field_name) for word in words):
        return ""
    # «RS485», «EIA-485» в поле «RS-485» — то же имя другим написанием.
    if _compact(text) == _compact(field_name):
        return ""
    first = text.split()[0]
    abbreviation = len(first) > 1 and first.isupper()
    if first[:1].isupper() and not (abbreviation or re.search(r"[A-Za-z0-9]", first)):
        text = text[:1].lower() + text[1:]
    return text


def _compact(text: str) -> str:
    return re.sub(r"[^0-9a-zа-яё]", "", text.lower())


def _with_detail(word: str, detail: str) -> str:
    return f"{word} — {detail}" if detail else word


def presence_value(field_name: str, text: str) -> str:
    """«есть (SPDs в обозначении модели)» → «Есть — SPDs в обозначении модели»; «да» → «Есть»;
    «есть в некоторых модификациях» → «В отдельных исполнениях»; «может быть оснащён через
    установку МС» → «Опционально — через установку МС»; описание без «есть» («433 МГц»,
    «скорость обмена 9600 Бод…») — значит есть: «Есть — 433 МГц»."""

    if _PARTIAL_RE.search(text):
        return _with_detail(PARTIAL, _detail(_PARTIAL_RE.sub(" ", _YES_RE.sub("", text)), field_name))
    if _OPTIONAL_RE.search(text):
        rest = _OPTIONAL_RE.sub(" ", _YES_RE.sub("", text))
        return _with_detail(OPTIONAL, _detail(rest, field_name))
    no = _NO_RE.match(text)
    if no:
        return _with_detail(NO, _detail(text[no.end():], field_name))
    yes = _YES_RE.match(text)
    if yes:
        return _with_detail(YES, _detail(text[yes.end():], field_name))
    return _with_detail(YES, _detail(text, field_name))


def _generic_presence(text: str) -> str | None:
    """«есть», «да», «+», «нет» в любом поле — «Есть» / «Нет»; иначе None (значение не про наличие)."""

    if re.fullmatch(r"(?:есть|да|имеется|присутствует|поддерживается|\+)\.?", text, re.IGNORECASE):
        return YES
    if re.fullmatch(r"(?:нет|отсутствует|не\s+поддерживается)\.?", text, re.IGNORECASE):
        return NO
    return None


# ——— Числа и единицы ———————————————————————————————————————————————————————————————

_NUM = r"\d+(?:[.,]\d+)?"
_TIMES = r"\s*[xхXХ×*]\s*"


def _num(text: str) -> str:
    """Десятичная запятая, как в русских документах: «57.7» → «57,7»."""

    return text.replace(".", ",")


def _thousands(number: str) -> str:
    """«350000» → «350 000» (числа от пяти цифр — с пробелами по разрядам)."""

    digits = re.sub(r"\s+", "", number)
    if not digits.isdigit() or len(digits) < 5:
        return digits
    groups = []
    while digits:
        groups.insert(0, digits[-3:])
        digits = digits[:-3]
    return " ".join(groups)


def _pieces(text: str, extra: str = "") -> list[str]:
    """Значение, перечисленное через «;», «,», «или»: на части."""

    return [part.strip() for part in re.split(rf"\s*;\s*|\s*,\s*(?!\d)|\s+или\s+|\s+и\s+{extra}", text) if part.strip()]


def _unique(items: list[str]) -> list[str]:
    seen: list[str] = []
    for item in items:
        if item and item.lower() not in {value.lower() for value in seen}:
            seen.append(item)
    return seen


def _voltage(text: str) -> str:
    """«3х230/400», «3 x 230/400 В», «230 B» → «3×230/400 В», «230 В»; несколько — через «; »."""

    def one(part: str) -> str | None:
        clean = re.sub(r"\s*(?:В|B|V)\.?$", "", part.strip())
        match = re.fullmatch(rf"(?:(3){_TIMES})?({_NUM})(?:\s*/\s*({_NUM}))?", clean)
        if not match:
            return None
        phases, low, high = match.groups()
        body = _num(low) + (f"/{_num(high)}" if high else "")
        return f"{phases}×{body} В" if phases else f"{body} В"

    parts = _pieces(text)
    formatted = [one(part) for part in parts]
    if parts and all(formatted):
        return "; ".join(_unique(formatted))  # type: ignore[arg-type]
    # Запись со словами («3 × 230/400 В для трёхфазных цепей…»): только знак «×» и буква В.
    return re.sub(rf"(\d){_TIMES}(\d)", r"\1×\2", text).replace(" B", " В")


_CURRENT_TOKEN = re.compile(rf"({_NUM})\s*(?:\(\s*({_NUM})\s*\)|/\s*({_NUM}))?\s*(?:А|A)?")


def _rated_current(text: str) -> str:
    """«5 (100)», «5(60) А», «5/80» → «5(100) А», «5(60) А», «5(80) А»: базовый ток и в скобках
    максимальный, как в ГОСТ 31819; несколько исполнений — через «; »."""

    stripped = re.sub(r"\s+или\s+|[;,]", " ", text)
    tokens = list(_CURRENT_TOKEN.finditer(stripped))
    leftover = _CURRENT_TOKEN.sub(" ", stripped).strip()
    if not tokens or leftover:
        return re.sub(rf"({_NUM})\s+\(", r"\1(", text).replace(" A", " А")
    out = []
    for token in tokens:
        base, bracket, slash = token.groups()
        maximum = bracket or slash
        out.append(f"{_num(base)}({_num(maximum)}) А" if maximum else f"{_num(base)} А")
    return "; ".join(_unique(out))


def _maximum_current(text: str) -> str:
    """«60 А, 80 А или 100 А», «60; 80;100 А», «100A» → «60; 80; 100 А», «100 А»."""

    clean = re.sub(r"\s*(?:А|A)\b", " ", text)
    if re.fullmatch(rf"[\s;,/]*(?:{_NUM}(?:[\s;,/]+|\s+или\s+|$))+", clean + " "):
        numbers = _unique([_num(n) for n in re.findall(_NUM, clean)])
        return "; ".join(numbers) + " А"
    return text.replace("A", "А") if re.search(r"\d\s*A\b", text) else text


def _voltage_range(text: str) -> str:
    """«от 0,8·Uном до 1,2·Uном», «от 0,75 U ном до 1,2 U ном» → «От 0,75 Uном до 1,2 Uном»;
    «172…264», «160-265», «161.....264» → «От 172 до 264 В»."""

    relative = re.fullmatch(
        rf"от\s*({_NUM})\s*[·*]?\s*U\s*ном\.?\s*до\s*({_NUM})\s*[·*]?\s*U\s*ном\.?", text, re.IGNORECASE
    )
    if relative:
        return f"от {_num(relative.group(1))} Uном до {_num(relative.group(2))} Uном"
    absolute = re.fullmatch(rf"(?:от\s*)?(\d+)\s*(?:В\s*)?(?:\.{{2,}}|…+|-|–|до)\s*(\d+)\s*(?:В)?", text, re.IGNORECASE)
    if absolute:
        return f"от {absolute.group(1)} до {absolute.group(2)} В"
    return text


def _frequency(text: str) -> str:
    """«50±2,5», «(50±7,5) Гц», «50±2,5 (60±3)» → «50±2,5 Гц», «50±2,5 Гц; 60±3 Гц»."""

    span = re.fullmatch(rf"от\s*({_NUM})\s*до\s*({_NUM})\s*(?:Гц)?", text, re.IGNORECASE)
    if span:
        return f"от {_num(span.group(1))} до {_num(span.group(2))} Гц"
    clean = re.sub(r"Гц|[()]", " ", text, flags=re.IGNORECASE)
    tokens = list(re.finditer(rf"({_NUM})\s*(?:±\s*({_NUM}))?", clean))
    leftover = re.sub(rf"{_NUM}\s*(?:±\s*{_NUM})?|[;,\s]", "", clean)
    if not tokens or leftover:
        return text
    out = [f"{_num(t.group(1))}±{_num(t.group(2))} Гц" if t.group(2) else f"{_num(t.group(1))} Гц" for t in tokens]
    return "; ".join(_unique(out))


def _years(number: str) -> str:
    n = int(number) if number.isdigit() else 0
    if 11 <= n % 100 <= 14:
        return "лет"
    return {1: "год", 2: "года", 3: "года", 4: "года"}.get(n % 10, "лет")


_DURATION_FULL = re.compile(
    r"^(?:не\s+менее\s+|не\s+меньше\s+|более\s+|≥\s*)?(?P<num>\d[\d\s]*(?:[.,]\d+)?)\s*(?P<unit>ч(?:ас\w*)?|лет|год\w*|г)?\.?$",
    re.IGNORECASE,
)


def _duration(text: str, default_unit: str) -> str:
    """«не менее 320 000 часов», «318160 ч», «350 000» → «320 000 ч», «318 160 ч», «350 000 ч»;
    «не менее 30 лет», «32 лет», «30» → «30 лет», «32 года», «30 лет». Число и единица, без
    «не менее» — так характеристику записывают и при извлечении (замечание 19.11.2026)."""

    match = _DURATION_FULL.match(text.strip())
    if not match:
        # По корпусам («30 лет для W111; 32 года для W112…»): единицы и разряды внутри текста.
        text = re.sub(r"(\d)\s*час\w*", r"\1 ч", text)
        return re.sub(r"\d{5,}", lambda m: _thousands(m.group(0)), text)
    number = re.sub(r"\s+", "", match.group("num"))
    unit = (match.group("unit") or default_unit).lower()
    if unit.startswith("ч"):
        return f"{_thousands(number)} ч"
    return f"{number} {_years(number)}"


_TEMP_BOUND = r"(?P<{name}sign>минус|плюс|[−–-]|\+)?\s*(?P<{name}>\d+(?:[.,]\d+)?)\s*(?:°\s*[СC])?"
_TEMP_RANGE = re.compile(
    r"(?:от\s*)?" + _TEMP_BOUND.format(name="low") + r"\s*(?:до|\.{2,}|…|\s)\s*" + _TEMP_BOUND.format(name="high"),
    re.IGNORECASE,
)


def _signed(sign: str | None, number: str, *, lower: bool) -> str:
    number = _num(number)
    if sign and sign.lower() in {"минус", "−", "–", "-"}:
        return f"−{number}"
    if number in {"0", "0,0"}:
        return "0"
    # Верхняя граница без знака — плюс; нижняя без знака — как записано (0 °C, +5 °C).
    if sign or not lower:
        return f"+{number}"
    return number


def _temperature(text: str) -> str:
    """«от минус 40 до плюс 70 °С», «- 40°С..+ 60°С», «от -40 до 55» → «от −40 до +70 °C»; оговорки
    («(измерительный блок)», «для выносного дисплея») остаются при своих диапазонах."""

    def one(match: re.Match) -> str:
        low = _signed(match.group("lowsign"), match.group("low"), lower=True)
        high = _signed(match.group("highsign"), match.group("high"), lower=False)
        return f"от {low} до {high} °C"

    if not re.search(r"\d", text):
        return text
    result = _TEMP_RANGE.sub(one, text)
    result = re.sub(r"(°C)\s*°\s*[СC]", r"\1", result)
    return result


def _protection(text: str) -> str:
    """«IP 54» → «IP54»; «IP51 / IP54 / IP64», «IP51, IP54» → «IP51; IP54; IP64»."""

    text = re.sub(r"\bIP\s+(\d{2})\b", r"IP\1", text, flags=re.IGNORECASE)
    codes = re.findall(r"\bIP\d{2}\b", text, flags=re.IGNORECASE)
    if codes and not re.sub(r"\bIP\d{2}\b|[\s;,/]|или", "", text, flags=re.IGNORECASE):
        return "; ".join(_unique([code.upper() for code in codes]))
    return text


def _accuracy(text: str) -> str:
    """«0,5s/0,5» → «0,5S/0,5»; «1,0» → «1»; «1∕2» → «1/2»; повтор «1/2 ; 1/2» → «1/2»."""

    text = text.replace("∕", "/")
    text = re.sub(r"(\d),0\b", r"\1", text)
    text = re.sub(r"(\d)s\b", r"\1S", text)
    return "; ".join(_unique([part.strip() for part in text.split(";")]))


_DIMENSION_TRIPLE = re.compile(
    rf"({_NUM}(?:\s*±\s*{_NUM})?){_TIMES}({_NUM}){_TIMES}({_NUM})(?:{_TIMES})?\s*(?:мм|mm)?\.?",
    re.IGNORECASE,
)


def _dimensions(text: str) -> str:
    """«100 x 82 x 65 мм», «177 x 282 x 85», «210,5 х 175 х 71,5 x мм» → «100×82×65 мм» и т. д."""

    def one(match: re.Match) -> str:
        first = re.sub(r"\s*±\s*", "±", match.group(1))
        return f"{_num(first)}×{_num(match.group(2))}×{_num(match.group(3))} мм"

    text = _DIMENSION_TRIPLE.sub(one, text)
    # Перечень размеров — через «; », как остальные перечни: «125×110×75 мм, 125×130×75 мм»,
    # «64×171×114 мм (на дин-рейку) 64×183×114 мм (на винты)».
    return re.sub(r"(мм(?:\s*\([^()]*\))?)\s*,?\s+(?=\d[\d,]*(?:±\d+)?×)", r"\1; ", text)


# Способ установки: части значения → «DIN-рейка», «3 винта», «Щиток», «Опора ЛЭП», «Сплит».
_MOUNTING_TOKENS = (
    ("DIN-рейка", re.compile(r"din|дин|тн\s*-?\s*35|рейк\w*", re.IGNORECASE)),
    ("3 винта", re.compile(r"винт\w*|(?:3|три)\s+точк\w*", re.IGNORECASE)),
    ("Щиток", re.compile(r"щит\w*", re.IGNORECASE)),
    ("Опора ЛЭП", re.compile(r"опор\w*(?:\s+лэп)?|лэп|столб\w*", re.IGNORECASE)),
    ("Сплит", re.compile(r"сплит\w*(?:-исполнени\w*)?|split", re.IGNORECASE)),
)
_MOUNTING_FILLER = re.compile(
    r"\b(?:на|для|креплени\w*|монтаж\w*|установк\w*|в|или|и|исполнени\w*|три|3|\(\s*\d+\s+модул\w+\s*\))\b|[()\-—,;:]",
    re.IGNORECASE,
)


def _mounting(text: str) -> str:
    """«на дин-рейку, на винты», «DIN-рейка ; 3 винта», «Крепление на три винта, крепление на
    DIN-рейку» → «DIN-рейка; 3 винта». Часть, в которой остаётся что-то кроме способа установки
    («для наружной установки», «переходная пластина»), — значение показывается как записано."""

    found: list[str] = []
    for part in _pieces(text):
        rest = part
        hits = []
        for label, pattern in _MOUNTING_TOKENS:
            if pattern.search(rest):
                hits.append(label)
                rest = pattern.sub(" ", rest)
        if not hits or _MOUNTING_FILLER.sub(" ", rest).strip():
            return text
        found.extend(hits)
    order = [label for label, _ in _MOUNTING_TOKENS]
    return "; ".join(sorted(_unique(found), key=order.index)) if found else text


_FIELD_RULES = {
    "Номинальное напряжение": _voltage,
    "Номинальный ток": _rated_current,
    "Максимальный ток": _maximum_current,
    "Диапазон рабочих напряжений": _voltage_range,
    "Частота сети": _frequency,
    "Средняя наработка на отказ": lambda text: _duration(text, "ч"),
    "Срок службы": lambda text: _duration(text, "лет"),
    "Межповерочный интервал": lambda text: _duration(text, "лет"),
    "Диапазон рабочих температур": _temperature,
    "Степень защиты": _protection,
    "Класс точности": _accuracy,
    "Габаритные размеры": _dimensions,
    "Тип монтажа": _mounting,
}

# Поля, где значение — название или код, и регистр первой буквы — часть записи («W113»,
# «iPROM», «МИРТЕК-12-РУ»): заглавная не ставится.
_KEEP_CASE_FIELDS = characteristic_values.DESIGNATION_FIELDS | {"Ссылка на каталог", "Артикул"}


def _tidy(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,;.])", r"\1", text)
    return text.rstrip(" ;,")


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:] if text[:1].islower() else text


def display_value(field_name: str, value: str | None) -> str | None:
    """Значение характеристики в едином формате каталога; `None` — значения по сути нет."""

    if value is None:
        return None
    text = _tidy(value)
    if not text or _no_value(text):
        return None
    if re.fullmatch(r"[—–-]+", text):
        # Прочерк в таблице производителя у интерфейса, датчика — «нет»; у числа — значения нет.
        return NO if field_name in PRESENCE_FIELDS else None
    if field_name in PRESENCE_FIELDS:
        return _tidy(presence_value(field_name, text))
    rule = _FIELD_RULES.get(field_name)
    if rule:
        text = _tidy(rule(text))
    else:
        text = _generic_presence(text) or text
    # Повтор одного значения через «;» («230 В; 230 В», «Дисплей (ЖКИ) ; Дисплей (ЖКИ)»).
    text = "; ".join(_unique([part.strip() for part in text.split(";")]))
    if field_name in _KEEP_CASE_FIELDS or text.startswith(("от ", "http")):
        return text
    return _capital(text)
