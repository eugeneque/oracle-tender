"""Выписка ГИСП (ПП 719) по производителю — без привязки к моделям каталога (раздел 229).

Созвон 17.12.2026 (Холодов): «из выписки берём за базу те модификации, которые там указаны…
каталог соответствующих приборов должен формироваться из выписки»; в анализе закупки — определили
тип прибора, по расшифровке вышли на базовую запись ГИСП → по умолчанию «соответствует ПП 719».
На копии боевой базы 17.12 из 332 действующих записей с проходным баллом к моделям каталога
привязаны 59: у ОЭС, Каскада, НАРТИС-И100-SP1-2, РиМ 489.48 и других записи есть, а моделей нет, —
и требование «наличие в реестре ПП 719» у такого производителя оставалось «нет данных».

Источник — строки последнего успешного опроса ГИСП (`AdmissionRegistryPoll.rows`, миграция 0143):
сеть не нужна, это та же выгрузка, по которой раскладываются записи моделей.

* **Чья строка** (`belongs`): марка производителя в наименовании продукции главнее организации —
  «МИРТЕК-32-РУ-SP37-2» записан на контрактного производителя ООО «РИМ-РУС», и это запись МИРТЕК,
  а не РиМ. Без марки в наименовании — по организации: название без правовой формы целиком
  («ЗАВОД НАРТИС», «ЭЛЕКТРОТЕХНИЧЕСКИЕ ЗАВОДЫ "ЭНЕРГОМЕРА"» ⊃ «ЭНЕРГОМЕРА») или аббревиатура
  («КПЗ» — «КУРГАНСКИЙ ПРИБОРОСТРОИТЕЛЬНЫЙ ЗАВОД»). Слова по отдельности не годятся: «СИСТЕМЫ» из
  «МИЛУР Интеллектуальные Системы» нашлось бы у ОЭС и ЭМИС.
* **Годная запись** (`usable`): действует на сегодня и набирает проходной балл года
  (`pp719_min_score`). Строка без баллов — старые записи до балльной системы — не в счёт.
* **Тип прибора** (`row_groups`): по наименованию строки, как у текста закупки (`kinds_from_text`):
  «однофазные» — однофазный, «трансформаторного включения» — косвенный, «высоковольтные» — ВПУ.
  Не назван — по моделям каталога, к которым строка относится («МИР С-04»); не определился и так —
  строка годится только закупке, тип которой тоже неизвестен.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from app.adapters.admission_registries import RegistryRow
from app.models.manufacturer import Manufacturer
from app.models.registry_record import AdmissionRegistry, AdmissionRegistryPoll, PollStatus

# Правовые формы и родовые слова перед названием: в колонке организации ГИСП они полностью
# («ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "НАУЧНО-ПРОИЗВОДСТВЕННОЕ ОБЪЕДИНЕНИЕ "МИР"»), в
# справочнике производителей — сокращённо («ООО «НПО "МИР"»»).
_LEGAL_WORDS_RE = re.compile(
    r"ОБЩЕСТВО\s+С\s+ОГРАНИЧЕННОЙ\s+ОТВЕТСТВЕННОСТЬЮ|(?:ПУБЛИЧНОЕ\s+|ЗАКРЫТОЕ\s+|ОТКРЫТОЕ\s+)?АКЦИОНЕРНОЕ\s+ОБЩЕСТВО"
    r"|НАУЧНО[\s-]*ПРОИЗВОДСТВЕНН\w+\s+(?:ОБЪЕДИНЕНИЕ|ПРЕДПРИЯТИЕ|КОМПАНИЯ|ФИРМА)"
    r"|НАУЧНО[\s-]*ТЕХНИЧЕСКИЙ\s+ЦЕНТР|КОНСТРУКТОРСКОЕ\s+БЮРО"
    r"|\b(?:ООО|АО|ПАО|ЗАО|ОАО|НПК|НПП|НПО|НТЦ|КБ)\b"
)
_WORD_RE = re.compile(r"[0-9A-ZА-Я]+")


def _fold(text: str | None) -> str:
    # То же сравнение букв, что у сопоставления моделей: латиница и кириллица одного вида.
    from app.services.registry_polling import _fold as fold

    return fold(text)


def _org_words(name: str | None) -> list[str]:
    """Слова названия организации без правовой формы, кавычек и дефисов."""

    return _WORD_RE.findall(_LEGAL_WORDS_RE.sub(" ", (name or "").upper().replace("Ё", "Е")))


def _contains(words: list[str], part: list[str]) -> bool:
    if not part or len(part) > len(words):
        return False
    return any(words[i : i + len(part)] == part for i in range(len(words) - len(part) + 1))


def org_is(manufacturer: Manufacturer, organization: str | None) -> bool:
    """Организация строки ГИСП — этот производитель: его название без правовой формы входит
    в название организации целиком или совпадает с её аббревиатурой («КПЗ»)."""

    words = _org_words(organization)
    if not words:
        return False
    for name in (manufacturer.legal_name, manufacturer.brand_name):
        own = _org_words(name)
        if _contains(words, own):
            return True
        if len(own) == 1 and 2 <= len(own[0]) <= 5 and own[0] == "".join(word[0] for word in words):
            return True
    return False


def _brand_pattern(manufacturer: Manufacturer) -> re.Pattern[str] | None:
    """Марка в наименовании продукции («МИРТЕК-32-РУ», «НАРТИС-И100»): одно слово от 4 букв.
    Короткие («МИР», «РиМ», «КПЗ») встречаются внутри чужих обозначений и маркой не считаются."""

    brand = _fold(re.sub(r"\(.*?\)", " ", manufacturer.brand_name or "")).strip()
    if len(brand) < 4 or not re.fullmatch(r"[0-9A-ZА-Я]+", brand):
        return None
    return re.compile(rf"(?<![0-9A-ZА-Я]){re.escape(brand)}(?![A-ZА-Я])")


@dataclass(frozen=True)
class Owners:
    """Кто есть кто в выписке: марки и организации всех производителей справочника."""

    manufacturers: tuple[Manufacturer, ...]
    brands: tuple[tuple[Manufacturer, re.Pattern[str]], ...]

    @classmethod
    def load(cls, db: Session) -> "Owners":
        manufacturers = tuple(db.scalars(select(Manufacturer)))
        brands = tuple((m, p) for m in manufacturers if (p := _brand_pattern(m)) is not None)
        return cls(manufacturers, brands)

    def of(self, row: RegistryRow) -> list[Manufacturer]:
        """Производители строки: по марке в наименовании, иначе по организации."""

        name = _fold(row.product_name)
        branded = [manufacturer for manufacturer, pattern in self.brands if pattern.search(name)]
        if branded:
            return branded
        return [manufacturer for manufacturer in self.manufacturers if org_is(manufacturer, row.organization)]


def latest_rows(db: Session) -> list[RegistryRow]:
    """Строки последнего успешного опроса ГИСП, у которого строки сохранены."""

    from app.services.registry_polling import _row_from_json

    poll = db.scalar(
        select(AdmissionRegistryPoll)
        .options(undefer(AdmissionRegistryPoll.rows))
        .where(
            AdmissionRegistryPoll.registry == AdmissionRegistry.INDUSTRIAL_PRODUCTS.value,
            AdmissionRegistryPoll.status == PollStatus.OK.value,
            AdmissionRegistryPoll.rows.is_not(None),
        )
        .order_by(AdmissionRegistryPoll.started_at.desc())
        .limit(1)
    )
    return [_row_from_json(item) for item in (poll.rows or [])] if poll is not None else []


def usable(row: RegistryRow, today: date | None = None, needed: int | None = None) -> bool:
    """Запись годится для закупок: действует и набирает проходной балл года (и не меньше
    `needed` — баллов, названных в требовании)."""

    from app.services.registry_records_service import pp719_min_score

    today = today or datetime.now(timezone.utc).date()
    if row.valid_to is not None and row.valid_to < today:
        return False
    if row.score is None:
        return False
    return row.score >= max(pp719_min_score(today), needed or 0)


def row_groups(row: RegistryRow) -> frozenset[str]:
    """Группы типа прибора по наименованию строки; пусто — не определено."""

    from app.services.meter_kind import kind_group, kinds_from_text

    return frozenset(kind_group(code) for code in kinds_from_text(row.product_name))


@dataclass(frozen=True)
class ExtractRecord:
    row: RegistryRow
    groups: frozenset[str]


def describe(row: RegistryRow) -> str:
    """«№ 10857885 «Счетчики … МИРТЕК-32-РУ-SP37-2» (114 балл., до 16.06.2031)»."""

    name = " ".join(row.product_name.split()).strip(" .")
    parts = []
    if row.score is not None:
        parts.append(f"{row.score:g} балл.")
    if row.valid_to is not None:
        parts.append(f"до {row.valid_to.strftime('%d.%m.%Y')}")
    return f"№ {row.record_number or '—'} «{name[:150]}»" + (f" ({', '.join(parts)})" if parts else "")


class Extract:
    """Выписка на один разбор: строки и их владельцы считаются один раз."""

    def __init__(self, db: Session, rows: list[RegistryRow] | None = None, owners: Owners | None = None):
        self.db = db
        self.rows = latest_rows(db) if rows is None else rows
        self.owners = owners or Owners.load(db)
        self._by_manufacturer: dict | None = None
        self._catalog: dict = {}

    def _catalog_groups(self, manufacturer: Manufacturer, row: RegistryRow) -> frozenset[str]:
        """Тип строки по моделям каталога, к которым она относится (то же правило, что у опроса
        реестра, `registry_polling.row_matches`). ГИСП пишет «Счетчик электрической энергии типа
        МИР С-04» — фазность в наименовании не названа, а у моделей МИР С-04 в каталоге она есть."""

        from app.models.manufacturer import ProductCharacteristic
        from app.services.meter_kind import kind_group, product_kinds
        from app.services.registry_polling import _fold as fold
        from app.services.registry_polling import _product_keys, row_matches

        if manufacturer.id not in self._catalog:
            keys = _product_keys(self.db, manufacturer.id)
            characteristics: dict = {}
            if keys:
                for item in self.db.scalars(
                    select(ProductCharacteristic).where(
                        ProductCharacteristic.product_id.in_([key.product.id for key in keys])
                    )
                ):
                    characteristics.setdefault(item.product_id, []).append(item)
            self._catalog[manufacturer.id] = [
                (key, frozenset(kind_group(code) for code in product_kinds(key.product, characteristics.get(key.product.id, []))))
                for key in keys
            ]
        folded_raw, folded_org = fold(row.raw or row.product_name), fold(row.organization)
        groups: set[str] = set()
        for key, kinds in self._catalog[manufacturer.id]:
            if kinds and row_matches(key, row, folded_raw, folded_org) is not None:
                groups |= kinds
        return frozenset(groups)

    def of(self, manufacturer: Manufacturer) -> list[RegistryRow]:
        if self._by_manufacturer is None:
            index: dict = {}
            for row in self.rows:
                for owner in self.owners.of(row):
                    index.setdefault(owner.id, []).append(row)
            self._by_manufacturer = index
        return self._by_manufacturer.get(manufacturer.id, [])

    def fitting(
        self,
        manufacturer: Manufacturer,
        wanted_groups: set[str] | None,
        *,
        needed: int | None = None,
        today: date | None = None,
    ) -> list[ExtractRecord]:
        """Годные записи производителя для типа закупки — лучшие (больше баллов, дольше срок) первыми.
        Тип закупки неизвестен — все годные. Тип строки не назван в наименовании — берётся у моделей
        каталога под эту строку (`_catalog_groups`); не определился и так («…измеритель ПКЭ ТЕ3000») —
        строка закупке известного типа не ответ: сказать «исполнение попадает под запись» не по чему."""

        found = []
        for row in self.of(manufacturer):
            if not usable(row, today, needed):
                continue
            groups = row_groups(row)
            if wanted_groups and not groups:
                groups = self._catalog_groups(manufacturer, row)
            if not wanted_groups or groups & wanted_groups:
                found.append(ExtractRecord(row, groups))
        found.sort(key=lambda item: (-(item.row.score or 0), -(item.row.valid_to or date.max).toordinal(), item.row.record_number or ""))
        return found
