"""Автоматическая сверка моделей каталога с реестрами допуска (замечание 13.10.2026, п.7).

До этой правки записи о допуске заводились только руками (раздел 37 ARCHITECTURE.md), и у
всех моделей стояло «не проверялось». Сервер заказчика в России, а оба реестра закрыты лишь
для зарубежных адресов, — поэтому теперь сервер сам берёт выгрузку
(`app/adapters/admission_registries.py`) и раскладывает её по моделям:

1. **Выгрузка** — по расписанию раз в неделю (ночью: днём ГИСП отвечает минутами) или по
   кнопке. ГИСП опрашивается запросом грида с фильтром по нашим кодам ОКПД2 (коды общих
   профилей отбора, `our_okpd2_codes`), перечень Россетей — PDF со страницы «Проверка
   качества оборудования». Если реестр роботу ничего не отдал, администратор загружает
   файл из браузера (XLSX ГИСП или PDF Россетей), и дальше всё то же самое.
2. **Сопоставление** — модель ищется в строке выгрузки по обозначению типа («CE210»,
   «МИРТЕК-12-РУ») с границами слова, а у ГИСП ещё и по производителю в колонке организации:
   обозначения вроде «СЕ102» без производителя слишком коротки, чтобы им верить.
3. **Запись** — найденное ложится в `product_registry_records` с отметкой `auto_found_at` и
   без «сверено человеком»: ПП 719 по правилу тендерного отдела всё равно проверяется
   вручную (баллы, год, исполнения). Записи, заведённые или поправленные человеком, опрос не
   трогает. Если модель пропала из очередной выгрузки, автоматическая запись снимается —
   модель возвращается в «нет сведений», а не получает «записи нет»: несовпадение
   обозначения не доказывает, что прибора в реестре нет.
4. **Журнал** — каждый опрос пишется в `admission_registry_polls`: карточка модели
   показывает «реестр опрошен 12.10, модель не найдена — сверьте вручную» вместо
   безликого «не проверялось».
"""

from __future__ import annotations

import re
import threading
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import date, datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, undefer

from app.adapters import admission_registries
from app.adapters.admission_registries import RegistryFile, RegistryRow, RegistryUnavailable
from app.core.config import get_settings
from app.db.network_gate import released_during_network
from app.db.session import SessionLocal
from app.models.log import LogLevel
from app.models.manufacturer import Manufacturer, Product, SiType
from app.models.relevance_profile import RelevanceProfile
from app.models.registry_record import (
    AdmissionRegistry,
    AdmissionRegistryPoll,
    PollMethod,
    PollStatus,
    ProductRegistryRecord,
    RegistryPresence,
)
from app.models.user import User
from app.seed.meter_parameters import ROSSETI_ZAK_URL
from app.services.audit import log_action
from app.services.registry_records_service import pp719_min_score

COMPONENT = "registry_polling"

# Реестры, которые умеем сверять автоматически. Реестр российского ПО — про встроенное ПО, а
# не про прибор; его записи по-прежнему заводятся вручную.
POLLABLE = (AdmissionRegistry.INDUSTRIAL_PRODUCTS.value, AdmissionRegistry.ROSSETI_ATTESTATION.value)

POLL_RUNNING = "running"

# Версия правил сопоставления строки реестра с моделью каталога. Повышается при каждой правке
# `_best_row`/`_product_keys`/текста записи: при запуске сервера опросы, разложенные по старой
# версии, пересчитываются по сохранённым строкам (`rematch_after_update`). История: 1 — 13.10
# (обозначение и организация), 2 — 13.11 (корпус), 3 — 17.11 (хвост обозначения), 4 — 10.12
# (контрактный производитель в заметке, снимок строк), 5 — 14.12 (корпус словом «Корпус W9»,
# уровень локализации «D17-2», действующая запись лучше истёкшей). Раньше новые правила доходили
# до данных только следующим опросом — замечание 20.11.2026 «с РПП пока беда» смотрело старые привязки.
# 6 — 16.12 (автозапись, сохранённая формой без правок, снова автоматическая — `is_auto_record`;
# марка и организация сравниваются без учёта регистра — `_fold`, НАРТИС-И100-W113).
# 7 — 17.12 (МИРТЕК-212/232-РУ ищутся как 12/32-РУ по номеру ГРСИ типа, а не только по
# «Обозначению по реестру» соседних моделей — `_REGISTRY_TYPE_ALIASES`).
# 8 — 17.12 (замечания Акулова: корпус Энергомеры «CE207 R7» сверяется с корпусом модели —
# `_series_corpora`; запись своей организации лучше записи контрактного производителя; строка
# с точным обозначением модели лучше строки, где за ним приклеена буква — «M2M-1» ≠ «M2M-1С»).
# 9 — 18.12 (годные записи ГИСП без модели в каталоге заводятся базовыми моделями до раскладки —
# `gisp_catalog.sync`, раздел 230).
MATCH_RULES_VERSION = 9
# После неудачного опроса (реестр не ответил) при перезапусках не долбить его снова и снова.
_RETRY_AFTER_ERROR_HOURS = 6

# Строки выгрузки ГИСП, относящиеся к счётчикам электроэнергии, помимо кодов ОКПД2 профилей:
# ОКПД2 26.51.63 (приборы учёта) либо слово «счётчик» рядом с «электр…» в наименовании.
_RELEVANT_RE = re.compile(r"26\.51\.63|сч[её]тчик[^.;]{0,60}электр|электр[^.;]{0,60}сч[её]тчик", re.IGNORECASE)

