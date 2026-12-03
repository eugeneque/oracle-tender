"""Эталон ТЗ: модель и производитель, под которых написано техническое задание (06.10.2026).

Закупка 32616436166: ТЗ озаглавлено «…„CE207 R7.849.2.OG.QUVLF GS01 SPDs" (или
эквивалент)» и требует работу через «AdminTools» и «CE Net-Connection» — фирменные программу
и сервер Энергомеры. Матрица этого не знала: Энергомере ставила «не хватает данных» (в
карточку уходили чужие модели), МИРТЕК — «с оговорками 92%», хотя заявку с прибором МИРТЕК
по фирменному ПО Энергомеры отклонят.

Эталон определяется кодом, по данным, а не догадкой модели:

1. обозначение модели из каталога найдено в тексте документации (`named_products`) — точное
   совпадение кода модели, самый сильный сигнал;
2. требование «Модель прибора: …» и требования с фирменным ПО (`Requirement.vendor`) — их
   производителя модель называет при извлечении, код сверяет имя со справочником.

ПО верхнего уровня («Пирамида», «Энергосфера») эталоном не считается: эти системы
поддерживают приборы многих производителей и указывают лишь на круг совместимых.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.adapters.upper_software import PLATFORMS
from app.models.analysis import Requirement
from app.models.manufacturer import Manufacturer, Product, ProductCharacteristic
from app.services.product_relevance import named_products

# Фраза о закупке товара определённого знака или о запрете эквивалента.
TRADEMARK_CLAUSE_RE = re.compile(
    r"[^.;]{0,160}(?:товар\w*\s+(?:определенн|определённ|конкретн)\w*\s+товарн\w*\s+знак\w*"
    r"|эквивалент\w*\s+не\s+допуска\w*|без\s+(?:права\s+)?(?:предоставлени\w+\s+)?эквивалент\w*"
    r"|несовместимост\w*\s+с\s+товарами)[^.;]{0,200}",
    re.IGNORECASE,
)
# «или эквивалент», «или аналог», «либо эквивалент», «(или аналогичный)», «или равнозначный» —
# допускается альтернативная продукция. До 03.12.2026 искали только «или эквивалент», и у
# «МИР С-07.05S-… или аналог» (сделка Bitrix24 2092) матрица писала «допустим ли эквивалент,
# документация не говорит — проверить». «Аналогичн» в «аналогичных договоров» сюда не попадает:
# нужен союз «или/либо» прямо перед словом.
EQUIVALENT_ALLOWED_RE = re.compile(
    r"(?:\bили|\bлибо)\s+(?:его\s+|их\s+)?(?:эквивалент\w*|аналог(?:и|ов|ом|а)?\b|аналогичн\w+(?=\s*[)»\]]|\s*$)|"
    r"равнозначн\w+|равноценн\w+)",
    re.IGNORECASE,
)

MODEL_REQUIREMENT_PREFIX = "модель прибора"


def _clause_around(text: str, match: re.Match[str]) -> str:
    """Фраза с оговоркой об эквиваленте — для цитаты в выжимке и матрице."""

    start = max(text.rfind(".", 0, match.start()), text.rfind(";", 0, match.start()), match.start() - 160, 0)
    end = min([i for i in (text.find(".", match.end()), text.find(";", match.end())) if i != -1] or [len(text)])
    return re.sub(r"\s+", " ", text[start:min(end, match.end() + 200)]).strip(" .;")[:400]

# Кириллица ↔ латиница для сравнения имён производителей, набранных вперемешку.
_LOOKALIKES = str.maketrans("авекмнорстух", "abekmhopctyx")
_LEGAL_FORM_RE = re.compile(r"\b(?:ооо|ао|пао|зао|оао|нпо|нпп|ип)\b|[«»\"'()]", re.IGNORECASE)


@dataclass
class TzReference:
    manufacturer: Manufacturer
    # Модели каталога, прямо названные в документации.
    products: list[Product] = field(default_factory=list)
    # Обозначения, как они названы в ТЗ (из требования «Модель прибора: …» или коды моделей).
    designations: list[str] = field(default_factory=list)
    # True — «или эквивалент»; False — эквивалент запрещён / товар определённого знака;
    # None — документация молчит.
    equivalent_allowed: bool | None = None
    clause: str | None = None
    # Группы типов (фазность × включение) названных моделей — по характеристикам каталога.
    # По ним «Тип прибора» у эталона сверяется кодом: модель сравнения то и дело брала из
    # карточки не то исполнение и ставила производителю «не соответствует» по типу его же
    # прибора, названного в ТЗ (32616394121, МИР С-04 сплит, проверка 13.10.2026).
    kind_groups: set[str] = field(default_factory=set)

    @property
    def label(self) -> str:
        return "; ".join(self.designations[:3]) or (
            self.manufacturer.brand_name or self.manufacturer.legal_name
        )


# Обозначение модели под другим названием параметра. Сверка матрицы на сервере 15.10.2026
# (раздел 62 ARCHITECTURE.md): «Наименование товара: счётчик МИР С-04.10-230-5(100)-GZ1B»,
# «Модель однофазного счётчика: …», «Счётчик трёхфазный 307S.52-ZZ-3-D» — около 80
# критичных «не соответствует: модель не та» у конкурентов, то есть «не проходит» вместо
# «эквивалент, проверить». Обозначением считается название параметра из этого списка И код
# модели в значении: «Тип прибора: трёхфазный прямого включения» — не модель.
_DESIGNATION_SUBJECT_RE = re.compile(
    r"^(?:модель|марка|обозначение|наименование|тип\s+(?:прибора|сч[её]тчика)|сч[её]тчик)",
    re.IGNORECASE,
)
# «Номер в Госреестре СИ: 55522-13» называет тип средства измерений — то же, что модель
# (32616407181: эталон РиМ «не проходил», а конкуренты получали отказ по чужому номеру).
_REGISTRY_SUBJECT_RE = re.compile(
    r"госреестр|регистрационн\w*\s+номер|номер\s+(?:в\s+)?(?:государственн\w+\s+)?реестр",
    re.IGNORECASE,
)
_REGISTRY_NUMBER_RE = re.compile(r"\b\d{4,6}-\d{2}\b")
_CODE_TOKEN_RE = re.compile(r"[\w.\-/()]{5,}")
_LETTER_BEFORE_DIGIT_RE = re.compile(r"[^\W\d_][\W_]*\d")
_DIMENSION_RE = re.compile(r"^\d+\s*[хx×]\s*\d", re.IGNORECASE)


def _has_designation_code(text: str) -> bool:
    """Код модели: от пяти знаков, буква перед цифрой — «CE207», «С-04.10-230», «307S.52».
    «5(100) А», «220В», «3х230/400» и «1-фазный» кодом не считаются."""

    for token in _CODE_TOKEN_RE.findall(text or ""):
        token = token.strip(".-/()")
        if len(token) >= 5 and not _DIMENSION_RE.match(token) and _LETTER_BEFORE_DIGIT_RE.search(token):
            return True
    return False


# ПО верхнего уровня («Пирамида», «АльфаЦЕНТР», «Энергосфера»…) поддерживает приборы многих
# производителей — это не фирменное ПО, хотя модель извлечения то и дело ставит ему
# `vendor_exclusive` с производителем. 32616409293 (15.10.2026): «Интеграция в ПО: Альфа
# Центр» как фирменное ПО Метроники — «не проходили» все 17 производителей, а Метроника стала
# «эталоном» по одному этому требованию. Поддержку площадкой проверяет `upper_software`.
_PLATFORM_RES = [
    re.compile(alias, re.IGNORECASE) for profile in PLATFORMS.values() for alias in profile.aliases
]


def text_names_upper_software(text: str | None) -> bool:
    return bool(text) and any(pattern.search(text) for pattern in _PLATFORM_RES)


def names_upper_software(requirement: Requirement) -> bool:
    return text_names_upper_software(f"{requirement.text or ''} {requirement.normalized_text or ''}")


def is_vendor_exclusive(requirement: Requirement) -> bool:
    """Фирменное ПО или сервис производителя — без ПО верхнего уровня."""

    return bool(requirement.vendor_exclusive) and not names_upper_software(requirement)


def is_registry_requirement(requirement: Requirement) -> bool:
    text = requirement.normalized_text or requirement.text or ""
    subject = text.split(":", 1)[0]
    return bool(_REGISTRY_SUBJECT_RE.search(subject)) and bool(_REGISTRY_NUMBER_RE.search(text))


def is_model_requirement(requirement: Requirement) -> bool:
    text = (requirement.normalized_text or "").strip()
    if text.lower().startswith(MODEL_REQUIREMENT_PREFIX) or is_registry_requirement(requirement):
        return True
    subject, _, value = text.partition(":")
    if not _DESIGNATION_SUBJECT_RE.match(subject.strip()):
        return False
    return _has_designation_code(value or subject)


def names_reference_model(requirement: Requirement, reference: TzReference | None) -> bool:
    """Требование прямо называет модель эталона, хоть и не в форме «Модель прибора: …».

    До 06.10.2026 извлечение записывало обозначение как «Наименование: Прибор учета МИР
    С-05.10-230-5(80)-…» (32616408289, эквивалент запрещён), и запрет эквивалента на такие
    строки не действовал: конкуренты получали «не хватает данных» вместо «не проходит».
    Сравниваются обозначения из букв и цифр не короче пяти знаков — «МИР» есть в «Энергомир»."""

    if reference is None:
        return False
    text = _fold(f"{requirement.normalized_text or ''} {requirement.text or ''}")
    for designation in reference.designations:
        code = _fold(designation.split("(")[0])
        if (
            len(code) >= 5
            and any(ch.isdigit() for ch in code)
            and any(ch.isalpha() for ch in code)
            and code in text
        ):
            return True
    return False


def _fold(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").casefold().replace("ё", "е").translate(_LOOKALIKES)).strip()


def _kind_groups(db: Session, products: list[Product]) -> set[str]:
    from sqlalchemy import select

    from app.services.meter_kind import kind_group, product_kinds

    groups: set[str] = set()
    for product in products:
        # Только имя и значение поля — больше `product_kinds` не нужно.
        characteristics = db.execute(
            select(ProductCharacteristic.field_name, ProductCharacteristic.value).where(
                ProductCharacteristic.product_id == product.id
            )
        ).all()
        groups |= {kind_group(code) for code in product_kinds(product, characteristics)}
    return groups


def _name_key(value: str) -> str:
    cleaned = _LEGAL_FORM_RE.sub(" ", value or "").casefold().replace("ё", "е")
    return re.sub(r"\s+", " ", cleaned.translate(_LOOKALIKES)).strip()


def match_manufacturer(name: str | None, manufacturers: list[Manufacturer]) -> Manufacturer | None:
    """Производитель из справочника по имени, которое назвала модель: «Энергомера»,
    «АО «Энергомера»», «Энергомера (АО)». Сравнение без организационно-правовой формы и
    кавычек; короче трёх букв не сравниваем."""

    key = _name_key(name or "")
    if len(key) < 3:
        return None
    for manufacturer in manufacturers:
        for candidate in (
            (manufacturer.brand_name or "").split("(")[0],
            manufacturer.legal_name or "",
        ):
            other = _name_key(candidate)
            if len(other) >= 3 and (key == other or re.search(rf"\b{re.escape(other)}\b", key)):
                return manufacturer
    return None


def find_reference(
    requirements: list[Requirement],
    manufacturers: list[Manufacturer],
    *,
    db: Session,
    named_text: str,
) -> TzReference | None:
    """Эталон ТЗ, если он есть. Счёт производителя: названные модели каталога (×3 — точное
    совпадение кода), требование «Модель прибора» с его именем (×3), фирменное ПО (×1).
    Побеждает наибольший счёт; смешанное ТЗ («МИР С-05 или CE208») даёт эталон по тому,
    кого назвали больше."""

    candidates: list[tuple[int, int, TzReference]] = []
    for manufacturer in manufacturers:
        products = named_products(db, manufacturer, named_text) if named_text else []
        score = 3 * len(products)
        from_requirements = 0
        designations: list[str] = []
        for requirement in requirements:
            if match_manufacturer(requirement.vendor, [manufacturer]) is None:
                continue
            if not is_model_requirement(requirement) and names_upper_software(requirement):
                continue  # ПО верхнего уровня — не признак эталона
            if is_model_requirement(requirement):
                from_requirements += 3
                designation = (requirement.normalized_text or "").split(":", 1)[-1].strip()
                if designation and designation not in designations:
                    designations.append(designation)
            else:
                from_requirements += 1
        score += from_requirements
        if score == 0:
            continue
        for product in products:
            code = product.model_code or product.model_name
            if not any(code.casefold() in item.casefold() for item in designations):
                designations.append(code)
        candidates.append(
            (
                score,
                from_requirements,
                TzReference(manufacturer=manufacturer, products=products, designations=designations),
            )
        )
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    best_score, best_from_requirements, best = candidates[0]
    # Упоминание модели в тексте — ещё не эталон (проверка 13.10.2026 по 75 закупкам с
    # документацией: 7 из 18 срабатываний ложные). Перечень типов в АИИС КУЭ («Меркурий 230
    # (рег. № …), НАРТИС-И500 (рег. № …), МИРТЕК-135-РУ …» — 32616392406), таблица точек
    # учёта в договоре на метрологию (3201993) или многопозиционная спецификация с моделями
    # разных марок (32616298746) делали «эталоном» того, чьих моделей названо больше, а при
    # равенстве — того, кто раньше в списке. Без подтверждения извлечением («Модель прибора:
    # …», фирменное ПО) эталон есть, только если марка в тексте одна-две и первая
    # опережает остальные.
    if best_from_requirements == 0:
        named_brands = sum(1 for _, _, candidate in candidates if candidate.products)
        runner_up = candidates[1][0] if len(candidates) > 1 else 0
        if named_brands >= 3 or best_score <= runner_up:
            return None

    best.kind_groups = _kind_groups(db, best.products)
    model_texts = " ".join(
        f"{item.text or ''} {item.normalized_text or ''}"
        for item in requirements
        if is_model_requirement(item)
    )
    clause = TRADEMARK_CLAUSE_RE.search(named_text) or TRADEMARK_CLAUSE_RE.search(model_texts)
    allowed = EQUIVALENT_ALLOWED_RE.search(model_texts)
    if allowed:
        # Оговорка у самого обозначения («МИР С-07… или аналог») точнее общей фразы
        # документации о товарных знаках — та часто типовая и описывает исключения закона.
        best.clause = _clause_around(model_texts, allowed)
        best.equivalent_allowed = True
    elif clause:
        best.clause = re.sub(r"\s+", " ", clause.group(0)).strip()[:400]
        best.equivalent_allowed = False
    elif allowed := EQUIVALENT_ALLOWED_RE.search(named_text):
        best.clause = _clause_around(named_text, allowed)
        best.equivalent_allowed = True
    return best
