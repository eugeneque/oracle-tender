"""Карточка модели по 39 параметрам файла тендерного отдела «Параметры для ПУ» (28.09.2026).

Тендерный отдел сверяет ТЗ с прибором по своей таблице, а карточка модели до этого была
разложена только по группам Приложения C — искать ответ на «П21 невыпадающие винты» среди
158 полей было неудобно, а у части параметров места в справочнике не было вовсе. Здесь те
же данные собираются в порядке файла:

* значения характеристик — по полям `MeterParameter.fields` (пустое поле тоже в ответе:
  человеку видно, что заполнить, и значение вписывается прямо из этого вида);
* П35 (ПП 719) и П38 (ЗАК Россетей) — из реестров допуска модели: это не свойство прибора,
  а запись с датами (`registry_records_service`);
* П36 (ПО верхнего уровня) — вдобавок к полям совместимости, списки поддерживаемого
  оборудования площадок (`upper_software_service`);
* П39 (Astra Linux) — каталог «Ready for Astra» по производителю, как в сопоставлении;
* П26 (трёхпозиционное реле) — по комментарию файла такое реле бывает только у Энергомеры,
  Тайпита и Пульсара, у моделей остальных производителей параметр не выводится.

Ничего нового не хранится: вид собирается из уже существующих данных на каждый запрос.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.models.manufacturer import CharacteristicSource, Manufacturer, Product, ProductCharacteristic
from app.models.registry_record import AdmissionRegistry
from app.seed.characteristics_data import ALL_FIELDS
from app.seed.meter_parameters import (
    METER_PARAMETERS,
    RULE_ASTRA,
    RULE_ONLY_MANUFACTURERS,
    THREE_POSITION_RELAY_BRANDS,
)
from app.services import (
    characteristic_values,
    product_form_factor,
    registry_records_service,
    software_integration_service,
    upper_software_service,
    value_format,
)
from app.services.characteristic_extraction import list_characteristics

# Параметры, ответ на которые лежит в реестре допуска, а не в характеристиках.
_REGISTRY_BY_PARAMETER = {
    35: AdmissionRegistry.INDUSTRIAL_PRODUCTS.value,
    38: AdmissionRegistry.ROSSETI_ATTESTATION.value,
}

# Состояние записи в реестре → тон пометки в карточке.
_REGISTRY_TONE = {
    registry_records_service.STATE_ACTIVE: "ok",
    registry_records_service.STATE_EXPIRING: "warn",
    registry_records_service.STATE_EXPIRED: "bad",
    registry_records_service.STATE_ABSENT: "bad",
    registry_records_service.STATE_UNKNOWN: "muted",
}

# Поле справочника → его группа. Имя поля ищется по первой группе: одноимённые поля в
# разных группах («Методика поверки») параметрам не нужны.
_GROUP_OF_FIELD: dict[str, str] = {}
for _group, _field in ALL_FIELDS:
    _GROUP_OF_FIELD.setdefault(_field, _group)


# Подписи полей справочника в карточке параметров. Названия Приложения C точны для
# справочника, но в строке параметра читаются странно: «Тип отсчётного устройства» под П32
# (ЖКИ) тендерный отдел принял за опечатку (замечание 13.10.2026, п.6).
FIELD_LABELS: dict[str, str] = {
    "Тип отсчётного устройства": "Тип индикатора (ЖКИ / электромеханический)",
    "Индикация": "Индикатор",
    "Автономное питание часов": "Батарейка часов",
    "Контроль вскрытия": "Электронные пломбы",
}

# Откуда обычно берётся ответ на параметр — для подсказки у пустой строки «нет данных —
# опросите источник» (замечание 13.10.2026: пользователь должен понимать, что сведений не
# хватает потому, что источник не опрошен, а не потому, что у прибора этого нет).
SOURCE_SITE = "site"
SOURCE_FGIS = "fgis"
SOURCE_MANUAL = "manual"
SOURCE_GISP = "gisp"
SOURCE_ZAK = "zak"
SOURCE_UPPER = "upper_software"
SOURCE_ASTRA = "astra"

_SOURCES_BY_PARAMETER: dict[int, tuple[str, ...]] = {
    **{no: (SOURCE_SITE, SOURCE_FGIS) for no in (1, 2, 4, 5, 6, 7, 8, 9, 12)},
    **{no: (SOURCE_SITE, SOURCE_MANUAL, SOURCE_FGIS) for no in (3, 10, 11)},
    **{no: (SOURCE_SITE, SOURCE_MANUAL) for no in (14, 15, 16, 37)},
    **{no: (SOURCE_MANUAL, SOURCE_FGIS) for no in (18, 32)},
    **{no: (SOURCE_MANUAL,) for no in (13, 17, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 33, 34)},
    35: (SOURCE_GISP,),
    36: (SOURCE_UPPER, SOURCE_MANUAL),
    38: (SOURCE_ZAK,),
    39: (SOURCE_ASTRA,),
}


@dataclass
class ParameterFact:
    """Сведение не из характеристик: реестр, списки ПО, каталог Astra, правило файла.
    `tone`: ok — подтверждает, bad — опровергает, warn — требует внимания, muted — нет данных."""

    text: str
    tone: str = "muted"
    url: str | None = None


# Подсказка у «—», когда в источнике записано «не указано» / «нет информации» (16.12.2026).
NO_DATA_NOTE = "в источнике значения нет"


@dataclass
class ParameterField:
    group_name: str
    field_name: str
    characteristic: ProductCharacteristic | None = None
    label: str = ""
    # Значение по исполнениям корпуса: [{"keys": ["W1"], "value": "192×122×57 мм"}, …]. Пусто —
    # значение одно на модель (05.11.2026).
    variants: list[dict] = field(default_factory=list)
    # Значение для корпуса этой модели из перечня серии (12.11.2026, см. `_model_value`).
    shown_value: str | None = None
    vague: bool = False
    # Почему у строки «—» при записанном значении: в источнике отметка «значения нет» («не
    # указано», «см. приложение Б»), а не оговорка про корпус (16.12.2026).
    vague_note: str | None = None


@dataclass
class ParameterRow:
    no: int
    name: str
    note: str
    rule: str
    fields: list[ParameterField] = field(default_factory=list)
    facts: list[ParameterFact] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    @property
    def filled(self) -> bool:
        """Есть ли у модели ответ на параметр: значение хотя бы в одном поле либо
        сведение, которое что-то утверждает (а не «не проверялось»)."""

        return any(
            item.characteristic and item.characteristic.value and not item.vague for item in self.fields
        ) or any(fact.tone != "muted" for fact in self.facts)


def _registry_facts(db: Session, product: Product) -> dict[str, ParameterFact]:
    facts: dict[str, ParameterFact] = {}
    for row in registry_records_service.product_overview(db, product):
        state = row["state"]
        label = registry_records_service.STATE_LABELS.get(state, state)
        record = row["record"]
        text = f"{row['label']}: {record['summary']}" if record else f"{row['label']}: {label}"
        facts[row["registry"]] = ParameterFact(
            text=text,
            tone=_REGISTRY_TONE.get(state, "muted"),
            url=(record or {}).get("url") or row["url"],
        )
    return facts


def _upper_software_fact(db: Session, product: Product) -> ParameterFact:
    names = []
    for row in upper_software_service.product_support(db, product):
        if row["name"] not in names:
            names.append(row["name"])
    if not names:
        return ParameterFact("В списках поддерживаемого оборудования площадок модели нет")
    return ParameterFact("В списках ПО верхнего уровня: " + ", ".join(names), tone="ok")


def _astra_fact(manufacturer: Manufacturer | None) -> ParameterFact:
    from app.adapters.astra_compatible import PAGE_URL, load_catalog

    if manufacturer is None:
        return ParameterFact("Производитель модели не указан")
    catalog = load_catalog()
    if catalog is None:
        return ParameterFact("Каталог «Ready for Astra» сейчас недоступен", url=PAGE_URL)
    brand = manufacturer.brand_name or manufacturer.legal_name
    found = catalog.find(brand)
    if not found:
        return ParameterFact(
            f"В каталоге «Ready for Astra» ПО производителя «{brand}» не найдено",
            tone="bad",
            url=PAGE_URL,
        )
    return ParameterFact(
        "«Ready for Astra»: " + "; ".join(item.describe() for item in found), tone="ok", url=PAGE_URL
    )


def _has_three_position_relay(manufacturer: Manufacturer | None) -> bool:
    if manufacturer is None:
        return False
    brand = (manufacturer.brand_name or manufacturer.legal_name or "").lower()
    return any(name in brand for name in THREE_POSITION_RELAY_BRANDS)


def _housing_variants(characteristic: ProductCharacteristic | None) -> list[dict]:
    """Значение, записанное перечнем по корпусам («192×122×57 (W1); 182×125×55 (W2)»), → список
    вариантов, чтобы карточка показывала размеры выбранного корпуса, а не всех сразу
    (замечание 05.11.2026: «Габариты» подтягивали параметры со всех корпусов). Меньше двух
    вариантов с ключом корпуса — значение одно, делить нечего."""

    value = characteristic.value if characteristic else None
    if not value:
        return []
    # «длина: 225 мм (W111), 150 мм (W112); ширина: …» — сначала в «Ш×Д×В» по корпусам: иначе
    # каждая сторона становилась отдельным «корпусом» (замечание 16.12.2026, НАРТИС-И100-W113).
    value = characteristic_values.shown_value(characteristic.field_name, value)
    keyed = characteristic_values._segments_with_keys(value)
    if len(keyed) < 2:
        return []
    return [{"keys": sorted(keys), "value": text} for keys, text in keyed]


# Оговорка без значения: «в зависимости от типа корпуса», «зависит от исполнения».
_VAGUE_RE = re.compile(
    r"^\s*(?:в\s+зависимост\w*|завис\w*)\s+от\s+(?:тип\w*\s+)?(?:корпус\w*|исполнени\w*|модификаци\w*)\s*\.?\s*$",
    re.IGNORECASE,
)


def _stale_value(item: ParameterField) -> bool:
    """Значение записано до того, как появилось правило проверки, и ему не проходит: «63 мм» в
    «Размерах» НАРТИС-И100-W115 (замечание 20.11.2026) — с 19.11 габариты из одного числа не
    записываются (`characteristic_values.normalise_value`), но сохранённое раньше лежало в базе
    до ручного «Привести значения к единому формату». Карточка такое значение не выдаёт за
    ответ: показывает «—» с подсказкой, что было в источнике. Ручное и подтверждённое значение —
    решение человека, оно показывается как есть."""

    characteristic = item.characteristic
    if characteristic is None or not characteristic.value:
        return False
    if characteristic.verified_by_user or characteristic.source == CharacteristicSource.MANUAL_ENTRY.value:
        return False
    if item.field_name not in characteristic_values.STALE_CHECKED_FIELDS:
        return False
    return characteristic_values.normalise_value(item.field_name, characteristic.value) is None


def _foreign_housings(product: Product, item: ParameterField) -> bool:
    """Значение перечисляет корпуса, но не корпус этой модели: у НАРТИС-И100-W113 «Размеры»
    из руководства — только для W111, W112 и W115 (замечание 16.12.2026). Карточка
    показывала кнопки чужих корпусов и первым — размеры W111, будто это размеры W113.
    Размеров чужого корпуса модели не даём: строка — «—» с подсказкой, что было в источнике."""

    code = product_form_factor.body_code(product.model_code, product.model_name)
    keys = {key for variant in item.variants for key in variant["keys"]}
    if not code or not keys or code in keys:
        return False
    # Ключи — тоже коды корпусов той же буквы (W111, W112…): значит, перечень корпусов серии,
    # а не исполнений по другому признаку («R5», «S7» у Энергомеры).
    if not all((product_form_factor.body_code(key) or "")[:1] == code[:1] for key in keys):
        return False
    item.variants = []
    item.shown_value = None
    item.vague = True
    return True


def _model_value(product: Product, item: ParameterField, mounting: str | None = None) -> None:
    """Значение поля для этой модели, а не для серии (замечание 12.11.2026).

    В карточке МИРТЕК-12-РУ-D17 «Способ крепления» был «на щиток, DIN-рейку, опору ЛЭП», а
    «Размеры» — «в зависимости от типа корпуса» или размеры всех корпусов сразу: значения
    пришли из «Описания типа» / руководства на весь тип. Код корпуса в обозначении модели
    (D17) выбирает свой вариант — тем же правилом, что и при записи характеристик
    (`product_form_factor.model_specific_value`, `characteristic_values.resolve_family_value`).
    Хранимое значение не меняется: правка в строке по-прежнему правит всё поле."""

    value = item.characteristic.value if item.characteristic else None
    if not value:
        return
    if _VAGUE_RE.match(value):
        item.vague = True
        return
    # «не указаны», «см. приложение Б» — значения нет (16.12.2026); раньше, чем «устаревшее»:
    # `normalise_value` их тоже не принимает, но подсказка про корпус здесь была бы неверной.
    if value_format.display_value(item.field_name, value) is None:
        item.vague = True
        item.vague_note = NO_DATA_NOTE
        return
    if _stale_value(item):
        item.vague = True
        return
    # Значение в сегодняшнем виде (16.12.2026): класс точности «5S/1» из кода «A5SR1» — «0,5S/1»,
    # габариты «длина: 266 мм, ширина: 170 мм…» — «170×266×89 мм». Дальше выбор корпуса — по нему.
    stored = value
    value = characteristic_values.shown_value(item.field_name, value)
    if value != stored:
        item.shown_value = value
    if _foreign_housings(product, item):
        return
    narrowed = product_form_factor.model_specific_value(
        item.field_name,
        value,
        model_code=product.model_code,
        model_name=product.model_name,
        family_source=False,
    )
    if narrowed and narrowed != value:
        item.shown_value = narrowed
        return
    # «W1, W2, D17, SP17» — перечень корпусов серии; у модели с кодом корпуса — он сам.
    code = product_form_factor.body_code(product.model_code, product.model_name)
    if item.field_name == product_form_factor.FIELD_BODY and code:
        listed = set(re.findall(r"[A-Za-zА-Яа-я]{1,3}\d{1,3}", value))
        if len(listed) > 1 and code in listed:
            item.shown_value = code
            return
    # Варианты, подписанные словами («шкафного исполнения: …; сплит-исполнения: …»), — по
    # способу установки модели (замечание 20.11.2026, НАРТИС-Р1-С).
    by_mounting = product_form_factor.resolve_by_mounting(value, mounting)
    if by_mounting:
        item.shown_value = by_mounting
        return
    if not characteristic_values.is_family_level(value):
        return
    tokens = characteristic_values.designation_tokens(
        product.model_code, product.model_name, product.execution, product.registry_modification
    )
    picked = characteristic_values.resolve_family_value(value, tokens)
    if picked:
        item.shown_value = picked
        item.variants = []


def _unified(item: ParameterField) -> None:
    """Значение в едином формате каталога (`value_format.display_value`, замечание тендерного
    специалиста 16.12.2026: «нужно прописать единый формат их показа»). Последний шаг после
    выбора корпуса: и значение модели, и значения по корпусам — «Есть», «5(100) А», «от −40 до
    +70 °C» вместо записи источника как есть. Отметка «не указано» / «нет информации» — не
    значение: строка «—», подсказка говорит, что в источнике было."""

    if item.vague or not item.characteristic or not item.characteristic.value:
        return
    if item.variants:
        item.variants = [
            {**variant, "value": value_format.display_value(item.field_name, variant["value"]) or variant["value"]}
            for variant in item.variants
        ]
        return
    base = item.shown_value or item.characteristic.value
    shown = value_format.display_value(item.field_name, base)
    if shown is None:
        item.vague = True
        item.vague_note = NO_DATA_NOTE
        item.shown_value = None
        return
    if shown != item.characteristic.value:
        item.shown_value = shown


def _single_card_field(parameter, fields: list[ParameterField]) -> list[ParameterField]:
    """Для параметров с одним ответом (`card_fields`) — одно поле без подписи: первое
    заполненное, а если пусто всё — первое, чтобы администратору было куда вписать."""

    shown = [item for item in fields if item.field_name in parameter.card_fields]
    filled = [item for item in shown if item.characteristic and item.characteristic.value and not item.vague]
    return (filled or shown)[:1]


def _specialist_fact(db: Session, product: Product) -> ParameterFact | None:
    """П36: интеграции, подтверждённые специалистом МИРТЕК (раздел 82), — их карточка
    показывала только в шапке, а строка параметра брала лишь публичные списки площадок, и у
    каждой модели линейки не хватало своих систем (замечание 12.11.2026)."""

    rows = software_integration_service.product_integrations(db, product)
    if not rows:
        return None
    names = [row["name"] + ("" if row["has_mirtek_verdict"] == "yes" else " (частично)") for row in rows]
    return ParameterFact("Подтверждено специалистом МИРТЕК: " + ", ".join(names), tone="ok")


def _single_mounting(product: Product, characteristics: dict) -> str | None:
    """Способ установки модели, если он один (щиток / DIN-рейка / сплит), — тем же правилом, что
    раскладывает модели по столбцам каталога (`product_form_factor.classify`)."""

    form = product_form_factor.classify(
        model_name=product.model_name,
        model_code=product.model_code,
        registry_modification=product.registry_modification,
        characteristics={field_name: item.value for (_, field_name), item in characteristics.items()},
    )
    return form.mountings[0] if len(form.mountings) == 1 else None


def product_parameters(db: Session, product: Product) -> list[ParameterRow]:
    characteristics = {
        (item.group_name, item.field_name): item for item in list_characteristics(db, product.id)
    }
    manufacturer = db.get(Manufacturer, product.manufacturer_id) if product.manufacturer_id else None
    registry_facts = _registry_facts(db, product)
    relay_applies = _has_three_position_relay(manufacturer)
    mounting = _single_mounting(product, characteristics)

    rows: list[ParameterRow] = []
    for parameter in METER_PARAMETERS:
        # П26: трёхпозиционное реле по файлу бывает только у Энергомеры, Тайпита и
        # Пульсара — у остальных строка «у вас такого нет» в каждой карточке была бы шумом
        # (замечание 28.09.2026), параметр не выводится.
        if parameter.rule == RULE_ONLY_MANUFACTURERS and not relay_applies:
            continue
        row = ParameterRow(
            no=parameter.no,
            name=parameter.name,
            note=parameter.note,
            rule=parameter.rule,
            sources=list(_SOURCES_BY_PARAMETER.get(parameter.no, ())),
        )
        for field_name in parameter.fields:
            group_name = _GROUP_OF_FIELD[field_name]
            item = ParameterField(
                group_name,
                field_name,
                characteristics.get((group_name, field_name)),
                label=FIELD_LABELS.get(field_name, field_name),
                variants=_housing_variants(characteristics.get((group_name, field_name))),
            )
            _model_value(product, item, mounting)
            _unified(item)
            row.fields.append(item)
        if parameter.card_fields:
            row.fields = _single_card_field(parameter, row.fields)

        registry = _REGISTRY_BY_PARAMETER.get(parameter.no)
        if registry and registry in registry_facts:
            row.facts.append(registry_facts[registry])
        if parameter.no == 36:
            specialist = _specialist_fact(db, product)
            if specialist:
                row.facts.append(specialist)
            row.facts.append(_upper_software_fact(db, product))
        if parameter.rule == RULE_ASTRA:
            row.facts.append(_astra_fact(manufacturer))
        rows.append(row)
    return rows