_HOMOGLYPHS = str.maketrans("АВЕКМНОРСТХаеорсхУу", "ABEKMHOPCTXaeopcxYy")
_LEGAL_FORM_RE = re.compile(r"\b(ООО|АО|ПАО|ЗАО|ОАО|НПК|НПП|НПО|НТЦ)\b|[«»\"']", re.IGNORECASE)


# Если в общих профилях отбора коды ОКПД2 не заданы — приборы учёта электроэнергии.
DEFAULT_OKPD2 = ("26.51.63",)


def our_okpd2_codes(db: Session) -> list[str]:
    """«Наш ОКПД» (замечание 28.10.2026): коды ОКПД2 активных общих профилей отбора — те же,
    по которым отбираются закупки. По ним фильтруется колонка «ОКПД2» реестра ГИСП."""

    codes: set[str] = set()
    for profile_codes in db.scalars(
        select(RelevanceProfile.okpd2_codes).where(
            RelevanceProfile.is_default.is_(True), RelevanceProfile.is_active.is_(True)
        )
    ):
        codes.update(code for code in (profile_codes or []) if code)
    return admission_registries.okpd2_prefixes(codes) or list(DEFAULT_OKPD2)


_WEEKDAYS_PLURAL = ("понедельникам", "вторникам", "средам", "четвергам", "пятницам", "субботам", "воскресеньям")


def gisp_timing_hint() -> str:
    """Как и когда опрашивается ГИСП — для карточки модели (замечание 28.10.2026: «укажи это
    в интерфейсе»). Берётся из настроек и констант адаптера, чтобы текст не расходился с
    поведением."""

    settings = get_settings()
    timeout_minutes = round(admission_registries.GISP_TIMEOUT_SECONDS / 60)
    attempts = admission_registries.GISP_ATTEMPTS
    schedule = (
        f"Плановый опрос — по {_WEEKDAYS_PLURAL[settings.registry_poll_weekday % 7]} в "
        f"{settings.registry_poll_time}: днём ГИСП отвечает очень медленно. "
        if settings.registry_poll_enabled
        else "Плановый опрос выключен; днём ГИСП отвечает очень медленно. "
    )
    return f"{schedule}На ответ реестра — до {timeout_minutes} мин, до {attempts} попыток."


def _fold(text: str | None) -> str:
    # Сначала верхний регистр, потом замена похожих букв (16.12.2026): в обратном порядке
    # строчные «т», «в», «д»… оставались кириллицей, а заглавные «Т», «В» становились
    # латиницей, и «Завод Нартис» (марка в справочнике) не совпадал с «ЗАВОД НАРТИС» в колонке
    # организации ГИСП — у НАРТИС-И100-W113 «по обозначению модель не найдена» при трёх
    # строках «НАРТИС-И100-W113-2» в выгрузке.
    return (text or "").upper().replace("Ё", "Е").translate(_HOMOGLYPHS)


@dataclass
class _ProductKeys:
    product: Product
    patterns: list[re.Pattern[str]]
    manufacturer_tokens: list[str]
    # Код корпуса модели («SP17») и «обозначение + код корпуса» в строке реестра: строка,
    # где за обозначением типа названы только чужие корпуса, к модели не относится
    # (замечание 12.11.2026, см. `_row_bodies`).
    body: str | None = None
    body_patterns: list[re.Pattern[str]] = field(default_factory=list)
    # Обозначения типа/семейства («ПУЛЬСАР 3») и хвосты, приклеенные к ним в названии самой
    # модели («/3М» у «Пульсар 3/3М»): строка реестра с другим хвостом — другая модификация
    # (замечание 17.11.2026, см. `_tail_ok`). Пустой `type_patterns` — проверка выключена.
    type_patterns: list[re.Pattern[str]] = field(default_factory=list)
    own_patterns: list[re.Pattern[str]] = field(default_factory=list)
    variants: set[str] = field(default_factory=set)
    # Марка производителя модели — для пояснения записи на контрактного производителя.
    brand: str = ""
    # Серия и корпус Энергомеры («CE207», «R10») — у модели исполнения «CE207 R10.749.2.OA.QUVLF».
    # Строка ГИСП «СЕ207 R7» — запись другого корпуса (замечание 17.12.2026, см. `_series_corpora`).
    series_corpus: tuple[str, str] | None = None


def _designation_pattern(designation: str) -> re.Pattern[str] | None:
    """Обозначение → регулярное выражение с границами: «CE210» не должно находиться внутри
    «CE2102», а «МИРТЕК-12-РУ» — совпадать и с «МИРТЕК 12 РУ»."""

    folded = _fold(designation).strip(" «»\"'")
    if len(folded) < 4 or not re.search(r"\d", folded):
        return None
    parts = [re.escape(part) for part in re.split(r"[\s\-‐‑–.]+", folded) if part]
    body = r"[\s\-‐‑–.]?".join(parts)
    return re.compile(rf"(?<![0-9A-ZА-Я]){body}(?![0-9])")


def _manufacturer_tokens(manufacturer: Manufacturer) -> list[str]:
    tokens: list[str] = []
    for name in (manufacturer.brand_name, manufacturer.legal_name):
        # «Метроника (АЛЬФА)» → «МЕТРОНИКА»: в скобках линейка, а не организация.
        cleaned = re.sub(r"\(.*?\)", " ", _LEGAL_FORM_RE.sub(" ", name or ""))
        for word in _fold(cleaned).split():
            if len(word) >= 4 and word not in tokens:
                tokens.append(word)
    return tokens


