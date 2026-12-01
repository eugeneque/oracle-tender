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
from dataclasses import dataclass, field
from typing import Iterable

from sqlalchemy import text
from sqlalchemy.engine import Connection

_CYR_TO_LAT = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")
_SEPARATORS = re.compile(r"[-\s,;.]+")
_INNER_SEPARATOR = re.compile(r"[-.\s]")
_COUNT = re.compile(r"^\d+[X×]")  # «2×RS485»

# Каналы в подписи интерфейса — те же, что в таблице кодов (раздел 122).
_CHANNELS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"RS-?485", re.I), "RS"),
    (re.compile(r"RS-?232", re.I), "RS-232"),
    (re.compile(r"(?<![A-Za-z])CAN(?![A-Za-z])"), "CAN"),
    (re.compile(r"NB[- ]?IoT", re.I), "NB-IoT"),
    (re.compile(r"NB[- ]?Fi", re.I), "NB-Fi"),
    (re.compile(r"GSM|GPRS|сотов\w*\s+связ", re.I), "GSM"),
    (re.compile(r"(?<![A-Za-z])LTE(?![A-Za-z])|(?<![\w(])4G(?!\w)"), "LTE"),
    (re.compile(r"LoRa", re.I), "LoRaWAN"),
    (re.compile(r"LPWAN", re.I), "LPWAN"),
    (re.compile(r"ZigBee", re.I), "ZigBee"),
    (re.compile(r"Bluetooth", re.I), "Bluetooth"),
    (re.compile(r"Wi-?Fi", re.I), "Wi-Fi"),
    (re.compile(r"Ethernet", re.I), "Ethernet"),
    (re.compile(r"PLC", re.I), "PLC"),
    (re.compile(r"M-?Bus|М-шин", re.I), "M-Bus"),
    (re.compile(r"(?<![A-Za-z])USB(?![A-Za-z])"), "USB"),
)
_EXPLICIT_RF = re.compile(r"(?<![A-Za-z])RF(?![A-Za-z0-9])")
_RADIO = re.compile(r"433|868|радиоинтерфейс|радиоканал|радиомодем", re.I)
_RADIO_2400 = re.compile(r"2400\s*МГц|2,4\s*ГГц", re.I)
# «в дополнительных функциях — …», «в протоколе обмена — …»: роль кода в другой позиции обозначения.
_ROLE = re.compile(r"^\s*(?:в\s+)?([^—–:]{2,60}?)\s*(?:\([^)]*\))?\s*[—–]\s*(.+)$", re.I | re.S)
_INTERFACE_ROLE = re.compile(r"интерфейс|коммуникацион|модул\w*\s+связи|связ", re.I)
_ABSENCE = re.compile(r"нет\s+символа\s+([A-Za-zА-Яа-я0-9]+)\s*[—–-]\s*([^)]*)", re.I)
_NEGATIVE = re.compile(r"(?<!\w)без\s+\w*", re.I)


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

    @property
    def interface(self) -> bool:
        return bool(self.channels) or self.ambiguous

    @property
    def family(self) -> bool:
        """«G/n», «RF2400/n», «M(n)» — общее правило для любого номера; точный код аналитика главнее."""

        return r"\d+" in self.pattern.pattern


def _parse_meaning(code: str, meaning: str) -> tuple[tuple[str, ...], bool, bool, tuple[str, ...]]:
    absence: tuple[str, ...] = ()
    for letter, tail in _ABSENCE.findall(meaning):
        if normalize(letter) == normalize(code):
            found, _ = _channels(tail)
            absence = found
    body = _ABSENCE.sub("", meaning)
    parts = [p.strip() for p in body.split(";") if p.strip()]
    roles = [(_ROLE.match(p), p) for p in parts]
    labelled = [(m.group(1), m.group(2)) for m, _ in roles if m and len(parts) > 1]
    if len(parts) > 1 and len(labelled) == len(parts):
        interface_parts = [value for role, value in labelled if _INTERFACE_ROLE.search(role)]
        channels: list[str] = []
        ambiguous = False
        for value in interface_parts:
            found, amb = _channels(value)
            channels.extend(found)
            ambiguous = ambiguous or amb
        return tuple(dict.fromkeys(channels)), ambiguous and not channels, False, absence
    if _NEGATIVE.search(body) and not re.search(r"[,:]", body):
        return (), False, False, absence  # «модификация без радиомодема»
    found, ambiguous = _channels(body)
    return found, ambiguous, True, absence


def _pattern(code: str) -> re.Pattern[str] | None:
    raw = code.strip()
    if not raw or raw.startswith("(нет") or raw in {"n", "n×", "nx"} or re.search(r"[а-яё]{3,}", raw):
        return None
    # «M(n)»: без номера — базовая модель («нет символа (n) — базовая модель корпуса» у ФОБОС), номер необязателен
    optional = re.fullmatch(r"(.*[A-Za-zА-Яа-я])\(n\)", raw)
    if optional:
        return re.compile(re.escape(normalize(optional.group(1))) + r"(?:\(\d+\))?")
    # n — номер: «G/n», «(n)», «Vn», «RF433/n»
    marked = re.sub(r"(?<=[/(])n(?=\)|$)|(?<=[A-ZА-Я])n$", "\x00", raw)
    parts = [re.escape(normalize(p)) for p in marked.split("\x00")]
    return re.compile(r"\d+".join(parts))


