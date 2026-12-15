"""«Рынок ПУ»: интерфейс прибора — по коду интерфейса в самом написании (23.11.2026, раздел 122).

Замечание аналитика (Excel по «Заводу НАРТИС», 3 кв. 2026, тип 86199-22 НАРТИС-И100): интерфейс хранился
только на модификации справочника, а шаблонное сведение кладёт в одну модификацию написания с разными
кодами («НАРТИС-И100-W113-…» с RS485, RF2400/1, G/2 и без интерфейса — всё в «W113» с «RS»). Итог —
у «…-W113-2-A1R1-230-5-80A-S» (интерфейса в написании нет) стояло «RF и RS», у «…-ST-G/5-P1-…» — тоже
«RF и RS», хотя G/5 у НАРТИС — NB-IoT. Её требование: «чтобы интерфейсы сверялись с описанием типа
и руководством по эксплуатации, и спорные моменты выносились бы на согласование».

Решение того же класса, что ПП 890 по написанию (раздел 120):
- у типа — **таблица кодов интерфейсов** (`meter_market_types.interface_codes`, текст по строке на код,
  правит аналитик в карточке типа). Строка `RF2400/1 = ZigBee`; `/n` — любой номер модуля
  (`RF433/n = RF`); точный код главнее семейства. `= ? GSM` — код известен, но канал зависит от
  номера модуля (это знает только РЭ): написание уходит на согласование, «GSM» — предложение Совы.
  `A + B = ? RF, Bluetooth` — сочетание кодов, которое аналитику надо подтвердить. После `#` —
  комментарий; комментарий «из описания типа: …» помечает строку, взятую из описания типа, а не от аналитика:
  её расшифровка, расходящаяся с интерфейсом модификации, тоже идёт на согласование.
- `apply_interface_codes` раскладывает написание на токены и находит коды позиций 9–10 условного
  обозначения («Основной / Дополнительные интерфейсы» описания типа). Нет ни одного кода — «н/д»
  (интерфейс модификации **не** подставляется: ответ пользователя 23.11.2026 «н/д всегда»); код похож на
  интерфейс, но в таблице его нет, — на согласование.
- Отчёт берёт `coalesce(v.interface, m.interface)` (`INTERFACE_SQL`): у спорного написания значение пустое
  до решения аналитика, поэтому в отчёте остаётся интерфейс модификации, а предложение лежит в
  `interface_suggested`. Ручное решение (`interface_source = 'manual'`) правило не перезаписывает.
- Таблица работает только у типов, где она заполнена: у других производителей обозначения устроены
  иначе (НАРТИС-300 «131GAL», НЕВА «G4»), и молча менять им интерфейсы по общему разбору нельзя.
  «Заполнить из описания типа» (`codes_from_description`) — черновик таблицы для любого типа.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.services import meter_market_code_decoder as codes
from app.services import meter_market_ownership as ownership

NO_INTERFACE = "н/д"
ENERGOMERA = "Энергомера"  # производитель с однозначными кодами из замечаний аналитика (раздел 128)
FROM_DESCRIPTION = "из описания типа"  # комментарий строки, взятой из описания типа, а не от аналитика
NOTE_NO_CODE = (
    "в написании нет кода интерфейса (позиции «Основной / Дополнительные интерфейсы» условного обозначения) — "
    "«н/д»; интерфейс модификации не подставляется (замечание аналитика 23.11.2026)"
)
# Порядок каналов в подписи: одно сочетание — одна подпись, иначе срез «Интерфейс» разъедется на «RS, RF»
# и «RF, RS». Неизвестные подписи — в конце по алфавиту.
ORDER = (
    "RS", "RS-232", "CAN", "M-Bus", "USB", "RF", "PLC", "GSM", "NB-IoT", "LTE", "LoRaWAN", "LPWAN", "NB-Fi",
    "ZigBee", "Bluetooth", "Wi-Fi", "Ethernet",
)
_CYR_TO_LAT = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")
_SPLIT = re.compile(r"[-\s,;]+")
_COUNT = re.compile(r"^\d+[X×]")  # «2×RS485» — два интерфейса RS-485
# Похоже на код интерфейса, даже если в таблице его нет («2400/1» без RF, «G1» вместо «G/1»).
_LOOKS_LIKE = re.compile(r"^(RS\d{3}|RF\d{3,4}|RFWF|RFLT|CAN|(G|PL|E)/\d+|\d{3,4}/\d+|G\d)(/\d+)?$")


@dataclass(frozen=True)
class CodeEntry:
    code: str  # «RF2400/1» или семейство «RF433/n»
    label: str | None  # None — подписи нет, только согласование
    review: bool = False
    comment: str = ""

    @property
    def from_description(self) -> bool:
        return self.comment.lower().startswith(FROM_DESCRIPTION)


@dataclass(frozen=True)
class Combo:
    codes: frozenset[str]
    label: str | None
    comment: str = ""


@dataclass
class CodeTable:
    exact: dict[str, CodeEntry] = field(default_factory=dict)
    family: dict[str, CodeEntry] = field(default_factory=dict)  # ключ — «RF433»
    combos: list[Combo] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.exact or self.family)

    def find(self, token: str) -> tuple[str, CodeEntry] | None:
        """Код таблицы для токена: точный, затем семейство «/n», затем без хвоста «/n» («RS485/1» → RS485)."""

        if token in self.exact:
            return token, self.exact[token]
        base, _, number = token.partition("/")
        if number and base in self.family:
            return f"{base}/n", self.family[base]
        if number and base in self.exact:
            return base, self.exact[base]
        parenthesized = re.fullmatch(r"([A-Z0-9]+)\(\d+\)", token)
        if parenthesized:
            key = parenthesized.group(1) + "()"
            if key in self.family:
                return parenthesized.group(1) + "(n)", self.family[key]
        return None


def _normalize_code(value: str) -> str:
    return value.strip().upper().translate(_CYR_TO_LAT).replace(" ", "")


def parse_table(source: str | None) -> CodeTable:
    """Текст таблицы → коды. Строки без «=» и пустые пропускаются (это свободный текст)."""

    table = CodeTable()
    for line in (source or "").splitlines():
        body, _, comment = line.partition("#")
        if "=" not in body:
            continue
        left, _, right = body.partition("=")
        right = right.strip()
        review = right.startswith("?")
        label = right.lstrip("?").strip() or None
        codes = [_normalize_code(c) for c in left.split("+") if c.strip()]
        if not codes:
            continue
        if len(codes) > 1:
            table.combos.append(Combo(frozenset(codes), label, comment.strip()))
            continue
        code = codes[0]
        entry = CodeEntry(code, label, review, comment.strip())
        if code.endswith("/N"):
            table.family[code[:-2]] = entry
        elif code.endswith("(N)"):
            table.family[code[:-3] + "()"] = entry
        else:
            table.exact[code] = entry
    return table


def split_label(label: str | None) -> list[str]:
    """«RS, ZigBee» / «RF и RS» → каналы."""

    if not label:
        return []
    return [p.strip() for p in re.split(r",| и ", label) if p.strip() and p.strip() != NO_INTERFACE]


def join_label(parts: list[str]) -> str:
    unique = list(dict.fromkeys(parts))
    rank = {name: i for i, name in enumerate(ORDER)}
    unique.sort(key=lambda p: (rank.get(p, len(ORDER)), p))
    return ", ".join(unique) if unique else NO_INTERFACE


def same_interface(a: str | None, b: str | None) -> bool:
    return sorted(set(split_label(a))) == sorted(set(split_label(b)))


@dataclass(frozen=True)
class Decision:
    label: str | None  # итог для отчёта; None — на согласовании (отчёт берёт модификацию)
    suggested: str | None
    review: str | None  # почему на согласовании
    note: str
    codes: tuple[str, ...] = ()
    from_description: bool = False
    module: bool = False  # решил код модуля связи из «Расшифровки кодов» (раздел 190)
    book_codes: tuple[str, ...] = ()  # коды справочника, давшие каналы (нормализованные) — чьи они, см. `decide`


_GLUED_PROTOCOL = re.compile(r"^(RF\d{3,4}/\d+)(P\d)$")  # «RF2400/1P1» — пропущен дефис перед протоколом
_COMPACT_RF2400 = re.compile(r"^RF2400(\d)$")  # «RF24003» — пропущена косая: RF2400/3
_BARE_FREQUENCY = re.compile(r"^\d{3,4}(/\d+)?$")


def interface_tokens(raw: str) -> list[str]:
    """Токены обозначения; явные опечатки ввода поверителем исправляются: «RF-868/1» → RF868/1,
    «RF2400/1P1» → RF2400/1 + P1, «RF24003» → RF2400/3, «2×RS485» → RS485. «2400/1» без RF
    не угадывается — на согласование."""

    tokens: list[str] = []
    for token in _SPLIT.split(raw.upper().translate(_CYR_TO_LAT)):
        token = _COUNT.sub("", token)
        if not token:
            continue
        token = _COMPACT_RF2400.sub(r"RF2400/\1", token)
        glued = _GLUED_PROTOCOL.match(token)
        if glued:
            tokens.extend(glued.groups())
            continue
        if tokens and tokens[-1] == "RF" and _BARE_FREQUENCY.match(token):
            tokens[-1] = "RF" + token
            continue
        tokens.append(token)
    return tokens


def _embedded_parenthesized(raw: str, table: CodeTable) -> list[tuple[str, str, CodeEntry]]:
    """Коды вида G(2) внутри склеенного обозначения IQOG(2)LM(1).

    Ищутся только явные скобочные коды из словаря конкретного типа: произвольные буквы внутри
    написания интерфейсами не считаются.
    """

    normalized = raw.upper().translate(_CYR_TO_LAT)
    found: list[tuple[str, str, CodeEntry]] = []
    for code, entry in table.exact.items():
        if "(" in code and code in normalized:
            found.append((code, code, entry))
    for key, entry in table.family.items():
        if not key.endswith("()"):
            continue
        prefix = key[:-2]
        match = re.search(re.escape(prefix) + r"\(\d+\)", normalized)
        if match:
            found.append((match.group(0), prefix + "(n)", entry))
    if "IQO" in normalized:
        for code, entry in table.exact.items():
            if code in {"R", "E", "WI"} and code in normalized:
                found.append((code, code, entry))
    return found


def decode(raw: str | None, table: CodeTable) -> Decision:
    """Интерфейс одного написания по таблице кодов типа."""

    found: list[tuple[str, str, CodeEntry]] = []  # токен, код таблицы, строка
    unknown: list[str] = []
    for token in interface_tokens(raw or ""):
        match = table.find(token)
        if match:
            found.append((token, *match))
        elif _LOOKS_LIKE.match(token):
            unknown.append(token)
    known = {(token, code) for token, code, _ in found}
    found.extend(item for item in _embedded_parenthesized(raw or "", table) if (item[0], item[1]) not in known)
    codes = tuple(dict.fromkeys(t for t, _, _ in found)) + tuple(unknown)
    if not found and not unknown:
        return Decision(NO_INTERFACE, None, None, NOTE_NO_CODE)

    parts: list[str] = []
    explained: list[str] = []
    reviews: list[str] = []
    for token, code, entry in found:
        if entry.label:
            parts.extend(split_label(entry.label))
        explained.append(f"{token} — {entry.label or '?'}" + (f" ({entry.comment})" if entry.comment else ""))
        if entry.review:
            reviews.append(
                f"код {token}: канал зависит от номера модуля, точной расшифровки нет"
                + (f" — {entry.comment}" if entry.comment else "")
            )
    for token in unknown:
        reviews.append(f"код «{token}» не расшифрован в таблице кодов типа")
    matched = {code.upper() for _, code, _ in found}
    for combo in table.combos:
        if combo.codes == matched and not unknown:
            reviews.append(
                f"сочетание {' + '.join(sorted(c.replace('/N', '/n') for c in combo.codes))} ждёт подтверждения аналитика"
                + (f" — {combo.comment}" if combo.comment else "")
            )
            if combo.label:
                parts = split_label(combo.label)
    suggested = join_label(parts) if parts else None
    note = "по коду интерфейса в написании: " + "; ".join(explained) if explained else "в написании код интерфейса без расшифровки"
    from_description = bool(found) and all(entry.from_description for _, _, entry in found)
    if reviews:
        return Decision(None, suggested, "; ".join(reviews), note, codes, from_description)
    return Decision(suggested, suggested, None, note, codes, from_description)


def decode_with_codebook(
    raw: str | None, book: codes.Codebook, table: CodeTable, own_codes: frozenset[str] = frozenset()
) -> Decision | None:
    """Интерфейс написания по справочнику расшифровки кодов (раздел 144) с таблицей аналитика (раздел 122).

    Код в написании ищется в справочнике; точная строка таблицы аналитика («RF2400/1 = ZigBee», «G/5 =
    NB-IoT») главнее общего семейства справочника («RF2400/n — радиоинтерфейс 2400 МГц»), а явный канал
    справочника главнее семейства таблицы. None — справочник кода интерфейса в написании не нашёл (решает
    таблица кодов или модификация, как раньше)."""

    hits = codes.interface_hits(raw, book) if book else []
    # Код вне первой серии (раздел 191): запись аналитика — как обычный код, прочее — на согласование с подсказкой.
    # Код, который знает таблица кодов типа, решает таблица ниже (как раньше) — он не «потерян».
    own_strays = [h for h in hits if h.stray and codes.normalize(h.code.code) in own_codes]
    strays = [h for h in hits if h.stray and h not in own_strays and not (table and table.find(codes.normalize(h.token)))]
    hits = [h for h in hits if not h.stray or h in own_strays]
    if not hits:
        return None
    parts: list[str] = []
    extras = list(dict.fromkeys(hit.extra for hit in hits if hit.extra))
    explained: list[str] = []
    reviews: list[str] = []
    matched_table: set[str] = set()
    used_tokens: set[str] = set()
    for hit in hits:
        token = codes.normalize(hit.token)
        used_tokens.add(token)
        if hit.group:  # «G/5P2»: код «G/5» уже прочитан справочником — таблица ту же группу не читает ещё раз
            used_tokens.add(codes.normalize(hit.group))
        analyst = table.find(token) if table and hit.code is not None else None
        if analyst and (not hit.channels or (analyst[0] == token and hit.code.family)):
            code, entry = analyst
            matched_table.add(code.upper())
            if entry.label:
                parts.extend(split_label(entry.label))
            explained.append(f"{hit.token} — {entry.label or '?'} (таблица кодов" + (f": {entry.comment})" if entry.comment else ")"))
            if entry.review:
                reviews.append(f"код {hit.token}: канал зависит от номера модуля" + (f" — {entry.comment}" if entry.comment else ""))
        elif hit.review:
            explained.append(hit.note)
            reviews.append(hit.review)
        elif hit.label:
            parts.append(hit.label)  # «BPL03 — замена брака»: подпись аналитика как есть (раздел 193)
            explained.append(hit.note)
        elif hit.channels or hit.extra:
            parts.extend(hit.channels)
            explained.append(hit.note)
        else:
            explained.append(hit.note)
            if hit.code is not None and hit.code.vague:
                reviews.append(f"код {hit.token}: {hit.code.vague} — внесите в «Расшифровку кодов» точный код "
                               f"с каналом (например «{hit.token} — GSM»)")
            else:
                reviews.append(f"код {hit.token}: в справочнике расшифровок канал не назван («{hit.code.meaning if hit.code else ''}»)")
    # коды таблицы аналитика и похожие на интерфейс токены вне найденной справочником серии
    for token in interface_tokens(raw or ""):
        if token in used_tokens:
            continue
        match = table.find(token) if table else None
        if match:
            code, entry = match
            matched_table.add(code.upper())
            if entry.label:
                parts.extend(split_label(entry.label))
            explained.append(f"{token} — {entry.label or '?'} (таблица кодов)")
            if entry.review:
                reviews.append(f"код {token}: канал зависит от номера модуля")
        elif _LOOKS_LIKE.match(token) and not any(c.pattern.fullmatch(token) for c in book.codes):
            reviews.append(f"код «{token}» не расшифрован ни в справочнике, ни в таблице кодов типа")
    if strays:
        first = ", ".join(h.token for h in hits if not h.stray)
        reviews.append(
            "в обозначении есть коды интерфейса вне позиции интерфейса: "
            + ", ".join(f"{h.token} ({join_label(list(h.channels)) or '?'})" for h in strays)
            + f" — учтено только «{first}». Если это интерфейс прибора, подтвердите код в «Расшифровке кодов» "
            "(сохраните запись); если нет — уточните значение кода"
        )
        explained.extend(h.note for h in strays)
    for combo in table.combos if table else []:
        if combo.codes == matched_table:
            reviews.append(
                f"сочетание {' + '.join(sorted(c.replace('/N', '/n') for c in combo.codes))} ждёт подтверждения аналитика"
                + (f" — {combo.comment}" if combo.comment else "")
            )
            if combo.label:
                parts = split_label(combo.label)
    if strays:
        parts = parts + [c for h in strays for c in h.channels]  # подсказка — с ними, решает аналитик
    suggested = with_extras(join_label(parts) if parts else None, extras)
    note = "по справочнику расшифровки кодов: " + "; ".join(explained)
    module = any(h.module for h in hits)
    book_codes = tuple(dict.fromkeys(codes.normalize(h.code.code) for h in hits
                                     if h.code is not None and (h.channels or h.label)))
    if reviews:
        return Decision(None, suggested, "; ".join(reviews), note, tuple(h.token for h in hits), module=module, book_codes=book_codes)
    return Decision(suggested or NO_INTERFACE, suggested, None, note, tuple(h.token for h in hits), module=module, book_codes=book_codes)


def with_extras(label: str | None, extras: list[str]) -> str | None:
    """«GSM» + [«mod (PLC+RF)»] → «GSM + mod (PLC+RF)» — так аналитик пишет сменный модуль (раздел 190)."""

    if not extras:
        return label
    return " + ".join([label, *extras] if label and label != NO_INTERFACE else extras)


# ── Черновик таблицы из описания типа ──────────────────────────────────────────────────────

_BLOCK_START = re.compile(
    r"(основной|дополнительн\w*)\s+интерфейс|наличие\s+(?:дополнительных\s+)?интерфейсов(?:\s+связи)?",
    re.IGNORECASE,
)
_BLOCK_END = re.compile(r"поддерживаемые протоколы|дополнительные функции|протокол|модификация\s+N|пределы\s+допускаем", re.IGNORECASE)
_LINE = re.compile(
    r"^\s*(?:\d+\s+)?(?:[–—-]\s*)?(?:модификация\s+)?([A-Z0-9][A-Za-z0-9/()]{0,20}\*{0,2})\s+[–—-]\s+(.+)$",
    re.IGNORECASE,
)
_PAREN_RANGE = re.compile(
    r"([A-Z])\((\d+)\)\s*[–—-]\s*\1\((\d+)\)(?:\s*,\s*\1\((\d+)\))?\s*[–—:-]\s+(.+)$",
    re.IGNORECASE,
)
_DESCRIPTION_LABELS = (
    (re.compile(r"RS-?485", re.I), "RS"),
    (re.compile(r"RS-?232", re.I), "RS-232"),
    (re.compile(r"\bCAN\b"), "CAN"),
    (re.compile(r"NB[- ]?IoT", re.I), "NB-IoT"),
    (re.compile(r"NB[- ]?Fi", re.I), "NB-Fi"),
    (re.compile(r"GSM|GPRS|2G|3G", re.I), "GSM"),
    (re.compile(r"LTE|4G", re.I), "LTE"),
    (re.compile(r"LoRa", re.I), "LoRaWAN"),
    (re.compile(r"ZigBee", re.I), "ZigBee"),
    (re.compile(r"Bluetooth", re.I), "Bluetooth"),
    (re.compile(r"Wi-?Fi", re.I), "Wi-Fi"),
    (re.compile(r"Ethernet", re.I), "Ethernet"),
    (re.compile(r"PLC", re.I), "PLC"),
    (re.compile(r"2400\s*МГц|2,4\s*ГГц", re.I), None),  # ZigBee или Bluetooth — знает только РЭ
    (re.compile(r"(433|868|радиоканал|радиоинтерфейс)", re.I), "RF"),
)


def codes_from_description(description: str | None) -> str:
    """Черновик таблицы кодов из блоков интерфейсов описания типа.

    Помимо позиционных `RS485` и `G/n` понимает оформление «модификация R» и перечисления
    `G(1) – G(5), G(6) – GSM …, NB-IoT соответственно`. Неоднозначный канал по-прежнему
    помечается «?», а исходная формулировка сохраняется комментарием для проверки.
    """

    lines: list[str] = []
    seen: set[str] = set()
    inside = False

    def append(code: str, what: str, forced_label: str | None = None) -> None:
        if re.search(r"оптическ\w*\s+порт|показатели\s+качества|контрол\w*\s+силы(?:\s+\w+)*\s+тока", what, re.I):
            return
        code = _normalize_code(code).replace("/N", "/n").replace("*", "")
        if code in {"I", "Q"} or re.fullmatch(r"\d+\)", code):
            return
        if code in seen:
            return
        seen.add(code)
        label = forced_label or next((lab for pattern, lab in _DESCRIPTION_LABELS if pattern.search(what)), "?")
        if label is None:
            lines.append(f"{code} = ?  # {FROM_DESCRIPTION}: {what}; ZigBee или Bluetooth — по РЭ")
        elif code.endswith(("/n", "(n)")) and label == "GSM":
            lines.append(f"{code} = ? {label}  # {FROM_DESCRIPTION}: {what}; канал зависит от номера модуля")
        else:
            lines.append(f"{code} = {label}  # {FROM_DESCRIPTION}: {what}")

    source_lines = (description or "").splitlines()
    for line_index, line in enumerate(source_lines):
        if _BLOCK_START.search(line):
            inside = True
        elif inside and _BLOCK_END.search(line):
            inside = False
        if not inside:
            continue
        candidate = line.split(":", 1)[-1] if _BLOCK_START.search(line) else line
        candidate = re.sub(r"^\s*(?:\d+\s+)?[–—-]\s*", "", candidate)
        candidate = re.sub(r"^модификация\s+", "", candidate, flags=re.IGNORECASE).strip()
        ranged = _PAREN_RANGE.match(candidate)
        if ranged:
            letter, first, last, extra, what = ranged.groups()
            what = re.split(r",\s*где\b", what)[0].strip()
            if line_index + 1 < len(source_lines) and re.match(r"\s*NB[- ]?IoT\s+соответственно", source_lines[line_index + 1], re.I):
                what += " " + source_lines[line_index + 1].strip()
            numbers = list(range(int(first), int(last) + 1)) + ([int(extra)] if extra else [])
            for number in numbers:
                forced = "GSM" if re.search(r"GSM", what, re.I) else None
                if extra and number == int(extra) and "соответственно" in what and re.search(r"NB[- ]?IoT", what, re.I):
                    forced = "NB-IoT"
                append(f"{letter}({number})", what, forced)
            continue
        match = _LINE.match(candidate)
        if match:
            append(match.group(1), re.split(r",\s*где\b", match.group(2))[0].strip())
    return "\n".join(lines)


# ── Применение к написаниям ────────────────────────────────────────────────────────────────


# Справочник типа проверен: отметка аналитика или его таблица кодов интерфейса (раздел 122 — МИРТЕК, НАРТИС).
CONFIRMED_SQL = "(t.codes_confirmed OR coalesce(trim(t.interface_codes), '') <> '')"


def _without_swappable(label: str | None) -> str | None:
    """«Bluetooth + mod (GSM)» → «Bluetooth»; без сменного модуля — None."""

    if not label or " + " not in label:
        return None
    parts = label.split(" + ")
    base = [p for p in parts if not p.strip().lower().startswith("mod")]
    return " + ".join(base) if base and len(base) < len(parts) else None


def guard_against_modification(d: Decision, mod: str | None, *, confirmed: bool) -> tuple[str | None, str | None]:
    """Итог и причина согласования: расшифровка, расходящаяся с интерфейсом модификации, без подтверждения
    аналитиком модификацию не перекрывает.

    Проверка данных 07.12.2026 (раздел 158): «Расшифровку кодов» заполняли массово по описаниям типа
    (раздел 142), а 01.12 она стала источником интерфейса у всех (раздел 144) — сверялась тогда только с
    НАРТИС. У 25 производителей код молча перекрывал модификацию на ~12,7 млн поверок, и местами неверно:
    «PL03» у АТОМ → «RS, M-Bus, Bluetooth», «G — GSM/…/LTE/NB-IoT» у i-prom → все три канала, «L1» (LoRa) у
    НЕВА не расшифрован → «RS». Пока справочник типа не отмечен проверенным (`codes_confirmed`), такое
    обозначение уходит «На согласование» с подсказкой, а в отчёте остаётся модификация — как до 01.12.
    Совпадение с модификацией, модификация без интерфейса — код применяется сразу. Расшифровка по описанию
    типа (таблица кодов) расходиться с модификацией не может и у проверенного справочника."""

    from app.services.meter_market_normalize import canonical_interface

    label, review = d.label, d.review
    mod = canonical_interface(mod) if mod else mod
    # «Bluetooth + mod (GSM)» против модификации «Bluetooth»: сменный модуль записан только в обозначении — встроенные
    # каналы совпали, расхождения нет (15.12.2026, раздел 192, «CE210 C10.746.B SPDS+см.м2GS04»)
    built_in = _without_swappable(label)
    if label is None or label == NO_INTERFACE or not mod or mod == NO_INTERFACE or same_interface(label, mod) \
            or (built_in and same_interface(built_in, _without_swappable(mod) or mod)):
        return label, review
    if d.from_description:
        return None, f"расшифровка по описанию типа («{d.suggested}») расходится с модификацией («{mod}»)"
    if not confirmed:
        return None, (
            f"по коду в обозначении «{d.suggested}», у модификации «{mod}» — «Расшифровка кодов» типа ещё не "
            "проверена аналитиком, поэтому модификация не перекрывается"
        )
    return label, review


@dataclass(frozen=True)
class Verdict:
    label: str | None
    review: str | None
    decision: Decision


def decide(
    raw: str | None,
    book: codes.Codebook | None,
    table: CodeTable,
    mod_interface: str | None,
    *,
    confirmed: bool,
    own_codes: frozenset[str] = frozenset(),
    energomera: bool = False,
) -> Verdict | None:
    """Интерфейс написания по коду — одно правило для пересчёта, полного опроса и проверки данных.

    Порядок (14.12.2026, раздел 190): «Расшифровка кодов» → таблица кодов типа → однозначные коды Энергомеры из
    замечаний аналитика (раздел 128) — только если справочник не знает код модуля связи в написании. Раньше правило
    Энергомеры шло после справочника и перекрывало его целиком: «GB04», внесённый аналитиком как «GSM», всё равно
    давал «Bluetooth, GSM», а где правило молчало, оно стирало интерфейс по справочнику («BPL03» — в отчёте
    оставалось «замена брака» из модификации).

    Расхождение с модификацией без проверки справочника идёт на согласование (раздел 158), кроме кодов, которые
    аналитик внесла или поправила сама (`own_codes`, по журналу правок), и кодов модуля связи — их в описаниях
    типа нет, это всегда её записи: «внесла GB04 в расшифровку — она почему-то не сработала»."""

    d = decode_with_codebook(raw, book, table, own_codes) if book else None
    if d is None and table:
        d = decode(raw, table)
    if energomera and not (d and d.module):
        rule = energomera_interface(raw)
        if rule:
            label, note = rule
            return Verdict(label, None, Decision(label, label, None, f"правило Энергомеры: {note}"))
    if d is None:
        return None
    trusted = confirmed or d.module or (bool(d.book_codes) and set(d.book_codes) <= own_codes)
    label, review = guard_against_modification(d, mod_interface, confirmed=trusted)
    return Verdict(label, review, d)


def apply_interface_codes(conn: Connection, type_ids: list[int] | None = None) -> dict[str, int]:
    """Выставить интерфейс написаний по справочнику расшифровки кодов (раздел 144) и таблице кодов типа.
    Ручное решение не трогается. Где справочник кода интерфейса не нашёл, решает таблица кодов; у типа без
    таблицы значения правила снимаются (отчёт вернётся к модификации). Повторный запуск ничего не меняет."""

    where = "v.excluded_reason IS NULL AND v.interface_source IS DISTINCT FROM 'manual'"
    params: dict = {"energomera": ENERGOMERA}
    type_ids = codes.with_related_types(conn, type_ids)
    if type_ids is not None:
        where += " AND v.type_id = ANY(:ids)"
        params["ids"] = list(type_ids)
    rows = conn.execute(
        text(
            "SELECT v.id, v.raw, v.type_id, t.mit_number, t.interface_codes, m.interface AS mod_interface, v.interface, v.interface_source, "
            "v.interface_note, v.interface_review, v.interface_suggested, f.name = :energomera AS energomera FROM meter_market_variants v "
            "JOIN meter_market_types t ON t.id = v.type_id LEFT JOIN meter_market_modifications m ON m.id = v.modification_id "
            "LEFT JOIN meter_market_manufacturers f ON f.id = t.manufacturer_id "
            f"WHERE {where}"
        ),
        params,
    ).mappings().all()
    # Обозначение другого типа МИРТЕК (32-РУ под ГРСИ 12-РУ и т. п.) — по справочнику и таблице своего типа
    # (04.12.2026, см. `codes.named_type`).
    named = {r["id"]: codes.named_type(r["raw"], r["mit_number"]) for r in rows}
    by_number = codes.type_ids_by_number(conn, {n.mit_number for n in named.values() if n}) if any(named.values()) else {}
    decode_type = {
        r["id"]: by_number.get(named[r["id"]].mit_number, r["type_id"]) if named[r["id"]] else r["type_id"]
        for r in rows
    }
    tables: dict[int, CodeTable] = {r["type_id"]: parse_table(r["interface_codes"]) for r in rows}
    missing = sorted(set(decode_type.values()) - set(tables))
    if missing:
        for type_id, source in conn.execute(
            text("SELECT id, interface_codes FROM meter_market_types WHERE id = ANY(:ids)"), {"ids": missing}
        ):
            tables[type_id] = parse_table(source)
    books = codes.load_codebooks(conn, sorted(set(decode_type.values()))) if rows else {}
    confirmed = dict(conn.execute(
        text(f"SELECT id, {CONFIRMED_SQL} FROM meter_market_types t WHERE id = ANY(:ids)"), {"ids": sorted(set(decode_type.values()))}
    ).all()) if rows else {}
    now = datetime.now(timezone.utc)
    stats = {"set": 0, "review": 0, "cleared": 0}
    # Интерфейс, который пользователь принял или подтвердил (пометка осталась «ИИ»/«по коду»), пересчёт не трогает
    # (раздел 165): ручная пометка отсекается уже в запросе, здесь — решения из журнала правок.
    marks = ownership.touched(conn, sorted({r["type_id"] for r in rows})) if rows else ownership.Touched()
    own = ownership.own_code_entries(conn, sorted(set(decode_type.values()))) if rows else {}
    for r in rows:
        if marks.variant(r["id"], "interface"):
            continue
        type_id = decode_type[r["id"]]
        verdict = decide(
            r["raw"], books.get(type_id), tables.get(type_id) or CodeTable(), r["mod_interface"],
            confirmed=confirmed.get(type_id, False), own_codes=own.get(type_id, frozenset()), energomera=bool(r["energomera"]),
        )
        if verdict is None:
            if r["interface_source"] == "rule" or r["interface_review"]:
                conn.execute(
                    text("UPDATE meter_market_variants SET interface = NULL, interface_source = NULL, interface_note = NULL, "
                         "interface_review = NULL, interface_suggested = NULL, interface_at = NULL WHERE id = :v"),
                    {"v": r["id"]},
                )
                stats["cleared"] += 1
            continue
        label, review, d = verdict.label, verdict.review, verdict.decision
        new = (label, "rule", d.note[:1000], review, d.suggested)
        old = (r["interface"], r["interface_source"], r["interface_note"], r["interface_review"], r["interface_suggested"])
        if new == old:
            continue
        conn.execute(
            text("UPDATE meter_market_variants SET interface = :i, interface_source = 'rule', interface_note = :n, "
                 "interface_review = :r, interface_suggested = :s, interface_at = :at WHERE id = :v"),
            {"i": label, "n": new[2], "r": review, "s": d.suggested, "at": now, "v": r["id"]},
        )
        stats["review" if review else "set"] += 1
    # исполнение и тип ПУ по тому же справочнику (раздел 145) — тем же пересчётом, при тех же поводах
    codes.apply_attributes(conn, type_ids)
    return stats


# ── Таблица каналов НАРТИС от аналитика (23.11.2026) ───────────────────────────────────────

NARTIS_INTERFACE_CODES = """\
RS485 = RS  # аналитик 23.11.2026
RS232 = RS-232
CAN = CAN
RF433/n = RF  # аналитик 23.11.2026; описание типа: радиоинтерфейс 433 МГц
RF868/n = RF  # аналитик 23.11.2026; описание типа: радиоинтерфейс 868 МГц
RF2400/1 = ZigBee  # аналитик 23.11.2026; описание типа: радиоинтерфейс 2400 МГц
RF2400/2 = Bluetooth  # аналитик 23.11.2026; описание типа: радиоинтерфейс 2400 МГц
RF2400 = ZigBee  # без номера модуля — ZigBee (решение 23.11.2026)
RF2400/n = ?  # другой номер модуля 2400 МГц: ZigBee или Bluetooth — по РЭ
G/5 = NB-IoT  # аналитик 23.11.2026; в описании типа G/n — GSM/GPRS
G/n = GSM  # остальные модули G/n — GSM, как в описании типа (решение 23.11.2026); G/5 — NB-IoT строкой выше
PL/n = PLC
E/n = Ethernet
RFWF = Wi-Fi
RFLT = LTE
RF433/n + RF2400/2 = ? RF, Bluetooth  # в таблице аналитика «RF433 и RF2400/2 → ZigBee, Bluetooth»; по остальным строкам RF433 — RF: уточнить
"""
NARTIS_TYPES = ("86199-22", "86200-22")  # НАРТИС-И100, НАРТИС-И300: одна структура обозначения
NARTIS_CODE_NOTES = (
    "Каналы НАРТИС (аналитик 23.11.2026): RS485 — RS; RF433/n и RF868/n — RF; RF2400/1 и RF2400 без номера — ZigBee; RF2400/2 — Bluetooth; "
    "G/5 — NB-IoT, остальные G/n — GSM. Нет кода интерфейса в написании — «н/д»."
)


NARTIS_GSM_OLD_LINE = 'G/n = ? GSM  # в описании типа GSM/GPRS, но канал зависит от модуля (G/5 — NB-IoT)\n'
NARTIS_GSM_LINE = 'G/n = GSM  # остальные модули G/n — GSM, как в описании типа (решение 23.11.2026); G/5 — NB-IoT строкой выше\n'


def apply_nartis_gsm(conn: Connection) -> int:
    """G/n у НАРТИС — GSM (решение 23.11.2026, раздел 122): в таблицах, заведённых миграцией 0114, строка
    «G/n = ? GSM» заменяется на «G/n = GSM», написания типов пересчитываются. Правки таблицы аналитиком
    (строка уже другая) не трогаются."""

    rows = conn.execute(
        text("SELECT id, interface_codes FROM meter_market_types WHERE mit_number = ANY(:m) AND interface_codes LIKE :l"),
        {"m": list(NARTIS_TYPES), "l": "%" + NARTIS_GSM_OLD_LINE.strip() + "%"},
    ).all()
    for type_id, codes in rows:
        conn.execute(
            text("UPDATE meter_market_types SET interface_codes = :c WHERE id = :t"),
            {"c": codes.replace(NARTIS_GSM_OLD_LINE.strip(), NARTIS_GSM_LINE.strip()), "t": type_id},
        )
    if rows:
        apply_interface_codes(conn, [r[0] for r in rows])
    return len(rows)


NARTIS_RF2400_LINE = 'RF2400 = ZigBee  # без номера модуля — ZigBee (решение 23.11.2026)\n'


def apply_nartis_rf2400(conn: Connection) -> int:
    """«RF2400» без номера модуля у НАРТИС — ZigBee (решение 23.11.2026, раздел 122): строка дописывается в таблицы,
    где кода «RF2400» ещё нет (аналитик мог решить иначе — тогда не трогаем); написания типов пересчитываются."""

    rows = conn.execute(
        text("SELECT id, interface_codes FROM meter_market_types WHERE mit_number = ANY(:m) AND interface_codes IS NOT NULL"),
        {"m": list(NARTIS_TYPES)},
    ).all()
    changed = [type_id for type_id, codes in rows if "RF2400" not in parse_table(codes).exact]
    for type_id, codes in rows:
        if type_id in changed:
            conn.execute(
                text("UPDATE meter_market_types SET interface_codes = :c WHERE id = :t"),
                {"c": codes.rstrip("\n") + "\n" + NARTIS_RF2400_LINE, "t": type_id},
            )
    if changed:
        apply_interface_codes(conn, changed)
    return len(changed)


def apply_nartis_codes(conn: Connection) -> int:
    """Таблица каналов аналитика — типам НАРТИС-И100/И300, если у них таблицы ещё нет; её слова — в «Расшифровку кодов»."""

    rows = conn.execute(
        text("SELECT id, interface_codes, code_notes FROM meter_market_types WHERE mit_number = ANY(:m)"),
        {"m": list(NARTIS_TYPES)},
    ).mappings().all()
    changed = []
    for r in rows:
        if r["interface_codes"]:
            continue
        notes = r["code_notes"] or ""
        if NARTIS_CODE_NOTES not in notes:
            notes = (notes + "\n" + NARTIS_CODE_NOTES).strip()
        conn.execute(
            text("UPDATE meter_market_types SET interface_codes = :c, code_notes = :n WHERE id = :t"),
            {"c": NARTIS_INTERFACE_CODES, "n": notes, "t": r["id"]},
        )
        changed.append(r["id"])
    if changed:
        apply_interface_codes(conn, changed)
    return len(changed)


# ── Таблица каналов МИРТЕК (24.11.2026, 04.12.2026) ─────────────────────────────────────────────

MIRTEK_INTERFACE_CODES = """\
RS485 = RS  # описание типа 61891-15
RS232 = RS-232
CAN = CAN
RF433 = RF
RF433/n = RF  # описание типа: радиоинтерфейс 433 МГц
RF868 = RF
RF868/n = RF  # описание типа: радиоинтерфейс 868 МГц
RF2400 = RF  # сайт МИРТЕК: радиоканал 2400 МГц, не ZigBee/Bluetooth (правка аналитика 24.11.2026)
RF2400/2 = ZigBee  # аналитик 04.12.2026
RF2400/3 = ZigBee  # аналитик 04.12.2026
RF2400/6 = Bluetooth  # аналитик 04.12.2026
RF2400/n = RF
G/1 = GSM
G1 = GSM  # опечатка без косой
G/2 = GSM
G2 = GSM
G/5 = NB-IoT  # комбинированный GSM/GPRS + NB-IoT; у W9 — NB-IoT (правка аналитика 24.11.2026)
G5 = NB-IoT
G/5.1 = NB-IoT
G/n = GSM  # остальные модули G/n — GSM/GPRS по описанию типа
MOD = mod
MOD/n = mod
PF/n = PLC
PO/n = PLC
PL/n = PLC
E/n = Ethernet
RFWF = Wi-Fi
RFWF/n = Wi-Fi
RFLT = LTE
RFLT/n = LTE
"""
# Все типы МИРТЕК (04.12.2026): у МИРТЕК-32-РУ таблицы не было, и написание без кода интерфейса
# («исп. МИРТЕК-32-РУ-W32-A1R1-230-5-100A», «Миртек-32-РУ-D37-A1.R1») брало интерфейс модификации —
# «NB-IoT и RS», «RS, mod». Аналитик: «без указания интерфейса … должно быть н/д, додумывает».
MIRTEK_TYPES = ("61891-15", "65634-16", "67662-17", "67661-17")  # МИРТЕК-12-РУ, 32-РУ, 212-РУ, 232-РУ
MIRTEK_CODE_NOTES = (
    "Каналы МИРТЕК (аналитик 24.11.2026, 04.12.2026): RS485 — RS; RF433/RF868 — RF; RF2400/2 и RF2400/3 — ZigBee, "
    "RF2400/6 — Bluetooth, другие RF2400 — RF; G/1 и G/2 — GSM; G/5 и G/5.1 — NB-IoT; MOD — mod. "
    "Нет кода интерфейса в написании — «н/д»."
)


def apply_mirtek_codes(conn: Connection) -> int:
    """Таблица каналов МИРТЕК-12-РУ, если у типа её ещё нет; написания пересчитываются."""

    rows = conn.execute(
        text("SELECT id, interface_codes, code_notes FROM meter_market_types WHERE mit_number = ANY(:m)"),
        {"m": list(MIRTEK_TYPES)},
    ).mappings().all()
    changed = []
    for r in rows:
        if r["interface_codes"]:
            continue
        notes = r["code_notes"] or ""
        if MIRTEK_CODE_NOTES not in notes:
            notes = (notes + "\n" + MIRTEK_CODE_NOTES).strip()
        conn.execute(
            text("UPDATE meter_market_types SET interface_codes = :c, code_notes = :n WHERE id = :t"),
            {"c": MIRTEK_INTERFACE_CODES, "n": notes, "t": r["id"]},
        )
        changed.append(r["id"])
    if changed:
        apply_interface_codes(conn, changed)
    return len(changed)


# Расшифровки аналитика 04.12.2026 в «Расшифровку кодов» всех типов МИРТЕК: точный код справочника главнее
# семейства «RF2400/n — радиоинтерфейс 2400 МГц» и «G/n — GSM/GPRS» (раздел 154). Код — без «RF», как его
# заводит аналитик («2400/6»): в написании встречается и «RF433/1-2400/2», и «RF433/1-RF2400/2».
MIRTEK_ANALYST_CODES = (
    ("2400/2", "Основной интерфейс / Дополнительные интерфейсы: радиоинтерфейс ZigBee 2400 МГц (аналитик 04.12.2026)"),
    ("2400/3", "Основной интерфейс / Дополнительные интерфейсы: радиоинтерфейс ZigBee 2400 МГц (аналитик 04.12.2026)"),
    ("2400/6", "Основной интерфейс / Дополнительные интерфейсы: радиоинтерфейс Bluetooth 2400 МГц (аналитик 04.12.2026)"),
    ("G/5", "Основной интерфейс / Дополнительные интерфейсы: радиоинтерфейс NB-IoT (аналитик 04.12.2026)"),
)
MIRTEK_TABLE_ADDITIONS = (
    "RF2400/2 = ZigBee  # аналитик 04.12.2026",
    "RF2400/3 = ZigBee  # аналитик 04.12.2026",
    "RF2400/6 = Bluetooth  # аналитик 04.12.2026",
)


def apply_mirtek_analyst_codes(conn: Connection) -> int:
    """Коды аналитика 04.12.2026 у всех типов МИРТЕК: в справочник расшифровки — если такого кода ещё нет
    (своя расшифровка аналитика главнее), в уже заполненную таблицу кодов — недостающие строки.
    Написания пересчитываются; повторный запуск ничего не меняет."""

    rows = conn.execute(
        text("SELECT id, interface_codes FROM meter_market_types WHERE mit_number = ANY(:m)"),
        {"m": list(MIRTEK_TYPES)},
    ).mappings().all()
    changed = 0
    for r in rows:
        for code, meaning in MIRTEK_ANALYST_CODES:
            changed += conn.execute(
                text("INSERT INTO meter_market_code_entries (type_id, code, meaning) VALUES (:t, :c, :m) "
                     "ON CONFLICT (type_id, code) DO NOTHING"),
                {"t": r["id"], "c": code, "m": meaning},
            ).rowcount or 0
        table = r["interface_codes"]
        if table:
            have = parse_table(table)
            extra = [line for line in MIRTEK_TABLE_ADDITIONS if _normalize_code(line.split("=")[0]) not in have.exact]
            if extra:
                conn.execute(
                    text("UPDATE meter_market_types SET interface_codes = :c WHERE id = :t"),
                    {"c": table.rstrip("\n") + "\n" + "\n".join(extra) + "\n", "t": r["id"]},
                )
                changed += len(extra)
    if changed and rows:
        apply_interface_codes(conn, [r["id"] for r in rows])
    return changed


# ── ЭНЕРГОМЕРА: коды каналов в написании (26.11.2026) ────────────────────────────────────


def energomera_interface(raw: str | None) -> tuple[str, str] | None:
    """Однозначные каналы Энергомеры из замечаний аналитика; прочие написания не меняем.

    Коды нередко склеены (`GB04cмPLCRf`), поэтому общий разбор токенов здесь не подходит.
    """

    if not raw:
        return None
    normalized = raw.upper().translate(_CYR_TO_LAT)
    compact = re.sub(r"[^A-Z0-9]+", "", normalized)
    # GB04 — GSM, без Bluetooth (аналитик 14.12.2026; 26.11 было «Bluetooth, GSM»). Запасное: запись «GB04»
    # в «Расшифровке кодов» главнее (`decide`).
    if "GB04" in compact:
        if "PLCRF" in compact:
            return "GSM + mod (PLC+RF)", "GB04 + PLCRF — GSM и сменный модуль PLC+RF"
        return "GSM", "GB04 — GSM"
    if "LG14" in compact:
        return "GSM, LoRaWAN", "LG14 — GSM и LoRaWAN"
    nb02 = next((code for code in ("NBO2", "NB02") if code in compact), None)
    if nb02:
        return "RS, NB-IoT", f"{nb02} — NB-IoT и RS"
    nb01 = next((code for code in ("NBO1", "NB01") if code in compact), None)
    if nb01:
        return "NB-IoT", f"{nb01} — NB-IoT"
    if re.search(r"\bCE308\s+S34\b", normalized) and "SPDSGE" in compact:
        return "RS", "CE308 S34 для Грузии без кода удалённого канала — RS (аналитик 26.11.2026)"
    return None


def apply_energomera_interfaces(conn: Connection, type_ids: list[int] | None = None) -> int:
    """Привязки Энергомеры из замечаний аналитика (CE308 S34 GE, CE207 R7 NB01). Сами коды интерфейса — в `decide`
    (запасное правило после «Расшифровки кодов», раздел 190)."""

    changed = 0
    ge_type = conn.execute(text("SELECT id FROM meter_market_types WHERE mit_number = '59520-14'")).scalar()
    if type_ids is None or ge_type in type_ids:
        ge_mod = conn.execute(
            text("SELECT id FROM meter_market_modifications WHERE type_id = :t AND name = 'CE308 S34 GE'"),
            {"t": ge_type},
        ).scalar() if ge_type else None
        if ge_mod:
            changed += conn.execute(
                text("UPDATE meter_market_modifications SET interface = 'RS' WHERE id = :m AND interface IS DISTINCT FROM 'RS'"),
                {"m": ge_mod},
            ).rowcount
            unmapped = conn.execute(
                text("SELECT id, raw FROM meter_market_variants WHERE type_id = :t AND modification_id IS NULL"),
                {"t": ge_type},
            ).all()
            for variant_id, raw in unmapped:
                decision = energomera_interface(raw)
                if decision and decision[1].startswith("CE308 S34"):
                    conn.execute(
                        text("UPDATE meter_market_variants SET modification_id = :m, mapped_by = 'auto' WHERE id = :v"),
                        {"m": ge_mod, "v": variant_id},
                    )
                    changed += 1

    nb_type = conn.execute(text("SELECT id FROM meter_market_types WHERE mit_number = '72632-18'")).scalar()
    if nb_type and (type_ids is None or nb_type in type_ids):
        nb_rows = conn.execute(
            text("SELECT v.id, v.raw, v.modification_id, m.name AS mod_name FROM meter_market_variants v "
                 "LEFT JOIN meter_market_modifications m ON m.id = v.modification_id WHERE v.type_id = :t"),
            {"t": nb_type},
        ).all()
        nb_rows = [r for r in nb_rows if (d := energomera_interface(r.raw)) and d[0] == "NB-IoT"]
        if nb_rows:
            nb_mod = conn.execute(
                text("SELECT id FROM meter_market_modifications WHERE type_id = :t AND name = 'CE207 R7 NB01'"),
                {"t": nb_type},
            ).scalar()
            if nb_mod is None:
                nb_mod = conn.execute(
                    text("INSERT INTO meter_market_modifications (type_id, name, interface) "
                         "VALUES (:t, 'CE207 R7 NB01', 'NB-IoT') RETURNING id"),
                    {"t": nb_type},
                ).scalar_one()
                changed += 1
            for row in nb_rows:
                if row.modification_id is None or row.mod_name == "CE207 R7 oa.":
                    conn.execute(
                        text("UPDATE meter_market_variants SET modification_id = :m, mapped_by = 'auto' WHERE id = :v"),
                        {"m": nb_mod, "v": row.id},
                    )
                    changed += 1

    # Интерфейс написаний Энергомеры по её кодам решает `apply_interface_codes` через `decide` (14.12.2026,
    # раздел 190): здесь — только привязки к модификациям; если они поменялись, интерфейс пересчитывается.
    if changed:
        apply_interface_codes(conn, [t for t in (ge_type, nb_type) if t])
    return changed


if __name__ == "__main__":
    import sys

    from app.db.session import engine

    with engine.begin() as connection:
        if "--nartis" in sys.argv:
            print({"nartis_types": apply_nartis_codes(connection), "nartis_gsm": apply_nartis_gsm(connection), "nartis_rf2400": apply_nartis_rf2400(connection)})
        if "--mirtek" in sys.argv:
            print({"mirtek_types": apply_mirtek_codes(connection)})
        print(apply_interface_codes(connection))