_BODY_AFTER_TYPE = r"[\s\-‐‑–.]?(SP|D|W)(\d{1,3})(?![0-9])"
# Корпус, названный словом: ГИСП пишет «"МИРТЕК-12-РУ". Корпус W9» — код не стоит сразу за
# обозначением типа. Без этого такая строка считалась записью про весь тип и досталась D17
# (14.12.2026, закупка 32616702070: № 10362902 «Корпус W9», 68 баллов, истекла — вместо D17-2).
# Текст уже прошёл `_fold`: буквы «КОРПУС» могут быть и латинскими, и кириллическими. После
# слова может идти перечень: «Корпуса D17, SP17».
_BODY_WORD_RE = re.compile(r"(?<![0-9A-ZА-Я])[KК][OО][PР][ПP][YУ][CС]\w*([^.;]{0,60})")
_BODY_CODE_RE = re.compile(r"(?<![0-9A-ZА-Я])(SP|D|W)(\d{1,3})(?![0-9])")


def _body_pattern(type_designation: str) -> re.Pattern[str] | None:
    """«Обозначение типа» + код корпуса сразу за ним: «МИРТЕК-32-РУ-D37-2-A1R1…» → D37."""

    base = _designation_pattern(type_designation)
    if base is None:
        return None
    return re.compile(base.pattern.removesuffix("(?![0-9])") + _BODY_AFTER_TYPE)


# Корпус Энергомеры отделён от серии пробелом: «СЕ207 R7», «CE208 С4», «CE101 R5.1 145», «CE102M S7».
# Правило корпуса МИРТЕК (`_BODY_AFTER_TYPE`: SP/D/W сразу за обозначением типа) его не видит, и строка
# «СЕ207 R7» считалась записью про весь тип CE207: CE207 R10.749.2.OA.QUVLF получал № 10446049 корпуса
# R7, CE208 C4 — запись S7, CE307 C36 — запись R34 (замечание Акулова 17.12.2026). Текст уже прошёл
# `_fold`: «С», «Е» — латиница. Дробная часть корпуса — одна цифра («R5.1»), «.849» — уже исполнение.
_SERIES_CORPUS_RE = re.compile(
    r"(?<![0-9A-ZА-Я])(CE\d{3}M?)[\s\-‐‑–]?([A-Z]{1,2}\d{1,2}(?:\.\d(?![0-9]))?)(?![0-9A-ZА-Я])"
)


def _series_corpora(folded: str) -> set[tuple[str, str]]:
    """Пары «серия — корпус» Энергомеры в тексте: «СЕ308 C36» → {("CE308", "C36")}."""

    return {(m.group(1), m.group(2)) for m in _SERIES_CORPUS_RE.finditer(folded or "")}


def _corpus_ok(keys: "_ProductKeys", folded_raw: str) -> bool:
    """Строка реестра, где у серии модели назван другой корпус, — не её запись. Строка без
    корпуса у этой серии («Счетчики CE207») по-прежнему относится ко всему типу."""

    if keys.series_corpus is None:
        return True
    named = {corpus for series, corpus in _series_corpora(folded_raw) if series == keys.series_corpus[0]}
    return not named or keys.series_corpus[1] in named


def _match_specificity(keys: "_ProductKeys", folded_raw: str) -> int:
    """Насколько точно строка называет саму модель: 2 — своё обозначение и дальше не буква
    («M2M-1» в «…однофазный M2M-1»), 1 — своё обозначение с приклеенной буквой («M2M-1» внутри
    «M2M-1S», «M2M-1С» — это другие модели КПЗ), 0 — только обозначение типа. Нужна, когда
    строк несколько с одинаковыми сроком и баллами: раньше выигрывала первая по порядку, и
    M2M-1S получал запись M2M-1С (замечание 17.12.2026)."""

    best = 0
    for pattern in keys.own_patterns:
        for match in pattern.finditer(folded_raw):
            following = folded_raw[match.end() : match.end() + 1]
            best = max(best, 1 if following.isalpha() else 2)
            if best == 2:
                return best
    return best


def _split_body(designation: str | None) -> tuple[str, str] | None:
    """«МИРТЕК-12-РУ-SP17» → («МИРТЕК-12-РУ», «SP17»); без кода корпуса в конце — None."""

    match = re.match(r"^(.*?)[\s\-‐‑–]+((?:SP|D|W)\d{1,3})$", (designation or "").strip())
    return (match.group(1), match.group(2)) if match else None


# Типы, исполнения которых в реестрах записаны под обозначением другого типа, — по номеру ГРСИ
# (17.12.2026). Владивостокские МИРТЕК-212-РУ (67662-17) и МИРТЕК-232-РУ (67661-17) в ГИСП и ЗАК
# записаны как «МИРТЕК-12-РУ-…» и «МИРТЕК-32-РУ-…» (замечание 12.11.2026; в поверках «МИРТЕК-32-РУ-…»
# тоже лежит под 67661-17, см. `meter_market_code_decoder.MIRTEK_MODELS`). Вывод по соседним моделям
# ниже держится на «Обозначении по реестру», а на боевом оно у МИРТЕК пустое у всех моделей
# (диагностика 14.12 и 17.12.2026): у МИРТЕК-232-РУ-D37/SP31/W32 записей не было, хотя у
# МИРТЕК-32-РУ-D37 — действующая на 114 баллов.
_REGISTRY_TYPE_ALIASES: dict[str, tuple[str, ...]] = {
    "67662-17": ("МИРТЕК-12-РУ",),
    "67661-17": ("МИРТЕК-32-РУ",),
}


