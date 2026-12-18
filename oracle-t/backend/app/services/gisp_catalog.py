"""Базовые модели каталога из выписки ГИСП (ПП 719) — раздел 230, вариант А2 плана 17.12.2026.

Холодов на созвоне 17.12: «берём за базу те модификации, которые указаны в выписке, и запихиваем их в
каталог… каталог соответствующих приборов должен формироваться из выписки. Вот здесь каждый
производитель». Наполнение — из «Описания типа», как у моделей, заведённых из Аршина
(`registry_modifications`, `fgis_description_ingest`).

* **Что заводится.** Годная запись выписки (действует, проходной балл года — `gisp_extract.usable`)
  производителя из справочника, если ни одна модель этого производителя под неё не подходит — по тому
  же правилу, по которому опрос раскладывает записи по моделям (`registry_polling.row_matches`), или по
  номеру записи. Модели любого статуса считаются: снятую с выпуска или убранную в архив человеком модель
  автоматика заново не заводит.
* **Повторы сворачиваются** (`base_designation`, `_merge`): «МИРТЕК-32-РУ-D37-2», «…-D37-2 (5-100)» и
  полное обозначение «…-D37-2-A1R1-230-5-100A» — одна база «МИРТЕК-32-РУ-D37-2». Уровень локализации
  («-2») остаётся в обозначении: так модификацию называет сам реестр, и так её называют специалисты
  («двоечка»). Перечень «(модификаций МИР С-05.10-230-5(100)-…)» в скобках обозначением не считается.
* **Новые производители не заводятся.** Строки организаций, которых нет в справочнике (ОЭС, Каскад,
  ЭМИС…), остаются в выписке: новый производитель — это новый столбец матрицы каждой закупки и расход ИИ,
  решение за людьми. По таким строкам матрица ничего не решает и сейчас.
* **Модель помечена** `data_source = gisp`, «требует проверки» с номером, баллами и наименованием записи:
  наименование взято из реестра, а не у производителя. Тип СИ подбирается как у любой новой модели
  (`si_type_linking.link_product`), характеристики — из «Описания типа» при обходе каталога.

Вызывается опросом ГИСП перед раскладкой строк по моделям (`registry_polling`), поэтому новая модель
сразу получает свою запись реестра тем же правилом, что и остальные.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.admission_registries import RegistryRow
from app.models.log import LogLevel
from app.models.manufacturer import Product, ProductStatus, ReviewStatus
from app.models.registry_record import AdmissionRegistry, ProductRegistryRecord
from app.services.audit import log_action

COMPONENT = "catalog_sync"
# Источник записи каталога — выписка ГИСП. Колонка `products.data_source` — строка, новое значение
# миграции не требует; в `ProductDataSource` не добавлено, чтобы не менять правила других источников.
DATA_SOURCE = "gisp"
REVIEW_PREFIX = "Модель заведена из выписки ГИСП (ПП 719)"

_QUOTES = "«»\"„“”'"
# Слово, с которого начинается обозначение: с заглавной буквы, цифры или кавычки («РиМ», «Меркурий»,
# «МИРТЕК-32-РУ», «"МИРТЕК-135-РУ"»), с цифрой или двумя заглавными внутри («i-prom.1», «i-PROM.DC»).
# Описательные слова наименования
# («счетчики электрической энергии трехфазные») — строчные.
_DESIGNATION_START = re.compile(r"^[A-ZА-ЯЁ0-9«\"„]|\d|[A-ZА-ЯЁ].*[A-ZА-ЯЁ]")
# Где обозначение кончается: перечень и пояснения в скобках, «. Корпус W9», «; …», «, ТУ …», код документа
# («ТСКЯ.411152.006-07», «НРДЛ.687254.500ТУ»), номинальные значения полного обозначения («230В 5(100)А IQ…»).
_DESIGNATION_END = re.compile(
    r"\s*\(|\.\s+|;|,\s*ТУ\b|\s+ТУ\b|\s+[A-ZА-ЯЁ]{2,5}\.\d{6}\.\d{3}|\s+\d{2,3}(?:[.,]\d)?\s*В\b|\s+модификаци"
)
# Хвост полного обозначения за уровнем локализации или кодом корпуса: «-A1R1-230-5-100A», «-230-5-100A».
# «модификаций …» без скобки — перечень исполнений типа («МИР С-04 модификаций МИР С-04.10-…»).
_RATING_TAIL = re.compile(
    r"[-‐‑–]\s*A\d?R\d.*$|[-‐‑–]\d{2,3}[-‐‑–]\d+(?:[.,]\d+)?[-‐‑–]\d+(?:[.,]\d+)?\s*[AА]\b.*$"
    # Пульсар: «ПУЛЬСАР 1ТшшОБ-5/100-5,10,М-СК2-1/1Д-6» — токи «5/100» и всё за ними.
    r"|[-‐‑–]\d+(?:[.,]\d+)?/\d+[-‐‑–].*$"
)


def designation(product_name: str) -> str | None:
    """Обозначение прибора из наименования строки ГИСП: «Счетчики электрической энергии трехфазные
    многофункциональные МИРТЕК-32-РУ-D37-2 (5-100)» → «МИРТЕК-32-РУ-D37-2 (5-100)». Первое слово
    наименования («Счетчик», «Прибор») обозначением не бывает, если в нём нет цифры."""

    words = " ".join((product_name or "").split()).split(" ")
    for index, word in enumerate(words):
        if index == 0 and not re.search(r"\d", word):
            continue
        if _DESIGNATION_START.search(word):
            return " ".join(words[index:]).strip(" .,") or None
    return None


def base_designation(product_name: str) -> str | None:
    """База для каталога: обозначение без пояснений, кода документа, кавычек и хвоста полного обозначения."""

    text = designation(product_name)
    if not text:
        return None
    text = _DESIGNATION_END.split(text, maxsplit=1)[0]
    text = text.replace("«", "").replace("»", "").strip(_QUOTES + " .,")
    text = _RATING_TAIL.sub("", text).strip(" -.,")
    return text or None


def _key(text: str) -> str:
    from app.services.registry_polling import _fold

    return re.sub(r"[\s\-‐‑–.]+", "-", _fold(text)).strip("-")


def _compact(text: str | None) -> str:
    """Обозначение без разделителей: «Меркурий 238ART» = «Меркурий 238 ART» = «МЕРКУРИЙ-238-ART»."""

    from app.services.registry_polling import _fold

    return re.sub(r"[^0-9A-ZА-Я]", "", _fold(text))


def _flexible(base: str) -> re.Pattern[str]:
    """Обозначение внутри наименования с любыми разделителями между буквами и цифрами («238ART» и
    «238 ART»), но целиком: «238ART» не находится в «238ARTX»."""

    from app.services.registry_polling import _fold

    parts = re.findall(r"[0-9]+|[A-ZА-Я]+", _fold(base))
    return re.compile(r"(?<![0-9A-ZА-Я])" + r"[^0-9A-ZА-Я]?".join(map(re.escape, parts)) + r"(?![0-9A-ZА-Я])")


def _extends_with_letter(base: str | None, product: Product) -> bool:
    """Обозначение строки продолжает код модели буквой: «238ARTX» после «238 ART», «M2M-1S» после
    «M2M-1» — другая модификация. Правило опроса такую строку модели иногда отдаёт (у модели без
    типа СИ хвост не сверяется), а каталогу нужна своя база. Цифра или «-2» за кодом — уровень
    локализации или исполнение той же модели."""

    code, wanted = _compact(product.model_code), _compact(base)
    return bool(code) and wanted.startswith(code) and len(wanted) > len(code) and wanted[len(code)].isalpha()


@dataclass
class _Base:
    designation: str
    rows: list[RegistryRow] = field(default_factory=list)

    @property
    def best(self) -> RegistryRow:
        return max(self.rows, key=lambda row: (row.score or 0, row.valid_to or date.max))


def _merge(rows: list[tuple[str, RegistryRow]]) -> list[_Base]:
    """Строки с одной базой — одна модель; база, которая продолжает более короткую через «-»
    («…-D37-2-…» после «…-D37-2»), — тоже она."""

    bases: list[_Base] = []
    for text, row in sorted(rows, key=lambda item: len(_key(item[0]))):
        key = _key(text)
        target = next(
            (
                b
                for b in bases
                if _compact(text) == _compact(b.designation) or key.startswith(_key(b.designation) + "-")
            ),
            None,
        )
        if target is None:
            bases.append(_Base(text, [row]))
        else:
            target.rows.append(row)
    return bases


@dataclass
class CatalogOutcome:
    created: list[str] = field(default_factory=list)
    covered: int = 0
    # Годные строки организаций, которых нет в справочнике производителей.
    unknown_maker_rows: int = 0


def _device_type(product_name: str) -> str | None:
    lowered = product_name.lower()
    if "высоковольт" in lowered:
        return "Высоковольтный прибор учёта"
    if "трехфаз" in lowered or "трёхфаз" in lowered:
        return "Трёхфазный счётчик электроэнергии"
    if "однофаз" in lowered:
        return "Однофазный счётчик электроэнергии"
    return "Счётчик электроэнергии"


def _model_name(row: RegistryRow, base: str) -> str:
    """Наименование — как в реестре, с базой вместо полного обозначения."""

    full = designation(row.product_name) or ""
    name = " ".join(row.product_name.split())
    if full and full in name:
        name = name.replace(full, base, 1)
    return name.strip(" .")[:255]


def sync(db: Session, rows: list[RegistryRow], *, today: date | None = None, dry_run: bool = False) -> CatalogOutcome:
    """Завести базы каталога для годных записей выписки, которых каталог не покрывает. Не коммитит."""

    from app.services import si_type_linking
    from app.services.gisp_extract import Owners, usable
    from app.services.registry_polling import _fold, _product_keys, row_matches

    outcome = CatalogOutcome()
    owners = Owners.load(db)
    linked_numbers: dict = {}
    for product_id, number, manufacturer_id in db.execute(
        select(ProductRegistryRecord.product_id, ProductRegistryRecord.record_number, Product.manufacturer_id)
        .join(Product, Product.id == ProductRegistryRecord.product_id)
        .where(ProductRegistryRecord.registry == AdmissionRegistry.INDUSTRIAL_PRODUCTS.value)
    ):
        if number:
            linked_numbers.setdefault(manufacturer_id, set()).add(number.strip())

    by_maker: dict = {}
    for row in rows:
        if not usable(row, today):
            continue
        makers = owners.of(row)
        if not makers:
            outcome.unknown_maker_rows += 1
            continue
        for maker in makers:
            by_maker.setdefault(maker.id, (maker, []))[1].append(row)

    for maker, maker_rows in by_maker.values():
        keys = _product_keys(db, maker.id)
        products = [key.product for key in keys]
        products += [
            p for p in db.scalars(select(Product).where(Product.manufacturer_id == maker.id)) if p not in products
        ]
        known = {_compact(p.model_code) for p in products if p.model_code}
        # Модель-семейство с джокером на месте цифры («РиМ 489.4X», «РиМ 489.2Х-3Х») покрывает
        # исполнения «РиМ 489.46», «РиМ 489.48» — как и при привязке к типам СИ (`_decide_by_wildcard`).
        masks = [
            re.compile(re.sub(r"(?<=[0-9\\-])X", r"\\d", re.escape(_key(p.model_code))) + "$")
            for p in products
            if p.model_code and re.search(r"(?<=[0-9.\-])[XХ]", p.model_code)
        ]
        uncovered: list[tuple[str, RegistryRow]] = []
        for row in maker_rows:
            if (row.record_number or "").strip() in linked_numbers.get(maker.id, set()):
                outcome.covered += 1
                continue
            base = base_designation(row.product_name)
            folded_raw, folded_org = _fold(row.raw or row.product_name), _fold(row.organization)
            if any(
                row_matches(key, row, folded_raw, folded_org) is not None and not _extends_with_letter(base, key.product)
                for key in keys
            ):
                outcome.covered += 1
                continue
            # Без цифры обозначение не сопоставить с типом СИ и записями — такую строку не заводим.
            if not base or not re.search(r"\d", base):
                continue
            # Модель с перечнем в наименовании («Счетчики … РиМ 489.23, РиМ 489.24, …, РиМ 489.34») —
            # тот же прибор, хотя опрос её с записью не сопоставляет: обозначение целиком в наименовании.
            base_pattern = _flexible(base)
            if (
                _compact(base) in known
                or any(base_pattern.search(_fold(p.model_name)) for p in products)
                or any(mask.match(_key(base)) for mask in masks)
            ):
                outcome.covered += 1
                continue
            uncovered.append((base, row))

        for group in _merge(uncovered):
            best = group.best
            outcome.created.append(f"{maker.brand_name or maker.legal_name}: {group.designation}")
            if dry_run:
                continue
            numbers = ", ".join(sorted({row.record_number or "—" for row in group.rows}))
            product = Product(
                manufacturer_id=maker.id,
                model_name=_model_name(best, group.designation),
                model_code=group.designation[:100],
                device_type=_device_type(best.product_name),
                data_source=DATA_SOURCE,
                status=ProductStatus.ACTIVE.value,
                review_status=ReviewStatus.NEEDS_REVIEW.value,
                review_reason=(
                    f"{REVIEW_PREFIX}: № {numbers}, {best.score:g} балл., "
                    f"«{' '.join(best.product_name.split())[:200]}» — {best.organization[:120]}. "
                    "Модели под эту запись в каталоге не было; наименование — из реестра. Сверьте "
                    "исполнение и характеристики."
                )[:2000],
            )
            db.add(product)
            db.flush()
            si_type_linking.link_product(db, product)
            known.add(_compact(group.designation))
            logger.info(f"Каталог: из выписки ГИСП заведена модель «{group.designation}» ({maker.brand_name})")

    if outcome.created and not dry_run:
        log_action(
            db,
            component=COMPONENT,
            action="gisp_catalog",
            result="success",
            level=LogLevel.INFO,
            details=(
                f"Из выписки ГИСП заведено моделей: {len(outcome.created)} ({'; '.join(outcome.created[:15])}"
                + ("…" if len(outcome.created) > 15 else "")
                + f"); годных записей уже в каталоге: {outcome.covered}; записей организаций не из "
                f"справочника: {outcome.unknown_maker_rows}"
            ),
        )
    return outcome


def adopt_for_site(db: Session, manufacturer_id, model_code: str | None) -> Product | None:
    """База из выписки с тем же обозначением, что у модели, найденной на сайте производителя: обход
    сайта забирает её (ссылка, наименование, характеристики — с сайта), пометка «заведена из выписки»
    снимается. Иначе модель задвоилась бы: обход ищет записи только по адресу карточки."""

    wanted = _compact(model_code)
    if not wanted:
        return None
    for product in db.scalars(
        select(Product).where(
            Product.manufacturer_id == manufacturer_id,
            Product.data_source == DATA_SOURCE,
            Product.source_url.is_(None),
        )
    ):
        if _compact(product.model_code) == wanted:
            if (product.review_reason or "").startswith(REVIEW_PREFIX):
                product.review_status = ReviewStatus.OK.value
                product.review_reason = None
            return product
    return None