@dataclass
class Codebook:
    codes: list[Code] = field(default_factory=list)
    # «(все модификации) — во всех модификациях присутствуют RS-485 и Bluetooth» (НАРТИС-Р1/Р3)
    baseline: tuple[str, ...] = ()
    baseline_note: str = ""

    def __bool__(self) -> bool:
        return bool(self.codes)

    @property
    def spaced(self) -> list[Code]:
        return [c for c in self.codes if _INNER_SEPARATOR.search(c.code.strip())]

    @property
    def plain(self) -> list[Code]:
        return [c for c in self.codes if not _INNER_SEPARATOR.search(c.code.strip())]


def codebook(entries: Iterable[tuple[str, str]]) -> Codebook:
    book = Codebook()
    for code, meaning in entries:
        if re.match(r"^\(\s*все\s+(модификации|исполнения)", code.strip(), re.I):
            found, _ = _channels(meaning)
            book.baseline = tuple(dict.fromkeys(book.baseline + found))
            book.baseline_note = f"{code.strip()} — {meaning.strip()}"
            continue
        pattern = _pattern(code)
        if pattern is None:
            continue
        channels, ambiguous, pure, absence = _parse_meaning(code, meaning)
        book.codes.append(Code(code.strip(), meaning.strip(), pattern, channels, ambiguous, pure, absence))
    # длинные коды раньше: «131RAL» раньше «131», «Z1B» раньше «Z»
    book.codes.sort(key=lambda c: -len(c.pattern.pattern))
    return book


def load_codebooks(conn: Connection, type_ids: list[int] | None = None) -> dict[int, Codebook]:
    sql = "SELECT type_id, code, meaning FROM meter_market_code_entries"
    params: dict = {}
    if type_ids is not None:
        sql += " WHERE type_id = ANY(:ids)"
        params["ids"] = list(type_ids)
    grouped: dict[int, list[tuple[str, str]]] = {}
    for type_id, code, meaning in conn.execute(text(sql + " ORDER BY type_id, id"), params):
        grouped.setdefault(type_id, []).append((code, meaning))
    return {type_id: codebook(entries) for type_id, entries in grouped.items()}


@dataclass(frozen=True)
class Group:
    text: str  # группа написания (нормализованная)
    codes: tuple[Code, ...]  # пусто — не расшифрована
    start: int

    @property
    def options(self) -> bool:
        return len(self.codes) > 1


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
            if end not in best or len(candidate) < len(best[end]):
                best[end] = candidate
    return best.get(len(token))


def _fix_typos(token: str) -> list[str]:
    """Те же исправления ввода поверителем, что у таблицы кодов (раздел 122)."""

    token = _COUNT.sub("", token)
    token = re.sub(r"^RF2400(\d)$", r"RF2400/\1", token)
    glued = re.match(r"^(RF\d{3,4}/\d+)(P\d)$", token)
    return list(glued.groups()) if glued else [token] if token else []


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
    plain = book.plain
    previous: str | None = None
    for match in re.finditer(r"[^-\s,;.]+", masked):
        for token in _fix_typos(match.group(0)):
            if previous == "RF" and re.fullmatch(r"\d{3,4}(/\d+)?", token):  # «RF-868/1»
                found.pop()
                token = "RF" + token
            previous = token
            exact = next((c for c in plain if c.pattern.fullmatch(token)), None)
            codes = (exact,) if exact else (_segment(token, plain) or ())
            found.append(Group(token, codes, match.start()))
    found.sort(key=lambda g: g.start)
    # Одиночная буква — код, только если перед ней уже есть расшифрованная группа: «С» в «МИР С-04» — часть
    # названия, а не CAN; «R» в «…-5(10)-R-Q-D» — RS-485.
    for index, group in enumerate(found):
        if len(group.text) == 1 and group.codes and not any(g.codes for g in found[:index]):
            found[index] = Group(group.text, (), group.start)
    return found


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
    return "\n".join(lines)


@dataclass(frozen=True)
class InterfaceHit:
    token: str  # как в написании
    code: Code | None  # код справочника; None — канал по отсутствию буквы
    channels: tuple[str, ...]
    ambiguous: bool = False
    note: str = ""


def interface_hits(raw: str | None, book: Codebook) -> list[InterfaceHit]:
    """Коды интерфейса написания: первая серия групп с кодами интерфейса + каналы «нет символа …»."""

    hits: list[InterfaceHit] = []
    started = False
    all_groups = groups(raw, book)
    for group in all_groups:
        interface_codes = [c for c in group.codes if c.interface]
        is_interface = bool(interface_codes) and (
            any(c.pure for c in interface_codes) or all(c.interface for c in group.codes)
        )
        if not is_interface:
            if started:
                break
            continue
        started = True
        for code in interface_codes:
            token = group.text if len(group.codes) == 1 else code.code
            hits.append(InterfaceHit(token, code, code.channels, code.ambiguous, f"{token} — {code.meaning}"))
    if book.baseline and any(g.codes for g in all_groups):
        hits.append(InterfaceHit("все модификации", None, book.baseline, False, book.baseline_note))
    present = {normalize(c.code) for g in all_groups for c in g.codes}
    if any(g.options for g in all_groups):
        for code in book.codes:
            if code.absence and normalize(code.code) not in present:
                hits.append(InterfaceHit(
                    f"нет {code.code}", None, code.absence, False, f"нет символа {code.code} — {code.meaning}"
                ))
    return hits