def _type_aliases(products: list[Product], si_types: dict[uuid.UUID, SiType]) -> dict[uuid.UUID, set[str]]:
    """Обозначение, под которым модели типа записаны в реестрах, если оно отличается от
    обозначения типа: тип ФГИС «МИРТЕК-212-РУ» (владивостокский завод), а исполнения —
    «МИРТЕК-12-РУ-D17-…». Выводится из соседних моделей того же типа: у МИРТЕК-212-РУ-D17
    обозначение по реестру «МИРТЕК-12-РУ-D17» — значит, «МИРТЕК-212-РУ» в реестрах пишется как
    «МИРТЕК-12-РУ». Без этого МИРТЕК-212-РУ-SP17 (обозначение не заполнено) не находился ни в
    ПП 719, ни в ЗАК (замечание 12.11.2026)."""

    aliases: dict[uuid.UUID, set[str]] = {}
    for si_type in si_types.values():
        known = _REGISTRY_TYPE_ALIASES.get((si_type.si_code or "").strip())
        if known:
            aliases.setdefault(si_type.id, set()).update(known)
    for product in products:
        si_type = si_types.get(product.si_type_id) if product.si_type_id else None
        if not si_type or not si_type.notation or not product.model_code:
            continue
        by_name, by_code = _split_body(product.model_name), _split_body(product.model_code)
        if not by_name or not by_code or _fold(by_name[1]) != _fold(by_code[1]):
            continue
        if _fold(by_name[0]) == _fold(si_type.notation) and _fold(by_code[0]) != _fold(si_type.notation):
            aliases.setdefault(si_type.id, set()).add(by_code[0])
    return aliases


_TAIL_RE = re.compile(r"[\-‐‑–./]?([0-9A-ZА-Я][0-9A-ZА-Я.\-‐‑–/]*)")


def _tails(patterns: list[re.Pattern[str]], folded: str) -> set[str]:
    """Что приклеено сразу (без пробела) за обозначением типа: «ПУЛЬСАР 3/3МС» → «3МС»,
    «ПУЛЬСАР 1Т» → «Т», «МИРТЕК-12-РУ-D17-2» → «D17-2». Пустое множество — за обозначением
    ничего нет или дальше пробел, и строка относится ко всему семейству."""

    found: set[str] = set()
    for pattern in patterns:
        for match in pattern.finditer(folded):
            tail = _TAIL_RE.match(folded, match.end())
            if tail:
                found.add(tail.group(1).rstrip(".-‐‑–/"))
    found.discard("")
    return found


def _tail_ok(keys: _ProductKeys, folded_raw: str) -> bool:
    """Запись реестра про конкретную модификацию («Пульсар 3/3МС») не относится к другим
    моделям того же типа. Раньше модель каталога с обозначением на уровне семейства
    («Пульсар 3») получала первую же запись семейства, и десятки моделей, которых в реестре нет,
    ссылались на один номер. Своё обозначение модели в строке — годится; строка про всё
    семейство (без приклеенного хвоста) — годится; иначе хвост строки должен совпасть с хвостом
    названия самой модели."""

    if not keys.type_patterns or any(p.search(folded_raw) for p in keys.own_patterns):
        return True
    row_tails = _tails(keys.type_patterns, folded_raw)
    return not row_tails or bool(row_tails & keys.variants)


def _product_keys(db: Session, manufacturer_id: uuid.UUID | None = None) -> list[_ProductKeys]:
    """Ключи сопоставления моделей; `manufacturer_id` — только моделей одного производителя
    (выписка ГИСП узнаёт тип строки по его моделям, `gisp_extract`): все 700+ моделей — 0,7 с."""

    manufacturers = {m.id: m for m in db.scalars(select(Manufacturer))}
    si_types = {s.id: s for s in db.scalars(select(SiType))}
    query = select(Product)
    if manufacturer_id is not None:
        query = query.where(Product.manufacturer_id == manufacturer_id)
    products = list(db.scalars(query))
    aliases = _type_aliases(products, si_types)
    keys: list[_ProductKeys] = []
    for product in products:
        si_type = si_types.get(product.si_type_id) if product.si_type_id else None
        type_names = [si_type.notation] if si_type and si_type.notation else []
        type_names += sorted(aliases.get(si_type.id, ())) if si_type else []
        designations = [product.model_code]
        by_name = _split_body(product.model_name)
        if not product.model_code and by_name and si_type and si_type.id in aliases:
            designations += [f"{alias}-{by_name[1]}" for alias in sorted(aliases[si_type.id])]
        designations += type_names
        patterns = [p for p in (_designation_pattern(d) for d in designations if d) if p]
        if not patterns:
            continue
        type_patterns = [p for p in (_designation_pattern(d) for d in type_names) if p]
        folded_types = {_fold(t) for t in type_names}
        own_designations = [d for d in designations if d and _fold(d) not in folded_types]
        own_patterns = [p for p in (_designation_pattern(d) for d in own_designations) if p]
        variants = _tails(type_patterns, _fold(product.model_name)) | _tails(type_patterns, _fold(product.model_code))
        own = _split_body(product.model_code) or by_name
        bases = {own[0]} if own else set()
        bases.update(type_names)
        manufacturer = manufacturers.get(product.manufacturer_id)
        corpora = _series_corpora(_fold(product.model_code)) or _series_corpora(_fold(product.model_name))
        keys.append(
            _ProductKeys(
                product=product,
                patterns=patterns,
                manufacturer_tokens=_manufacturer_tokens(manufacturer) if manufacturer else [],
                body=_fold(own[1]) if own else None,
                body_patterns=[p for p in (_body_pattern(b) for b in sorted(bases)) if p],
                type_patterns=type_patterns,
                own_patterns=own_patterns,
                variants=variants,
                brand=(manufacturer.brand_name or manufacturer.legal_name or "") if manufacturer else "",
                # Одна пара — корпус модели; несколько разных — непонятно, чей, проверка выключена.
                series_corpus=next(iter(corpora)) if len(corpora) == 1 else None,
            )
        )
    return keys


