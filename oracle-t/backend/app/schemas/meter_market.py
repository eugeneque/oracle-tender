"""Тела запросов справочника рынка ПУ (раздел 79 ARCHITECTURE.md). Ответы отчёта — словари
сервиса `meter_market_report`: у экранов разная форма, и дублировать её схемами ради одной
страницы смысла нет."""

from datetime import date

from pydantic import BaseModel, Field


class EditReason(BaseModel):
    """Причина правки (раздел 160): без неё не сохраняется правка уже заполненного значения."""

    reason: str | None = Field(default=None, max_length=2000)
    reason_kind: str | None = Field(default=None, max_length=20)


REASON_FIELDS = {"reason", "reason_kind"}


class ProposalRejectionIn(EditReason):
    """Отклонённые предложения с одной причиной — у каждой отмеченной ошибки (или «Всё — ошибка» группы) своя."""

    ids: list[int] = Field(min_length=1, max_length=20000)


class ProposalDecisionIn(EditReason):
    """Решение по предложениям автозаполнения (раздел 161): отклонение — с причиной.

    08.12.2026: `rejections` — причина у каждой отмеченной ошибки. Раньше одна `reason` шла на все отклонённые, хотя
    ошибки отмечали в разных таблицах и по разным поводам («Применить» с одной причиной — замечание аналитика).
    Старая форма (`reject` + `reason`) работает по-прежнему."""

    accept: list[int] = Field(default_factory=list, max_length=20000)
    reject: list[int] = Field(default_factory=list, max_length=20000)
    rejections: list[ProposalRejectionIn] = Field(default_factory=list, max_length=5000)
    # Новая модификация под своим именем (раздел 172): id предложения «завести модификацию» → имя аналитика.
    renames: dict[int, str] = Field(default_factory=dict)


class VariantMapIn(EditReason):
    modification_id: int | None = None
    # Свести туда же неразмеченные написания того же типа с тем же ключом нормализации.
    apply_same_key: bool = True


class ModificationIn(EditReason):
    name: str | None = None
    phase: str | None = None
    design: str | None = None
    interface: str | None = None
    mpi_years: int | None = None
    comment: str | None = None
    manufacturer_override_id: int | None = None
    in_rpp: bool | None = None
    score: float | None = None
    rpp_included_at: date | None = None
    rpp_record_number: str | None = None
    smart_890: bool | None = None


class ModificationFromVariantIn(ModificationIn):
    variant_id: int


class TypeIn(EditReason):
    review_status: str | None = None
    manufacturer_id: int | None = None
    cert_valid_to: date | None = None
    mpi_years: int | None = None
    notation: str | None = None
    code_notes: str | None = None
    interface_codes: str | None = None
    codes_confirmed: bool | None = None  # «Расшифровка кодов» проверена — код главнее модификации (раздел 158)


class ConfirmCodesIn(EditReason):
    """Отметить «Расшифровку кодов» проверенной, кроме обозначений, где код дал неверно (16.12.2026, раздел 201): у них
    остаётся интерфейс модификации — решением аналитика. Причина нужна, только если такие обозначения есть."""

    keep_modification: list[int] = Field(default_factory=list, max_length=5000)


class TypeCreateIn(BaseModel):
    mit_number: str = Field(min_length=1, max_length=32)
    manufacturer_id: int
    notation: str | None = Field(default=None, max_length=500)
    title: str | None = Field(default=None, max_length=2000)


class CodeEntryIn(EditReason):
    code: str = Field(min_length=1, max_length=100)
    meaning: str = Field(min_length=1, max_length=2000)


class VariantInterfaceIn(EditReason):
    """Интерфейс написания от аналитика («RS, ZigBee», «н/д»); null — снять и вернуть таблицу кодов типа."""

    interface: str | None = Field(default=None, max_length=255)


class TwinDismissIn(BaseModel):
    """Расхождение у одинаковых обозначений настоящее — скрыть группу (раздел 166)."""

    type_id: int
    key: str = Field(max_length=500)
    reason: str = Field(max_length=2000)


class TwinAlignIn(EditReason):
    """Поставить значение большинства остальным написаниям группы: interface | smart_890 | modification."""

    type_id: int
    key: str = Field(max_length=500)
    field: str = Field(max_length=20)
    source_variant_id: int | None = None  # «как у этого написания»; нет — как у большинства


class VariantSmartIn(EditReason):
    """Ручное решение ПП 890 по написанию; null — снять и вернуть правило/решение модификации."""

    smart_890: bool | None = None


class TypesMarkupIn(BaseModel):
    """Выбранные типы для ИИ-разметки; null — весь справочник по явной кнопке пользователя."""

    type_ids: list[int] | None = Field(default=None, min_length=1)
    # Выбранный в таблице производитель ограничивает обе массовые кнопки, не только выдачу.
    manufacturer_id: int | None = None
    # Полная разметка — только с пробелами; выбранные типы можно перепроверить и полностью.
    only_missing: bool = True
    # true — ИИ только по пустым ячейкам; false — полная схема строки.
    cell_mode: bool = True


class TypeSmartIn(EditReason):
    """Ручная отметка ПП 890 всем модификациям типа; null — снять ручные отметки."""

    smart_890: bool | None = None


class ManufacturerIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class GroupMemberIn(BaseModel):
    manufacturer_id: int
    year_from: int | None = None
    year_to: int | None = None


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    members: list[GroupMemberIn] = []


class ThresholdIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    min_score: float = Field(ge=0)


class ThresholdsIn(BaseModel):
    thresholds: list[ThresholdIn]
