"""Запись каталога «серия + корпус» и её исполнения (замечание Акулова 17.12.2026, раздел 227).

**Что просили.** «Модификации сократить до наименования и корпуса, а остальное расписать внутри
записи: есть CE207 R7 (CE207 — название счётчика, R7 — корпус), и уже внутри неё — возможные
исполнения (CE207 R7.749.2.OAG.QUVLF GS04 SPDs, CE207 R7.749.2.OAG.QUVLF NB02 SPDs…). Тогда не
придётся много раз перезаполнять данные, и не будет огромного количества исполнений в каталоге —
исполнения отличаются только интерфейсами и классом точности. Аналогично — с Пульсаром».
Раскрывающаяся плашка 16.12.2026 (раздел 204) лишь прятала исполнения в ячейке матрицы.

**Как.** Хранение не меняется: исполнение остаётся моделью каталога — у него своя запись ПП 719
(у CE207 R10 её нет, у R7 есть), свои интерфейсы, и матрица соответствия выбирает конкретное
исполнение. Меняется единица показа: каталог показывает запись семейства (`family_key`), её
карточка (`family_overview`) — общее для всех исполнений одним списком и таблицу исполнений с
отличиями; правка общего значения пишется всем исполнениям сразу (`set_for_family`).

Ключ семейства — одно правило для каталога и матрицы:
* серия и корпус Энергомеры в обозначении: «CE207 R7.849.2.OA…» → «CE207 R7», «CE101 R5.1 145» →
  «CE101 R5.1», «CE102M S7 145-AV» → «CE102M S7»;
* иначе общее обозначение модели (`model_code`) у двух и более записей производителя — исполнения
  «Пульсар 1Т …» с одним кодом «Пульсар 1Т».
"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.manufacturer import Product, ProductCharacteristic, SiType
from app.models.user import User
from app.services import characteristic_values, registry_records_service

# Как `CORPUS_RE` бывшей плашки (`ProductMatrix.tsx`): латинская и кириллическая «CE/СЕ», корпус —
# буквы и цифры, дробная часть — одна цифра («R5.1»), «.849» — уже исполнение.
_CORPUS_RE = re.compile(
    r"((?:C|С)(?:E|Е)\s?\d{3}[MМ]?)[\s\-]+([A-ZА-Я]{1,2}\d{1,2}(?:\.\d(?!\d))?)(?=[.\s]|$)",
    re.IGNORECASE,
)
_LOOKALIKE = str.maketrans("СЕМ", "CEM")


def corpus_key(*texts: str | None) -> str | None:
    """«Серия корпус» Энергомеры из обозначения или наименования; `None` — корпуса нет."""

    for text in texts:
        match = _CORPUS_RE.search(text or "")
        if match:
            series = match.group(1).upper().translate(_LOOKALIKE).replace(" ", "")
            return f"{series} {match.group(2).upper().translate(_LOOKALIKE)}"
    return None


def family_keys(products: list[Product]) -> dict[uuid.UUID, str]:
    """Ключ семейства у моделей, у которых он есть и у кого в семействе больше одной записи."""

    codes = Counter((p.model_code or "").strip() for p in products if (p.model_code or "").strip())
    raw: dict[uuid.UUID, str] = {}
    for product in products:
        key = corpus_key(product.model_code, product.model_name)
        if key is None:
            code = (product.model_code or "").strip()
            key = code if code and codes[code] >= 2 else None
        if key:
            raw[product.id] = key
    sizes = Counter(raw.values())
    return {pid: key for pid, key in raw.items() if sizes[key] >= 2}


# --------------------------------------------------------------------------- карточка семейства


@dataclass
class FamilyValue:
    group_name: str
    field_name: str
    value: str
    # Сколько исполнений с таким значением (у общего — все).
    count: int


@dataclass
class FamilyExecution:
    product: Product
    designation: str
    pp719: dict | None
    # Значения, которыми исполнение отличается от остальных: (поле, значение).
    differences: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class FamilyOverview:
    key: str
    executions: list[FamilyExecution]
    common: list[FamilyValue]
    # Поля, значение которых различается или есть не у всех, — с самым частым значением.
    differing: list[FamilyValue]
    si_codes: list[str]
    pp719_min_score: int


def _designation(product: Product) -> str:
    return (product.registry_modification or product.model_code or product.model_name).strip()


# Служебные поля не сравниваются: ссылки, пометки и имя у исполнений разные законно.
_SKIP_GROUPS = {"Документация"}
_SKIP_FIELDS = {"Модель", "Артикул", "Наименование краткое", "Наименование полное"}
# Интерфейс, которого у исполнения нет, — «нет», а не «нет данных»: исполнения одного корпуса
# отличаются как раз интерфейсами (замечание Акулова), и пропуск здесь — различие.
_ABSENT_IS_NO = {"Интерфейсы и связь"}


def _same(value: str) -> str:
    """Ключ сравнения: «есть»/«Есть», лишние пробелы и точка на конце различием не считаются."""

    return re.sub(r"\s+", " ", value).strip().rstrip(".").casefold()


def _differences(own: dict[str, str], differing: dict[str, str], majority: dict[str, str]) -> list[tuple[str, str]]:
    """Чем исполнение отличается: каналы связи, которые у него есть, класс точности и значения,
    расходящиеся с большинством исполнений. «Нет канала» и совпадения с большинством — не
    перечисляются, иначе в строке повторялось бы всё одно и то же."""

    shown: list[tuple[str, str]] = []
    for field_name, group_name in differing.items():
        value = own.get(field_name)
        if group_name in _ABSENT_IS_NO:
            if value and _same(value) not in ("нет", "отсутствует"):
                shown.append((field_name, value))
        elif value and (field_name == "Класс точности" or _same(value) != majority[field_name]):
            shown.append((field_name, value))
    return shown


def family_overview(db: Session, products: list[Product], key: str) -> FamilyOverview:
    """Общее и различия исполнений одного семейства. Значения — в виде для показа
    (`characteristic_values.shown_value`), «нет данных» не считается значением: поле, которое
    у части исполнений не заполнено, а у остальных одинаково, — общее («у 7 из 8», правка
    «задать всем» дозаполнит). Различие — разные значения или интерфейс есть не у всех."""

    ids = [p.id for p in products]
    values: dict[uuid.UUID, dict[str, str]] = {pid: {} for pid in ids}
    groups: dict[str, Counter] = {}
    for item in db.scalars(select(ProductCharacteristic).where(ProductCharacteristic.product_id.in_(ids))):
        if item.group_name in _SKIP_GROUPS or item.field_name in _SKIP_FIELDS:
            continue
        if not item.value or characteristic_values.is_no_data(item.value):
            continue
        shown = characteristic_values.shown_value(item.field_name, item.value).strip()
        if shown:
            values[item.product_id][item.field_name] = shown
            groups.setdefault(item.field_name, Counter())[item.group_name] += 1

    common: list[FamilyValue] = []
    differing: list[FamilyValue] = []
    differing_fields: dict[str, str] = {}
    majority: dict[str, str] = {}
    for field_name in sorted(groups, key=lambda f: (groups[f].most_common(1)[0][0], f)):
        group_name = groups[field_name].most_common(1)[0][0]
        present = [values[pid][field_name] for pid in ids if field_name in values[pid]]
        by_key = Counter(_same(v) for v in present)
        top_key, top_count = by_key.most_common(1)[0]
        top = next(v for v in present if _same(v) == top_key)
        missing_differs = group_name in _ABSENT_IS_NO and len(present) < len(ids)
        # Значение у меньшинства исполнений общим не называется: «SIM-карта» у одного из восьми.
        if len(by_key) == 1 and top_count * 2 > len(ids) and not missing_differs:
            common.append(FamilyValue(group_name, field_name, top, top_count))
        else:
            differing.append(FamilyValue(group_name, field_name, top, top_count))
            differing_fields[field_name] = group_name
            majority[field_name] = top_key

    records = registry_records_service.pp719_records(db, ids)
    executions: list[FamilyExecution] = []
    for product in sorted(products, key=lambda p: (p.status != "active", _designation(p))):
        record = records.get(product.id)
        pp719 = None
        if record is not None and record.presence != "absent":
            pp719 = {
                "record_number": record.record_number,
                "score": record.score,
                "valid_to": record.valid_to.isoformat() if record.valid_to else None,
                "ok": registry_records_service.pp719_ok(record),
            }
        executions.append(
            FamilyExecution(
                product=product,
                designation=_designation(product),
                pp719=pp719,
                differences=_differences(values[product.id], differing_fields, majority),
            )
        )
    si_ids = {p.si_type_id for p in products if p.si_type_id}
    si_codes = sorted(
        s.si_code for s in db.scalars(select(SiType).where(SiType.id.in_(si_ids))) if s.si_code
    ) if si_ids else []
    return FamilyOverview(
        key=key,
        executions=executions,
        common=common,
        differing=differing,
        si_codes=si_codes,
        pp719_min_score=registry_records_service.pp719_min_score(),
    )


def set_for_family(
    db: Session, products: list[Product], *, group_name: str, field_name: str, value: str, actor: User
) -> int:
    """Одно значение всем исполнениям семейства — ручной ввод, как правка в карточке модели
    (`upsert_characteristic_manually`). Возвращает число исполнений, где значение записано."""

    from app.services import product_catalog_service

    for product in products:
        product_catalog_service.upsert_characteristic_manually(
            db, product, group_name=group_name, field_name=field_name, value=value, actor=actor
        )
    return len(products)