def _row_bodies(keys: _ProductKeys, folded_raw: str) -> set[str]:
    """Коды корпусов, названные в строке реестра сразу за обозначением типа модели или словом
    «Корпус W9» (если в строке есть обозначение типа модели)."""

    bodies = {
        match.group(1) + match.group(2)
        for pattern in keys.body_patterns
        for match in pattern.finditer(folded_raw)
    }
    if keys.body_patterns and any(pattern.search(folded_raw) for pattern in keys.type_patterns or keys.patterns):
        for word in _BODY_WORD_RE.finditer(folded_raw):
            bodies |= {code.group(1) + code.group(2) for code in _BODY_CODE_RE.finditer(word.group(1))}
    return bodies


def row_matches(keys: _ProductKeys, row: RegistryRow, folded_raw: str, folded_org: str) -> tuple[bool, int] | None:
    """Относится ли строка реестра к модели: `(своя организация, точность совпадения)` или
    `None`. Одно правило для выбора записи модели (`_best_row`) и для выписки ГИСП — тип прибора
    строки по моделям каталога (`gisp_extract`, раздел 229)."""

    if not any(pattern.search(folded_raw) for pattern in keys.patterns):
        return None
    if not _corpus_ok(keys, folded_raw):
        return None
    # Обозначение типа есть, но за ним названы только другие корпуса: ГИСП
    # «МИРТЕК-32-РУ-D37-2» — не запись МИРТЕК-232-РУ-SP37, перечень ЗАК «…-W31, -W32,
    # -SP31» — не допуск SP37 (замечание 12.11.2026). Строка без кодов корпусов
    # относится ко всему типу и засчитывается, как раньше.
    bodies = _row_bodies(keys, folded_raw) if keys.body else set()
    if bodies and keys.body not in bodies:
        return None
    # Свой корпус назван — хвост за ним («D17-2»: уровень локализации, «-A1R1-230…»:
    # исполнение) модель не меняет. Раньше без «Обозначения по реестру» хвост «D17-2» не
    # совпадал с «D17», и действующие записи D17-2 со 114 баллами отбрасывались (14.12.2026).
    if keys.body not in bodies and not _tail_ok(keys, folded_raw):
        return None
    # У ГИСП есть колонка организации: обозначение чужого производителя не засчитывается.
    # Исключение — бренд в самом наименовании: «МИРТЕК-32-РУ» в реестре ГИСП записан на
    # контрактного производителя ООО «РИМ-РУС» (выгрузка 26.10.2026), и это наш прибор.
    own_org = not folded_org or not keys.manufacturer_tokens or any(t in folded_org for t in keys.manufacturer_tokens)
    if not own_org and not any(t in _fold(row.product_name) for t in keys.manufacturer_tokens):
        return None
    return own_org, _match_specificity(keys, folded_raw)


def _best_row(keys: _ProductKeys, rows: list[tuple[RegistryRow, str, str]]) -> RegistryRow | None:
    found: list[tuple[RegistryRow, bool, int]] = []
    for row, folded_raw, folded_org in rows:
        matched = row_matches(keys, row, folded_raw, folded_org)
        if matched is None:
            continue
        found.append((row, *matched))
    if not found:
        return None
    # Из нескольких записей — сначала действующая и годная для закупок по баллам ПП 719
    # (совещание 28.10.2026: одна модель бывает в ГИСП и с 80, и со 113 баллами), затем любая
    # действующая, затем дольше действующая; бессрочная — лучше любой. Истёкшая не обгоняет
    # действующую (14.12.2026): «истекла» в заключении звучит как «допуска нет».
    # Среди годных — запись своей организации раньше записи контрактного производителя
    # (замечание Акулова 17.12.2026: у МИРТЕК-32-РУ-D37 стояла № 10935913 ООО «РИМ-РУС», хотя у
    # ООО «МИРТЕК» есть свои действующие «МИРТЕК-32-РУ-D37-2» на 113–114 баллов), затем строка,
    # точнее называющая модель (`_match_specificity`).
    today = date.today()

    def rank(item: tuple[RegistryRow, bool, int]) -> tuple:
        row, own_org, specificity = item
        active = row.valid_to is None or row.valid_to >= today
        good = row.score is not None and row.score >= pp719_min_score()
        return (
            active and good,
            own_org,
            specificity,
            active,
            good,
            row.valid_to is None,
            row.valid_to or date.min,
            row.score or 0,
        )

    return max(found, key=rank)[0]


# --------------------------------------------------------------------------- опрос


def latest_polls(db: Session) -> dict[str, dict]:
    """Последний опрос и последний успешный — по каждому реестру."""

    result: dict[str, dict] = {}
    for registry in POLLABLE:
        last = db.scalar(
            select(AdmissionRegistryPoll)
            .where(AdmissionRegistryPoll.registry == registry)
            .order_by(AdmissionRegistryPoll.started_at.desc())
            .limit(1)
        )
        last_ok = db.scalar(
            select(AdmissionRegistryPoll)
            .where(
                AdmissionRegistryPoll.registry == registry,
                AdmissionRegistryPoll.status == PollStatus.OK.value,
            )
            .order_by(AdmissionRegistryPoll.started_at.desc())
            .limit(1)
        )
        result[registry] = {"last": last, "last_ok": last_ok}
    return result


def _start(db: Session, registry: str, method: PollMethod, actor_id: uuid.UUID | None) -> AdmissionRegistryPoll:
    if registry not in POLLABLE:
        raise ValueError("Этот реестр автоматически не сверяется — записи заводятся вручную")
    poll = AdmissionRegistryPoll(
        registry=registry, method=method.value, status=POLL_RUNNING, user_id=actor_id
    )
    db.add(poll)
    db.commit()
    db.refresh(poll)
    return poll


def _finish(db: Session, poll: AdmissionRegistryPoll, *, status: PollStatus, message: str) -> AdmissionRegistryPoll:
    poll.status = status.value
    poll.message = message
    poll.finished_at = datetime.now(timezone.utc)
    log_action(
        db,
        component=COMPONENT,
        action=f"poll:{poll.registry}:{poll.method}",
        result="success" if status is PollStatus.OK else "error",
        level=LogLevel.INFO if status is PollStatus.OK else LogLevel.WARNING,
        details=message,
        user_id=poll.user_id,
    )
    db.commit()
    db.refresh(poll)
    return poll


def _download(registry: str, *, okpd2_codes: list[str]) -> RegistryFile:
    if registry == AdmissionRegistry.INDUSTRIAL_PRODUCTS.value:
        return admission_registries.fetch_gisp(okpd2_codes)
    return admission_registries.download_rosseti(known_url=ROSSETI_ZAK_URL)


def _parse(registry: str, file: RegistryFile, *, okpd2_codes: list[str]) -> tuple[list[RegistryRow], int]:
    if file.rows is not None:
        return file.rows, file.total
    if registry == AdmissionRegistry.INDUSTRIAL_PRODUCTS.value:
        return admission_registries.parse_xlsx(file.content, relevant=_RELEVANT_RE, okpd2_codes=okpd2_codes)
    return admission_registries.parse_pdf(file.content)


def run_poll(
    db: Session,
    registry: str,
    *,
    method: PollMethod,
    file: RegistryFile | None = None,
    actor_id: uuid.UUID | None = None,
    poll: AdmissionRegistryPoll | None = None,
) -> AdmissionRegistryPoll:
    """Один опрос: скачать (или взять загруженный файл), разобрать, разложить по моделям."""

    poll = poll or _start(db, registry, method, actor_id)
    okpd2_codes = our_okpd2_codes(db)
    try:
        if file is None:
            file = _download(registry, okpd2_codes=okpd2_codes)
        poll.source_url = file.url
        poll.file_name = file.file_name[:255]
        rows, total = _parse(registry, file, okpd2_codes=okpd2_codes)
    except RegistryUnavailable as exc:
        return _finish(db, poll, status=PollStatus.ERROR, message=str(exc))
    except Exception as exc:  # noqa: BLE001 - любой сбой разбора — в журнал опроса, не в 500
        logger.exception(f"Опрос реестра {registry} не удался")
        return _finish(db, poll, status=PollStatus.ERROR, message=f"Сбой разбора выгрузки: {exc}")

    poll.rows_total = total
    poll.rows_relevant = len(rows)
    poll.rows = [_row_to_json(row) for row in rows]
    poll.rules_version = MATCH_RULES_VERSION
    catalog_note = _catalog_from_extract(db, registry, rows)
    _apply_rows(db, poll, registry, rows)
    market_note = catalog_note
    if registry == AdmissionRegistry.INDUSTRIAL_PRODUCTS.value:
        # Те же строки — модификациям отчёта «Рынок ПУ» (раздел 79 ARCHITECTURE.md): дата
        # внесения в РПП — точка отсчёта отчёта о локализации. Сбой здесь опрос не роняет.
        try:
            from app.services.meter_market_gisp import apply_gisp_rows

            market = apply_gisp_rows(db, rows)
            market_note += f"; модификаций рынка ПУ найдено {market.matched}" + (
                f", баллы расходятся со справочником аналитика у {market.score_mismatch}" if market.score_mismatch else ""
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Сопоставление ГИСП с модификациями рынка ПУ не удалось: {exc}")
    if registry == AdmissionRegistry.INDUSTRIAL_PRODUCTS.value:
        label = "реестре ПП 719 (ГИСП)"
        scope = (
            f"Записей по ОКПД2 {', '.join(okpd2_codes)}: {total}"
            if file.rows is not None
            else f"Строк в выгрузке {total}, по ОКПД2 {', '.join(okpd2_codes)} и счётчикам {len(rows)}"
        )
    else:
        label = "перечне ПАО «Россети»"
        scope = f"Записей в перечне {total}"
    return _finish(
        db,
        poll,
        status=PollStatus.OK,
        message=(
            f"{scope}; моделей каталога найдено в {label}: {poll.products_found} из "
            f"{poll.products_checked}, записей обновлено {poll.records_saved}{market_note}"
        ),
    )


def _catalog_from_extract(db: Session, registry: str, rows: list[RegistryRow]) -> str:
    """Базовые модели из выписки ГИСП (раздел 230) — до раскладки строк, чтобы новая модель получила
    свою запись тем же правилом. Сбой не роняет опрос: заведённое откатывается, записи раскладываются
    по прежнему каталогу."""

    if registry != AdmissionRegistry.INDUSTRIAL_PRODUCTS.value:
        return ""
    from app.services import gisp_catalog

    try:
        with db.begin_nested():
            outcome = gisp_catalog.sync(db, rows)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Базовые модели из выписки ГИСП не заведены: {exc}")
        return ""
    return f"; из выписки заведено моделей {len(outcome.created)}" if outcome.created else ""


def _contract_note(keys: _ProductKeys, row: RegistryRow) -> str:
    """Пояснение к записи, оформленной на другую организацию (замечание 17.11.2026: «привязывает
    продукцию к записи другой компании»). МИРТЕК-12-РУ и -32-РУ в ГИСП записаны на ООО «РИМ-РУС» —
    контрактное производство (раздел 77): запись засчитана, потому что марка производителя стоит
    в самом наименовании продукции. Без пояснения специалист видел в карточке чужую организацию и
    считал привязку ошибкой."""

    folded_org = _fold(row.organization)
    if not folded_org or not keys.manufacturer_tokens or any(t in folded_org for t in keys.manufacturer_tokens):
        return ""
    brand = keys.brand or "производителя"
    return (
        f" (запись оформлена на другую организацию — контрактное производство; марка «{brand}» "
        "указана в наименовании продукции)"
    )


def _row_to_json(row: RegistryRow) -> dict:
    data = asdict(row)
    for key in ("issued_at", "valid_to"):
        data[key] = data[key].isoformat() if data[key] else None
    return data


def _row_from_json(data: dict) -> RegistryRow:
    values = dict(data)
    for key in ("issued_at", "valid_to"):
        values[key] = date.fromisoformat(values[key]) if values.get(key) else None
    known = {f.name for f in fields(RegistryRow)}
    return RegistryRow(**{key: value for key, value in values.items() if key in known})


AUTO_NOTE_PREFIX = "Найдено автоматически"


def is_auto_record(record: ProductRegistryRecord) -> bool:
    """Запись завёл опрос реестра, и человек её не подтверждал — опрос вправе её заменить или снять.

    Отметка `auto_found_at` пропадает при любом сохранении формы «править», даже без правок
    (замечание 16.12.2026: у МИРТЕК-12-РУ-SP17 с 12.11.2026 стояла запись ГИСП чужого корпуса
    «МИРТЕК-12-РУ-D17-2» — правило корпуса появилось в тот же день, но опросы её больше не
    трогали: после открытия формы она считалась ручной). Запись с заметкой опроса без отметки
    «сверено» — по-прежнему автоматическая; запись, которую человек сверил или описал своими
    словами, — его решение, как раньше."""

    if record.auto_found_at is not None:
        return True
    return not record.verified_by_user and (record.note or "").startswith(AUTO_NOTE_PREFIX)


def _apply_rows(db: Session, poll: AdmissionRegistryPoll, registry: str, rows: list[RegistryRow]) -> None:
    prepared = [(row, _fold(row.raw or row.product_name), _fold(row.organization)) for row in rows]
    now = datetime.now(timezone.utc)
    records = {
        record.product_id: record
        for record in db.scalars(select(ProductRegistryRecord).where(ProductRegistryRecord.registry == registry))
    }
    source_url = poll.source_url or (
        admission_registries.GISP_PP719_PAGE
        if registry == AdmissionRegistry.INDUSTRIAL_PRODUCTS.value
        else ROSSETI_ZAK_URL
    )
    stale: list[uuid.UUID] = []
    for keys in _product_keys(db):
        poll.products_checked += 1
        record = records.get(keys.product.id)
        manual = record is not None and not is_auto_record(record)
        row = _best_row(keys, prepared)
        if row is None:
            if record is not None and not manual:
                stale.append(record.id)
            continue
        poll.products_found += 1
        if manual:
            # Запись человека важнее автоматики — и при совпадении, и при расхождении.
            continue
        if record is None:
            record = ProductRegistryRecord(product_id=keys.product.id, registry=registry)
            db.add(record)
        record.presence = RegistryPresence.PRESENT.value
        record.record_number = (row.record_number or "")[:100] or None
        record.issued_at = row.issued_at
        record.valid_to = row.valid_to
        record.url = row.url or source_url
        record.score = row.score
        record.note = (
            f"{AUTO_NOTE_PREFIX} {now.astimezone().strftime('%d.%m.%Y')} в выгрузке "
            f"«{poll.file_name or 'реестра'}»: {row.product_name[:300]}"
            + (f" — {row.organization[:120]}" if row.organization else "")
            + _contract_note(keys, row)
            + (f". {row.details[:300]}" if row.details else "")
        )
        record.verified_by_user = False
        record.verified_at = None
        record.auto_found_at = now
        record.updated_by_id = None
        poll.records_saved += 1
    if stale:
        db.execute(delete(ProductRegistryRecord).where(ProductRegistryRecord.id.in_(stale)))
        poll.records_saved += len(stale)
    db.flush()


def poll_in_background(registry: str, *, actor_id: uuid.UUID | None) -> AdmissionRegistryPoll:
    """Опрос по кнопке. Выгрузка ГИСП — десятки мегабайт, поэтому ответ возвращается сразу
    с записью «идёт опрос», а сам опрос идёт в отдельном потоке (не в очереди справочника:
    там может часами идти обход каталогов)."""

    db = SessionLocal()
    try:
        poll = _start(db, registry, PollMethod.DOWNLOAD, actor_id)
        poll_id = poll.id
        db.expunge(poll)
    finally:
        db.close()

    def work() -> None:
        session = SessionLocal()
        try:
            run_poll(
                session,
                registry,
                method=PollMethod.DOWNLOAD,
                actor_id=actor_id,
                poll=session.get(AdmissionRegistryPoll, poll_id),
            )
        except Exception as exc:  # noqa: BLE001 - поток не должен падать молча
            logger.exception(f"Фоновый опрос реестра {registry}: {exc}")
        finally:
            session.close()

    threading.Thread(target=work, name=f"registry-poll-{registry}", daemon=True).start()
    return poll


def poll_all_scheduled() -> None:
    """Еженедельный опрос по расписанию (ночью — днём ГИСП отвечает минутами): реестры по
    очереди, сбой одного не мешает другому."""

    db = SessionLocal()
    try:
        for registry in POLLABLE:
            # Выгрузку ГИСП ждём минутами — без открытой транзакции (раздел 200).
            with released_during_network(db):
                poll = run_poll(db, registry, method=PollMethod.DOWNLOAD)
            logger.info(f"Реестр {registry}: {poll.status} — {poll.message}")
    finally:
        db.close()


def poll_uploaded_file(
    db: Session, registry: str, *, content: bytes, file_name: str, actor: User
) -> AdmissionRegistryPoll:
    """Файл выгрузки, скачанный человеком из браузера, — когда реестр не отдал его роботу."""

    return run_poll(
        db,
        registry,
        method=PollMethod.UPLOAD,
        file=RegistryFile(content=content, file_name=file_name or "выгрузка", url=None),
        actor_id=actor.id,
    )


def rematch_from_snapshot(db: Session, source: AdmissionRegistryPoll) -> AdmissionRegistryPoll:
    """Разложить строки прошлого опроса по моделям заново, по текущим правилам. Сеть не нужна:
    строки лежат в самом опросе (миграция 0143). Ручные записи не трогаются, свои устаревшие
    автозаписи снимаются — всё как при обычном опросе (`_apply_rows`)."""

    rows = [_row_from_json(item) for item in source.rows or []]
    poll = _start(db, source.registry, PollMethod.REMATCH, None)
    poll.source_url = source.source_url
    poll.file_name = source.file_name
    poll.rows_total = source.rows_total
    poll.rows_relevant = len(rows)
    poll.rows = source.rows
    poll.rules_version = MATCH_RULES_VERSION
    catalog_note = _catalog_from_extract(db, source.registry, rows)
    _apply_rows(db, poll, source.registry, rows)
    when = (source.finished_at or source.started_at).astimezone().strftime("%d.%m.%Y")
    return _finish(
        db,
        poll,
        status=PollStatus.OK,
        message=(
            f"Пересопоставление после обновления по строкам опроса {when}: моделей найдено "
            f"{poll.products_found} из {poll.products_checked}, записей обновлено {poll.records_saved}"
            f"{catalog_note}"
        ),
    )


def rematch_after_update() -> None:
    """После обновления сервера — привести автоматические записи о допуске к текущим правилам
    сопоставления (замечание 20.11.2026: исправление 17.11 не дошло до карточек, потому что
    следующий опрос реестра был бы только в понедельник, а просьбу «запустите опрос вручную»
    выполнить было некому).

    Последний успешный опрос разложен по старой версии правил:
    * есть его строки — пересопоставить по ним сразу (`rematch_from_snapshot`);
    * строк нет (опросы до 10.12.2026) — опросить реестр заново, если плановый опрос включён
      и реестр не отказывал в последние часы: так перезапуски при недоступном реестре не
      превращаются в серию бесполезных скачиваний.
    Ошибка по одному реестру не мешает другому."""

    settings = get_settings()
    db = SessionLocal()
    try:
        for registry in POLLABLE:
            try:
                last_ok = db.scalar(
                    select(AdmissionRegistryPoll)
                    .options(undefer(AdmissionRegistryPoll.rows))
                    .where(
                        AdmissionRegistryPoll.registry == registry,
                        AdmissionRegistryPoll.status == PollStatus.OK.value,
                    )
                    .order_by(AdmissionRegistryPoll.started_at.desc())
                    .limit(1)
                )
                if last_ok is None or last_ok.rules_version == MATCH_RULES_VERSION:
                    continue
                if last_ok.rows is not None:
                    poll = rematch_from_snapshot(db, last_ok)
                    logger.info(f"Реестр {registry}: {poll.message}")
                    continue
                if not settings.registry_poll_enabled:
                    continue
                since = datetime.now(timezone.utc) - timedelta(hours=_RETRY_AFTER_ERROR_HOURS)
                recent_error = db.scalar(
                    select(AdmissionRegistryPoll.id)
                    .where(
                        AdmissionRegistryPoll.registry == registry,
                        AdmissionRegistryPoll.status == PollStatus.ERROR.value,
                        AdmissionRegistryPoll.started_at >= since,
                    )
                    .limit(1)
                )
                if recent_error is not None:
                    continue
                poll = run_poll(db, registry, method=PollMethod.DOWNLOAD)
                logger.info(f"Реестр {registry} после обновления правил: {poll.status} — {poll.message}")
            except Exception as exc:  # noqa: BLE001 - сбой одного реестра не мешает другому
                db.rollback()
                logger.warning(f"Пересопоставление реестра {registry} после обновления не удалось: {exc}")
    finally:
        db.close()


def mark_interrupted(db: Session) -> None:
    """После перезапуска сервера «идёт опрос» без конца не должен висеть в интерфейсе."""

    for poll in db.scalars(select(AdmissionRegistryPoll).where(AdmissionRegistryPoll.status == POLL_RUNNING)):
        poll.status = PollStatus.ERROR.value
        poll.message = "Опрос прерван перезапуском сервера — запустите снова"
        poll.finished_at = datetime.now(timezone.utc)
    db.commit()
