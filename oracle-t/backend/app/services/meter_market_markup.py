"""ИИ-разметка неразмеченных написаний «Рынка ПУ» по структуре условного обозначения (12.11.2026).

Замечание аналитика (Тайпит, 61544-15 «НЕВА МТ 1»): «НЕВА МТ 114 AS E4PC» — 74 поверки строкой
«нет данных — написание не размечено», хотя всё нужное есть в «Описании типа»: на рисунке
«Структура условного обозначения» первая цифра после «МТ1» — тип корпуса (1 — крепление винтами,
шкаф; 2 — DIN-рейка), «AS» — только активная энергия (ПП 890 требует учёта активной и реактивной
энергии в двух направлениях — «2AR»), «E4» — интерфейс EIA 485. Неразмеченные позиции выпадают из
срезов «соответствует / не соответствует» и из блоков исполнения и интерфейсов — «серая зона», а
написаний сотни (ПУЛЬСАР, CE307, КВАНТ, НЕВА…) и по одной-две поверки: руками их не разметить.

Как работает. Шаблоны справочника аналитика (`ModificationMatcher`) по-прежнему первые — сначала
`remap_auto`. Что осталось — модели, пачкой на тип: фрагмент «Описания типа» с расшифровкой
обозначения (`si_types.description_type_text`), уже заведённые модификации и написания. По каждому
написанию модель либо указывает существующую модификацию (написание — это она), либо называет
новую — по значимым кодам обозначения, без токов и напряжений, — с фазой, исполнением,
интерфейсом и вердиктом ПП 890. Новая модификация заводится в справочник (её имя дальше работает
шаблоном для новых написаний того же исполнения), РПП ей проставит ближайший опрос ГИСП
(`meter_market_gisp.apply_gisp_rows` проходит по всем модификациям типов отчёта).

Привязка — `mapped_by = 'ai'`: ни `remap_auto(recheck=True)`, ни импорт её не пересматривают, а
аналитик видит в детализации, откуда она, и может переразметить вручную. Ответ с низкой
уверенностью не применяется — написание остаётся в «Разметить»: ложная привязка хуже честного
«не размечено».

27.11.2026 (раздел 131): сначала `meter_market_characteristics` заполняет доказанные скриптом
атрибуты, включая удалённые таблицы PDF и скобочные коды. Значения ИИ получают метаданные
`pending` с цитатой/листом и подсвечиваются до решения аналитика; скрипт заменяет ещё не
подтверждённое предложение ИИ, ручные значения не перезаписываются.

Расшифровка кодов аналитика и перепроверка (13.11.2026, раздел 108; структурированный справочник —
30.11.2026, раздел 139). Аналитик (Тайпит): «надо, чтобы Сова расшифровывала модификацию из Аршина
по описанию типа и РЭ, а не сопоставляла с таблицей» — в таблице несколько исполнений сведены в одну
строку («НЕВА СТ221 G4/G3» — «GSM и RS»), хотя G3 — модем NB-IoT. Пары «буква/код — значение» из
`meter_market_code_entries` имеют наивысший приоритет; прежний свободный `code_notes` остаётся
резервом для неперенесённых типов. Режим `recheck` отдаёт модели и уже привязанные написания (шаблоном,
импортом, ИИ — не вручную): если расшифровка написания расходится с атрибутами строки, к которой оно
привязано, написание уходит в отдельную модификацию по своему коду («НЕВА СТ221 G3»). Атрибуты
заведённой модификации ИИ правит, только когда написание — ровно она (то же имя-ключ) и либо у типа
есть расшифровка аналитика, либо интерфейса/исполнения в строке нет («н/д»); старое значение
остаётся в комментарии. Указанную по id модификацию с противоречащим интерфейсом модель не получает —
написание остаётся как было.

Запуск: `python -m app.services.meter_market_markup run [--types 61544-15,87229-22] [--min-count N] [--recheck]`;
после ночной загрузки поверок — само, для новых написаний (`core/scheduler.py`); перепроверка типа —
кнопка «Расшифровать заново» в справочнике.
"""

from __future__ import annotations

import contextvars
import re
import sys
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from typing import Any, Callable, Generator

import pydantic
from loguru import logger
from sqlalchemy import select
from sqlalchemy import text as sql_text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.meter_market import DESIGN_LABELS, MappedBy, MeterMarketModification, MeterMarketType
from app.services.ai_client import fit_chars, run_structured
from app.services.ai_provider_service import AiNotConfiguredError, AiQuotaExceededError
from app.services import meter_market_rules as rules
from app.services.meter_market_dictionary import code_entries as load_code_entries, remap_auto
from app.services import meter_market_characteristics as characteristics
from app.services import meter_market_edits as edits
from app.services import meter_market_naming as naming
from app.services.meter_market_normalize import modification_key, normalize_interface

CHUNK = 8  # Qwen обрывал JSON с доказательствами на 40 написаниях (28.11.2026, журнал 00:27)
PROMPT_MODIFICATIONS_LIMIT = 80
OUTPUT_LIMIT_FAILURES_STOP = 2
# Пачек у модели одновременно (08.12.2026): запрос идёт 10–45 с, и МИРТЕК (~45 пачек) размечался
# полчаса последовательно. Больше трёх — RouterAI начинает отвечать 429, выигрыш съедают повторы.
PARALLEL = 3
NO_INTERFACE = "без интерфейса"

SYSTEM_PROMPT = """\
Ты — эксперт по приборам учёта электрической энергии и разметчик справочника модификаций.
Поверители во ФГИС «Аршин» пишут модификацию счётчика как придётся. Тебе дан тип средства
измерений (номер ГРСИ), фрагмент его «Описания типа» — главное в нём расшифровка структуры
условного обозначения, — уже заведённые модификации типа и список написаний из поверок.
Если дан «Ручной справочник расшифровки кодов», он имеет НАИВЫСШИЙ ПРИОРИТЕТ — выше
описания типа, прежних текстовых заметок и твоих знаний: «G3 — NB-IoT» значит NB-IoT, даже
если в описании «G — GSM». Прежние текстовые заметки и таблица интерфейсов — только резерв.
Для значения из ручного справочника не ищи подтверждение в описании: укажи его код в evidence.
Расшифровывай каждое написание по его собственным кодам, а не по похожей строке справочника.

По каждому написанию (id) ответь:
1. Модификацию определяют корпус/модель, исполнение и вид энергии. Интерфейс (каналы связи) —
   свойство написания: отчёт берёт его из кода в написании, поэтому ради другого канала новую
   модификацию НЕ заводят. Если написание — одна из заведённых модификаций по корпусу/модели,
   исполнению и виду энергии (их имена — шаблоны поиска, слова в любом порядке), укажи её
   modification_id и не заполняй name — даже если интерфейс у неё другой; interface верни по
   расшифровке написания. «сейчас: …» у написания — текущая привязка: если она подходит по этим
   признакам, укажи её же. interface заполняй всегда — по расшифровке написания.
2. Иначе (другой корпус, исполнение или вид энергии) дай name — каноническое имя модификации:
   обозначение типа и коды структуры обозначения, определяющие корпус/исполнение и вид энергии,
   — только коды, которые есть в самом написании, БЕЗ тока, напряжения, класса точности и без
   названий каналов («RF», «ZigBee», «GSM», «RS», «Bluetooth»), если их нет в написании отдельным
   кодом («НЕВА МТ 114 AS E4PC 5(60)A» → «НЕВА МТ 114 AS E4PC»). Имя с чужими кодами не примут.
   name никогда не равно полному написанию поверителя.
   Написания одного исполнения с опечатками, кириллицей вместо латиницы, лишними пробелами
   («Е4 РС» = «E4PC») называй одинаково. Имена пиши так же, как у уже заведённых модификаций,
   но без тока и напряжения, даже если поверитель их написал.
   Для нового имени заполни:
   - phase: "1ф" или "3ф" — по описанию типа (однофазный/трёхфазный), "" если нельзя понять;
   - design: "din" (на DIN-рейку / рейку ТН 35), "cabinet" (шкафное, крепление винтами /
     на щит), "split" (сплит-исполнение), "nd" — если по обозначению и описанию не понять;
   - interface: каналы удалённой связи по коду интерфейса в обозначении, как в справочнике
     аналитика: "RS" (RS-485 / EIA 485), "GSM", "PLC", "RF", "LoRaWAN", "NB-IoT", "Ethernet",
     "Wi-Fi", "M-Bus", "Bluetooth", "ZigBee", несколько — через " и " («GSM и RS»);
     "mod" — универсальный разъём для сменного модуля связи («MOD/n» у МИРТЕК) — пишется вместе
     с каналами («RS и mod»), это НЕ ошибка в справочнике;
     "без интерфейса" — код прямо говорит, что удалённого интерфейса нет («O»);
     "н/д" — если кода интерфейса в написании нет и по описанию его не вывести.
     Оптический порт в interface не указывают;
   - smart_890: соответствует ли модификация требованиям к интеллектуальным ПУ (ПП РФ № 890,
     раздел III): "yes" / "no" / "unknown". Обязательные признаки: измерение активной и реактивной
     энергии в двух направлениях (у НЕВА — код «2AR»; «A», «AS», «2A», «AR» без «2» — только
     активная или одно направление → "no"), не менее двух интерфейсов связи (оптический + ещё
     один удалённый), журнал событий, профиль нагрузки, для прямого включения — встроенное реле
     и МПИ не менее 16 лет. Если обозначение прямо исключает признак — "no"; если всё
     подтверждается — "yes"; если по данным решить нельзя — "unknown".
3. confidence: "high" — расшифровка обозначения есть и написание разбирается однозначно;
   "medium" — по описанию и знаниям о линейке; "low" — догадка (такую разметку не применят).
4. reason — одна короткая фраза по-русски: какие коды что означают («114 — корпус для крепления
   винтами; AS — только активная; E4 — EIA 485»). Если даёшь новое name, а не modification_id, —
   допиши, почему не подошла ни одна заведённая модификация («у заведённых нет кода G4»).
   Эту фразу аналитик видит в подсказке у предложения — пиши её для человека.
5. evidence — для заполненных phase/design/interface/mpi_years/smart_890 объекты
   {"field": "design", "code": "M(1)", "page": "6", "quote": "цитата из описания или значение из ручного справочника"}.
   Не выдумывай номер листа: если он не виден во фрагменте, оставь page пустым.
Не придумывай кодов, которых нет в описании типа. Если написание — только обозначение типа без
кодов («НЕВА МТ 1», «Нет модификации»), а у типа несколько исполнений — confidence "low"."""


class SpellingMarkup(pydantic.BaseModel):
    id: int
    modification_id: int | None = None
    name: str = ""
    phase: str = ""
    design: str = ""
    interface: str = ""
    smart_890: str = "unknown"
    confidence: str = "medium"
    reason: str = ""
    evidence: list[dict[str, Any]] = pydantic.Field(default_factory=list)


class MarkupAnswer(pydantic.BaseModel):
    items: list[SpellingMarkup]


class MappingItem(pydantic.BaseModel):
    id: int
    modification_id: int | None = None
    name: str = ""
    confidence: str = "medium"
    reason: str = ""


class MappingAnswer(pydantic.BaseModel):
    items: list[MappingItem]


class CellItem(pydantic.BaseModel):
    id: int
    field: str
    value: str = ""
    confidence: str = "medium"
    reason: str = ""
    evidence: list[dict[str, Any]] = pydantic.Field(default_factory=list)


class CellAnswer(pydantic.BaseModel):
    items: list[CellItem]


MAPPING_SYSTEM_PROMPT = """\
Ты — эксперт по приборам учёта. Нужна ТОЛЬКО привязка написания к модификации, без характеристик.
Верни id написания, modification_id существующей модификации или каноническое name новой.
Не возвращай phase, design, interface, smart_890, mpi_years и evidence. Модификацию определяют корпус/модель,
исполнение и вид энергии; интерфейс — свойство написания, ради другого канала связи новую модификацию не заводят:
укажи заведённую с тем же корпусом и исполнением. Название новой — только коды из самого написания, без тока,
напряжения, класса точности и без названий каналов («RF», «ZigBee», «GSM», «RS»), которых нет в написании. «Ручной справочник расшифровки
кодов» имеет наивысший приоритет над описанием, прежними заметками и твоими знаниями. confidence: high/medium/low;
low используй при любой неоднозначности. reason — коротко, какие коды помогли сопоставлению; для нового
name — ещё и почему не подошла ни одна заведённая модификация. reason аналитик видит в подсказке у предложения.
"""

CELL_SYSTEM_PROMPT = """\
Ты — эксперт по приборам учёта. Заполняешь ТОЛЬКО указанные пустые ячейки, а не всю строку.
Для каждой ячейки (id, field) верни value, confidence (high/medium/low), reason до 120 знаков и
одно доказательство evidence [{"code": "код из обозначения", "page": "лист или null", "quote": "до 180 знаков"}].
Не возвращай другие поля и не переписывай существующие значения. «Ручной справочник расшифровки
кодов» имеет наивысший приоритет; для его значения evidence — код и значение справочника, цитата
из описания не нужна. Допустимые значения:
phase — "1ф" или "3ф"; design — "din", "cabinet", "split", "nd";
interface — каналы через " и " ("GSM и RS", "NB-Fi"), "без интерфейса" или "н/д"; "mod" — разъём сменного модуля
связи («MOD/n» у МИРТЕК), пишется вместе с каналами ("RS и mod");
mpi_years — целое число лет; smart_890 — "yes", "no" или "unknown".
Если уверенности нет — confidence low и value пустым. Не выдумывай коды и номера листов.
"""

# Правки аналитика (раздел 160): её решения с причинами идут в запрос блоком «ПРАВКИ АНАЛИТИКА».
_LESSONS_RULE = """
Если дан блок «ПРАВКИ АНАЛИТИКА» — это решения человека, исправлявшего прежнюю разметку, с причинами.
Они главнее описания типа и твоих знаний: для похожих написаний поступай так же и не повторяй
исправленных ошибок. Сами примеры не размечай — размечай только перечисленные написания/ячейки.
"""
SYSTEM_PROMPT += _LESSONS_RULE
MAPPING_SYSTEM_PROMPT += _LESSONS_RULE
CELL_SYSTEM_PROMPT += _LESSONS_RULE

CELL_FIELDS = ("phase", "design", "interface", "mpi_years", "smart_890")
CELL_TASKS_LIMIT = 2  # одна-две ячейки: ответ с обоснованием не должен превращаться в сотни токенов рассуждений
CELL_EVIDENCE_LIMIT = 1
CELL_QUOTE_CHARS = 180
CELL_DESCRIPTION_CHARS = 12_000
CELL_MAX_OUTPUT_TOKENS = 2_000


def designation_excerpt(db: Session, mit_number: str) -> str | None:
    """Все релевантные разделы описания, включая отдельные таблицы интерфейсов и корпусов."""

    meter_type = db.scalar(select(MeterMarketType).where(MeterMarketType.mit_number == mit_number))
    if meter_type is None:
        return None
    value = characteristics.description_text(db, meter_type)
    return characteristics.relevant_description(value) if value else None


def _user_text(
    meter_type: MeterMarketType,
    modifications: list[MeterMarketModification],
    spellings: list[dict[str, Any]],
    description: str | None,
    code_entries: list[dict[str, Any]] | None = None,
    lessons: str | None = None,
) -> str:
    lines = [f"Тип СИ: {meter_type.mit_number}"]
    if code_entries:
        lines.append("Ручной справочник расшифровки кодов (НАИВЫСШИЙ ПРИОРИТЕТ):")
        lines.extend(f"- {entry['code']} — {entry['meaning']}" for entry in code_entries)
    lines += [
        f"Прежняя расшифровка кодов (резерв, если ручной справочник не закрывает вопрос): {meter_type.code_notes or '—'}",
        *(  # таблица кодов интерфейсов (раздел 122): та же, по которой интерфейс берётся из написания
            [f"Прежние коды интерфейсов (резерв; КОД = канал; «?» — не определено): {'; '.join(l.split('#')[0].strip() for l in meter_type.interface_codes.splitlines() if '=' in l)}"]
            if getattr(meter_type, "interface_codes", None) else []
        ),
        f"Обозначение: {meter_type.notation or '—'}",
        f"Наименование: {meter_type.title or '—'}",
        f"МПИ типа, лет: {meter_type.mpi_years if meter_type.mpi_years is not None else '—'}",
        "",
        "Заведённые модификации:",
    ]
    for mod in modifications:
        lines.append(
            f"- id={mod.id}; {mod.name}; фаза: {mod.phase or 'н/д'}; исполнение: {mod.design}; "
            f"интерфейс: {mod.interface or 'н/д'}"
        )
    if not modifications:
        lines.append("— нет")
    lines += ["", "Написания из поверок (id; написание; поверок):"]
    current = {m.id: m.name for m in modifications}
    lines += [
        f"- id={s['id']}; {s['raw']}; {s['count']}"
        + (f"; сейчас: {current[s['current']]}" if s.get("current") in current else "")
        for s in spellings
    ]
    if lessons:  # правки аналитика с причинами (раздел 160) — до описания типа: они главнее него
        lines += ["", lessons]
    lines += ["", "Фрагмент «Описания типа» (ФГИС «Аршин»):", description or "не загружено — суди по обозначению и знаниям о линейке."]
    return "\n".join(lines)


def _design(value: str) -> str:
    value = (value or "").strip().lower()
    return value if value in DESIGN_LABELS else "nd"


def _interface(value: str) -> str:
    value = (value or "").strip()
    if not value or value.lower() in ("н/д", "нд", "нет данных", "unknown"):
        return "н/д"
    if value.lower() in ("нет", "o", "без интерфейса", "без интерфейса удалённого доступа"):
        return NO_INTERFACE
    return normalize_interface(value) or "н/д"


def _foreign_modification(db: Session, meter_type: MeterMarketType, name: str) -> bool:
    """Модель назвала модификацией типа МИРТЕК прибор без «МИРТЕК» в названии («Ладога 0102», «Меркурий 234»,
    газовый «ОМЕГА ЭТК»): ответ аналитика 23.11.2026 — не счётчики производителя не заводить и не учитывать.
    Написание остаётся в «Разметить» (известные чужие приборы метит `rules.apply_mirtek_exclusions`)."""

    owner = db.execute(
        sql_text("SELECT name FROM meter_market_manufacturers WHERE id = :i"), {"i": meter_type.manufacturer_id}
    ).scalar()
    return owner == rules.MIRTEK and "миртек" not in name.casefold() and "mirtek" not in name.casefold()


def _name_parameters(
    name: str,
    meter_type: MeterMarketType,
    modifications: list[MeterMarketModification],
    code_entries: list[dict[str, Any]] | None,
    raw_ids: set[int] | None = None,
) -> list[str]:
    """Коды тока, напряжения и класса точности в имени новой модификации (08.12.2026).

    Модель вместо канонического имени вернула всё написание поверителя — «МИРТЕК-12-РУ-D17-2-A1R1-230-5-80А-ST-
    RS485-MOD-P2-B-D» — и предпросмотр предложил «завести модификацию» и перевести на неё 66 865 поверок
    МИРТЕК-12-РУ D17-2. Промпт это запрещает, но запрет в промпте — не гарантия. Общее правило всех путей
    заведения — `meter_market_naming.parameter_tokens`; допустимые токены берутся только из чистых записей
    (`raw_ids` — полные обозначения, раздел 172), иначе одна «…-230-5-100A-…» разрешала ток всем следующим."""

    clean = [m.name for m in modifications if m.id not in (raw_ids or set())]
    return naming.parameter_tokens(name, meter_type.notation, clean, code_entries)


def _name_problems(
    name: str,
    spelling: dict[str, Any],
    meter_type: MeterMarketType,
    modifications: list[MeterMarketModification],
    code_entries: list[dict[str, Any]] | None,
    raw_ids: set[int],
) -> list[str]:
    """Почему имя новой модификации не принять: ток/напряжение (раздел 172) или части, которых нет в написании, —
    чаще всего названия каналов («SP31 RF ZigBee» из «…-SN-RF2400/1-RF433/1-…», раздел 173)."""

    clean = [m.name for m in modifications if m.id not in raw_ids]
    return (_name_parameters(name, meter_type, modifications, code_entries, raw_ids)
            or naming.foreign_tokens(name, spelling.get("raw") or "", meter_type.notation, clean))


def _remember_why(db: Session, kind: str, type_id: int, key: str, reason: str | None, confidence: str | None) -> None:
    naming.remember_why(db, kind, type_id, key, reason, confidence, by="ai")


def _spelling_interface(
    db: Session, type_id: int, spelling: dict[str, Any], item: SpellingMarkup, target: MeterMarketModification, recheck: bool
) -> None:
    """Канал по расшифровке написания, если он не такой, как у модификации, — самому написанию (раздел 173):
    отчёт берёт интерфейс написания раньше модификации (раздел 122). Только туда, где интерфейса у написания ещё
    нет и его не ставил человек; правило по коду («Расшифровка кодов») его потом уточнит."""

    decoded = _interface(item.interface)
    if not _known(decoded) or normalize_interface(decoded) == normalize_interface(target.interface or ""):
        return
    scope = "mapped_by IS DISTINCT FROM 'manual'" if recheck else "TRUE"
    db.execute(
        sql_text(
            "UPDATE meter_market_variants SET interface = :i, interface_source = 'ai', interface_note = :n "
            f"WHERE type_id = :t AND {scope} AND (id = :v OR norm_key = :k) AND interface IS NULL "
            "AND interface_source IS DISTINCT FROM 'manual' AND interface_source IS DISTINCT FROM 'import'"
        ),
        {"i": decoded, "n": f"ИИ по расшифровке написания: {(item.reason or '').strip()}"[:1000], "t": type_id,
         "v": spelling["id"], "k": spelling["norm_key"]},
    )


def _same_execution(a: MeterMarketModification, b: MeterMarketModification) -> bool:
    return (a.phase, a.design) == (b.phase, b.design) and normalize_interface(a.interface or "") == normalize_interface(b.interface or "")


def _known(value: str | None) -> bool:
    return bool(value) and value not in ("н/д", "nd")


def _item_evidence(item: SpellingMarkup, field_name: str) -> list[dict[str, Any]]:
    evidence = [dict(e) for e in item.evidence if e.get("field") == field_name]
    if evidence:
        return evidence
    return [{"code": None, "page": None, "quote": (item.reason or "").strip()}] if item.reason else []


def _correct_existing(
    db: Session,
    meter_type: MeterMarketType,
    mod: MeterMarketModification,
    item: SpellingMarkup,
    now: datetime,
    has_code_dictionary: bool = False,
) -> bool:
    """Написание — ровно эта модификация, а расшифровка даёт другой интерфейс/исполнение. Правит
    строку по структурированному справочнику/прежним заметкам или при «н/д»; ручную характеристику
    `characteristics.apply_attribute` не перезаписывает в любом случае."""

    if item.confidence.strip().lower() != "high":
        return False
    changes = []
    has_analyst_codes = has_code_dictionary or bool(meter_type.code_notes)
    interface = _interface(item.interface)
    if _known(interface) and interface != mod.interface and (has_analyst_codes or not _known(mod.interface)):
        previous = mod.interface
        applied = characteristics.apply_attribute(
            db=db,
            modification=mod,
            field_name="interface",
            value=interface,
            source=characteristics.AttributeSource.AI.value,
            status=characteristics.AttributeReviewStatus.PENDING.value,
            reason=(item.reason or "").strip(),
            evidence=_item_evidence(item, "interface"),
            confidence=item.confidence,
            only_if_unknown=not has_analyst_codes,
        )
        if applied:
            changes.append(f"интерфейс «{previous or 'н/д'}» → «{interface}»")
    design = _design(item.design)
    if design != "nd" and mod.design == "nd":
        applied = characteristics.apply_attribute(
            db=db,
            modification=mod,
            field_name="design",
            value=design,
            source=characteristics.AttributeSource.AI.value,
            status=characteristics.AttributeReviewStatus.PENDING.value,
            reason=(item.reason or "").strip(),
            evidence=_item_evidence(item, "design"),
            confidence=item.confidence,
            only_if_unknown=True,
        )
        if applied:
            changes.append(f"исполнение «н/д» → «{DESIGN_LABELS.get(design, design)}»")
    if not changes:
        return False
    note = f"ИИ по расшифровке кодов ({now:%d.%m.%Y}): {', '.join(changes)}; {(item.reason or '').strip()}"
    mod.comment = (f"{mod.comment}\n{note}" if mod.comment else note)[:1000]
    return True


def apply_answer(
    db: Session,
    meter_type: MeterMarketType,
    spellings: list[dict[str, Any]],
    answer: MarkupAnswer,
    *,
    recheck: bool = False,
    has_code_dictionary: bool = False,
    code_entries: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Привязывает написания по ответу модели; новые модификации заводит в справочник. `recheck` —
    уже привязанные (не вручную) написания переносятся, если расшифровка дала другую модификацию.
    Имя с током/напряжением/классом точности — не модификация (`_name_parameters`): написание остаётся как было."""

    stats = {"mapped": 0, "created": 0, "skipped": 0, "corrected": 0}
    by_id = {s["id"]: s for s in spellings}
    mods = db.scalars(select(MeterMarketModification).where(MeterMarketModification.type_id == meter_type.id)).all()
    by_id_mod = {m.id: m for m in mods}
    # Полные обозначения вместо модификаций (раздел 172) — не цель привязки: ни по id, ни по имени.
    raw_ids = naming.junk_ids(db, [meter_type.id])
    by_key = {modification_key(m.name): m for m in mods if m.id not in raw_ids}
    own_ids = {m.id for m in mods if m.id not in raw_ids}
    existed = set(own_ids)
    now = datetime.now(timezone.utc)
    for item in answer.items:
        spelling = by_id.pop(item.id, None)
        if spelling is None:
            continue  # модель выдумала id или повторила написание
        if item.confidence.strip().lower() == "low":
            stats["skipped"] += 1
            current_mod = db.get(MeterMarketModification, spelling["current"]) if spelling.get("current") else None
            if current_mod is not None:
                for field_name in ("phase", "design", "interface"):
                    if not _known(getattr(current_mod, field_name)):
                        characteristics.mark_unresolved(
                            db,
                            current_mod,
                            field_name,
                            source=characteristics.AttributeSource.AI.value,
                            reason=(item.reason or "ИИ не смог однозначно расшифровать обозначение").strip(),
                            confidence="low",
                        )
            continue
        target: MeterMarketModification | None = None
        if item.modification_id is not None and item.modification_id in own_ids:
            target = db.get(MeterMarketModification, item.modification_id)
            # 09.12.2026 (раздел 173): интерфейс — свойство написания. Раньше привязку к строке с другим
            # интерфейсом отбрасывали (сведённая «G4/G3»), и модель заводила запись ради канала
            # («НАРТИС-И300 SP31 RF ZigBee»); теперь написание идёт к своей модификации, а канал — ему самому.
        elif item.name.strip():
            name = re.sub(r"\s+", " ", item.name).strip()[:500]
            target = by_key.get(modification_key(name))
            if target is None and _foreign_modification(db, meter_type, name):
                stats["skipped"] += 1
                continue
            if target is None and (extra := _name_problems(name, spelling, meter_type, list(mods), code_entries, raw_ids)):
                logger.info(f"Разметка ИИ {meter_type.mit_number}: «{name}» — не имя модификации ({', '.join(extra)}), пропущено")
                stats["skipped"] += 1
                continue
            if target is not None and _correct_existing(db, meter_type, target, item, now, has_code_dictionary):
                stats["corrected"] += 1
            if target is None:
                verdict = item.smart_890.strip().lower()
                confidence = {"high": "высокая", "medium": "средняя"}.get(item.confidence.strip().lower(), "средняя")
                reason = (item.reason or "").strip()
                phase = item.phase.strip().replace("ф", "") if item.phase else ""
                target = MeterMarketModification(
                    type_id=meter_type.id,
                    name=name,
                    phase=f"{phase}ф" if phase in ("1", "3") else None,
                    design=_design(item.design),
                    interface=_interface(item.interface),
                    mpi_years=meter_type.mpi_years,
                    comment=f"Заведено ИИ по структуре условного обозначения ({now:%d.%m.%Y}): {reason}"[:1000],
                    smart_890={"yes": True, "no": False}.get(verdict),
                    smart_890_source="ai",
                    smart_890_note=(f"[уверенность: {confidence}] {reason}" if verdict in ("yes", "no") else reason)[:500]
                    or None,
                    smart_890_at=now,
                )
                db.add(target)
                db.flush()
                for field_name, value in (
                    ("phase", target.phase),
                    ("design", target.design),
                    ("interface", target.interface),
                    ("mpi_years", target.mpi_years),
                    ("smart_890", target.smart_890),
                ):
                    if value is None or (field_name == "design" and value == "nd"):
                        continue
                    characteristics.apply_attribute(
                        db,
                        target,
                        field_name,
                        value,
                        source=characteristics.AttributeSource.AI.value,
                        status=characteristics.AttributeReviewStatus.PENDING.value,
                        reason=reason,
                        evidence=_item_evidence(item, field_name),
                        confidence=item.confidence,
                    )
                by_key[modification_key(name)] = target
                own_ids.add(target.id)
                stats["created"] += 1
                _remember_why(db, "mod", meter_type.id, modification_key(name), item.reason, item.confidence)
        if target is None:
            stats["skipped"] += 1
            continue
        _spelling_interface(db, meter_type.id, spelling, item, target, recheck)
        if target.id == spelling.get("current"):
            continue  # перепроверка подтвердила привязку
        current_mod = by_id_mod.get(spelling.get("current")) if spelling.get("current") in existed else None
        if current_mod is not None and target.id in existed and _same_execution(current_mod, target):
            # Текущая запись подходит не хуже предложенной (те же фаза, исполнение, интерфейс): модель при
            # перепроверке выбирала из двух подходящих более длинную — в предпросмотре это выглядело
            # переименованием без пользы для отчёта (раздел 172).
            continue
        _remember_why(db, "variant", meter_type.id, spelling["norm_key"], item.reason, item.confidence)
        # Все неразмеченные написания типа с тем же ключом — туда же (опечатки одного исполнения);
        # при перепроверке — и привязанные не вручную.
        scope = "mapped_by IS DISTINCT FROM 'manual'" if recheck else "modification_id IS NULL"
        result = db.execute(
            sql_text(
                "UPDATE meter_market_variants SET modification_id = :m, mapped_by = :by "
                f"WHERE type_id = :t AND {scope} AND (id = :v OR norm_key = :k)"
            ),
            {"m": target.id, "by": MappedBy.AI.value, "t": meter_type.id, "v": spelling["id"], "k": spelling["norm_key"]},
        )
        stats["mapped"] += result.rowcount or 0
    db.flush()
    return stats


def _cell_user_text(
    meter_type: MeterMarketType,
    modifications: list[MeterMarketModification],
    tasks: list[dict[str, Any]],
    description: str | None,
    code_entries: list[dict[str, Any]] | None = None,
    lessons: str | None = None,
) -> str:
    """Только недостающие ячейки и контекст для них, без запроса полной строки."""

    needed = {task["spelling"].get("current") for task in tasks}
    modifications = [mod for mod in modifications if mod.id in needed]
    unique_spellings = list({task["spelling"]["id"]: task["spelling"] for task in tasks}.values())
    excerpt = characteristics.relevant_description(description, max_chars=CELL_DESCRIPTION_CHARS) if description else None
    text = _user_text(meter_type, modifications, unique_spellings, excerpt, code_entries, lessons)
    fields = sorted({task["field"] for task in tasks})
    current = {mod.id: mod.name for mod in modifications}
    lines = [text, "", f"Заполни ТОЛЬКО эти ячейки: {', '.join(fields)}", "Ячейки (id; field; написание; модификация):"]
    for task in tasks:
        spelling = task["spelling"]
        lines.append(
            f"- id={spelling['id']}; field={task['field']}; {spelling['raw']}; "
            f"{current.get(spelling.get('current'), 'не привязано')}"
        )
    return "\n".join(lines)


def _missing_cells(db: Session, spellings: list[dict[str, Any]], modifications: list[MeterMarketModification]) -> list[dict[str, Any]]:
    by_id = {mod.id: mod for mod in modifications}
    reviews = characteristics.attributes_for(db, [mod.id for mod in modifications]) if modifications else {}
    tasks = []
    seen: set[tuple[int, str]] = set()
    for spelling in spellings:
        modification = by_id.get(spelling.get("current"))
        if modification is None:
            continue
        metadata = reviews.get(modification.id, {})
        for field in CELL_FIELDS:
            key = (modification.id, field)
            if key in seen:
                continue
            value = getattr(modification, field)
            unknown = value in characteristics.UNKNOWN_VALUES or metadata.get(field, {}).get("status") == "unresolved"
            if unknown:
                tasks.append({"spelling": spelling, "field": field})
                seen.add(key)
    return tasks


def _apply_mapping_answer(
    db: Session,
    meter_type: MeterMarketType,
    spellings: list[dict[str, Any]],
    answer: MappingAnswer,
    *,
    recheck: bool,
    code_entries: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Лёгкая привязка без запроса атрибутов; значения добираются затем по ячейкам."""

    stats = {"mapped": 0, "created": 0, "skipped": 0}
    by_id = {spelling["id"]: spelling for spelling in spellings}
    modifications = db.scalars(select(MeterMarketModification).where(MeterMarketModification.type_id == meter_type.id)).all()
    raw_ids = naming.junk_ids(db, [meter_type.id])
    by_key = {modification_key(mod.name): mod for mod in modifications if mod.id not in raw_ids}
    own_ids = {mod.id for mod in modifications if mod.id not in raw_ids}
    for item in answer.items:
        spelling = by_id.get(item.id)
        if spelling is None:
            continue
        if item.confidence.strip().lower() == "low":
            stats["skipped"] += 1
            continue
        target = None
        if item.modification_id is not None and item.modification_id in own_ids:
            target = db.get(MeterMarketModification, item.modification_id)
        elif item.name.strip():
            name = re.sub(r"\s+", " ", item.name).strip()[:500]
            target = by_key.get(modification_key(name))
            if target is None and _name_problems(name, spelling, meter_type, list(modifications), code_entries, raw_ids):
                stats["skipped"] += 1
                continue
            if target is None and not _foreign_modification(db, meter_type, name):
                target = MeterMarketModification(
                    type_id=meter_type.id,
                    name=name,
                    comment=f"Привязка ИИ по обозначению: {(item.reason or '').strip()}"[:1000],
                )
                db.add(target)
                db.flush()
                by_key[modification_key(name)] = target
                own_ids.add(target.id)
                stats["created"] += 1
                _remember_why(db, "mod", meter_type.id, modification_key(name), item.reason, item.confidence)
        if target is None:
            stats["skipped"] += 1
            continue
        if target.id != spelling.get("current"):
            _remember_why(db, "variant", meter_type.id, spelling["norm_key"], item.reason, item.confidence)
        spelling["current"] = target.id
        scope = "mapped_by IS DISTINCT FROM 'manual'" if recheck else "modification_id IS NULL"
        result = db.execute(
            sql_text(
                "UPDATE meter_market_variants SET modification_id = :m, mapped_by = :by "
                f"WHERE type_id = :t AND {scope} AND (id = :v OR norm_key = :k)"
            ),
            {"m": target.id, "by": MappedBy.AI.value, "t": meter_type.id, "v": spelling["id"], "k": spelling["norm_key"]},
        )
        stats["mapped"] += result.rowcount or 0
    db.flush()
    return stats


def _cell_value(field: str, value: str) -> Any:
    if field == "phase":
        return value if value in ("1ф", "3ф") else None
    if field == "design":
        return _design(value)
    if field == "interface":
        return _interface(value)
    if field == "mpi_years":
        match = re.search(r"\d+", value or "")
        return int(match.group()) if match else None
    if field == "smart_890":
        return {"yes": True, "no": False}.get(value.strip().lower())
    return None


def _cell_evidence(item: CellItem) -> list[dict[str, Any]]:
    evidence = []
    for entry in item.evidence[:CELL_EVIDENCE_LIMIT]:
        evidence.append({**entry, "quote": str(entry.get("quote") or "")[:CELL_QUOTE_CHARS]})
    return evidence


def _apply_cell_answer(
    db: Session,
    meter_type: MeterMarketType,
    tasks: list[dict[str, Any]],
    answer: CellAnswer,
) -> dict[str, int]:
    """Применяет ответ только к запрошенным ячейкам; остальные поля строки не меняются."""

    stats = {"corrected": 0, "skipped": 0}
    expected = {(task["spelling"]["id"], task["field"]): task for task in tasks}
    modifications = {
        mod.id: mod
        for mod in db.scalars(
            select(MeterMarketModification).where(MeterMarketModification.type_id == meter_type.id)
        ).all()
    }
    for item in answer.items:
        key = (item.id, item.field)
        task = expected.get(key)
        if task is None:
            continue
        modification = modifications.get(task["spelling"].get("current"))
        if modification is None:
            continue
        if item.confidence.strip().lower() == "low":
            characteristics.mark_unresolved(
                db,
                modification,
                item.field,
                source=characteristics.AttributeSource.AI.value,
                reason=(item.reason or "ИИ не смог определить значение ячейки").strip(),
                confidence="low",
            )
            stats["skipped"] += 1
            continue
        value = _cell_value(item.field, item.value)
        if value is None or (item.field == "design" and value == "nd") or (item.field == "interface" and value == "н/д"):
            characteristics.mark_unresolved(
                db,
                modification,
                item.field,
                source=characteristics.AttributeSource.AI.value,
                reason=(item.reason or "ИИ не смог определить значение ячейки").strip(),
                confidence=item.confidence,
            )
            stats["skipped"] += 1
            continue
        changed = characteristics.apply_attribute(
            db,
            modification,
            item.field,
            value,
            source=characteristics.AttributeSource.AI.value,
            status=characteristics.AttributeReviewStatus.PENDING.value,
            reason=(item.reason or "").strip(),
            evidence=_cell_evidence(item),
            confidence=item.confidence,
            only_if_unknown=True,
        )
        if changed:
            stats["corrected"] += 1
    db.flush()
    return stats


def _pending(
    db: Session, type_id: int, min_count: int, since: datetime | None = None, *, recheck: bool = False
) -> list[dict[str, Any]]:
    """Неразмеченные написания типа — по одному на ключ, самые массовые первыми. `since` — только
    появившиеся после этой отметки: ночное задание не переспрашивает модель о написаниях, по
    которым она уже не уверена (они ждут человека в «Разметить»). `recheck` — и привязанные не
    вручную (`current` — их текущая модификация)."""

    scope = "{v}.mapped_by IS DISTINCT FROM 'manual'" if recheck else "{v}.modification_id IS NULL"
    rows = db.execute(
        sql_text(
            "SELECT DISTINCT ON (v.norm_key) v.id, v.raw, v.norm_key, v.modification_id AS current, x.c AS count "
            "FROM meter_market_variants v "
            "JOIN (SELECT v2.norm_key, coalesce(sum(mv.count), 0) AS c FROM meter_market_variants v2 "
            "      LEFT JOIN meter_verification_monthly mv ON mv.variant_id = v2.id "
            f"      WHERE v2.type_id = :t AND {scope.format(v='v2')} GROUP BY 1) x ON x.norm_key = v.norm_key "
            f"WHERE v.type_id = :t AND {scope.format(v='v')} AND x.c >= :n "
            + ("AND v.created_at >= :s " if since else "")
            + "ORDER BY v.norm_key, v.id"
        ),
        {"t": type_id, "n": min_count, "s": since},
    ).mappings().all()
    return sorted((dict(r) for r in rows), key=lambda r: -int(r["count"]))


def markup_type(
    db: Session,
    meter_type: MeterMarketType,
    *,
    min_count: int = 1,
    since: datetime | None = None,
    recheck: bool = False,
    include_modifications: bool = False,
    cell_mode: bool = False,
    on_progress: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict[str, int]:
    """`on_progress(готово_пачек, всего_пачек)` — для полосы прогресса задания (08.12.2026): у МИРТЕК-32-РУ
    ~25 пачек по минуте, и счётчик «Обработано 1 из 4 типов» по десять минут стоял на месте.

    Пачки идут к модели по `PARALLEL` одновременно; подсказка новой пачке собирается, когда она уходит,
    — с модификациями, которые успели завести уже вернувшиеся. `should_stop()` проверяется перед каждой
    новой пачкой: «Остановить» не ждёт конца типа (раньше — до 25 минут на МИРТЕК-32-РУ)."""

    stats = {"mapped": 0, "created": 0, "skipped": 0, "corrected": 0, "failed": 0, "script": 0}
    manual_codes = load_code_entries(db, meter_type.id)
    lessons = edits.lessons_block(db, meter_type.id)  # правки аналитика с причинами (раздел 160)
    has_manual_codes = bool(manual_codes)
    script_recheck = recheck and not cell_mode
    if recheck:
        # Уборка полных обозначений (раздел 172): их написания — к записи аналитика, до разметки ИИ.
        stats["merged"] = naming.merge(db, [meter_type.id])["merge_variants"]
    stats["mapped"] += remap_auto(db, meter_type.id)
    db.commit()
    full_description = characteristics.description_text(db, meter_type)
    stats["script"] += characteristics.apply_script_to_type(db, meter_type, full_description, recheck=script_recheck)
    db.commit()
    spellings = _pending(db, meter_type.id, min_count, since, recheck=recheck)
    if include_modifications:
        covered = {s.get("current") for s in spellings}
        direct = db.scalars(
            select(MeterMarketModification).where(MeterMarketModification.type_id == meter_type.id)
        ).all()
        for mod in direct:
            if mod.id in covered or (mod.phase and mod.design != "nd" and _known(mod.interface)):
                continue
            spellings.append({"id": -mod.id, "raw": mod.name, "norm_key": modification_key(mod.name), "current": mod.id, "count": 0})
    if not spellings:
        return stats
    description = (
        characteristics.relevant_description(
            full_description,
            max_chars=fit_chars(db, 30_000, reserved=14_000),
        )
        if full_description
        else None
    )
    chunks = [spellings[start : start + CHUNK] for start in range(0, len(spellings), CHUNK)]

    def chunk_steps(chunk: list[dict[str, Any]]) -> Generator[dict[str, Any], Any, None]:
        """Одна пачка написаний. Запрос к модели — `yield` (аргументы `run_structured`), ответ приходит
        обратно; всё, что пишет в базу, идёт в главном потоке между запросами. Перед каждым `yield` —
        `commit()`: пока пачка ждёт модель, сбой соседней откатывает только свой шаг. Счёт — сразу в
        `stats`: ячейки, сохранённые до сбоя следующего запроса пачки, учтены."""

        def add(part: dict[str, int]) -> None:
            for key, value in part.items():
                stats[key] = stats.get(key, 0) + value

        mods = db.scalars(
            select(MeterMarketModification)
            .where(MeterMarketModification.type_id == meter_type.id)
            .order_by(MeterMarketModification.name)
        ).all()
        # Полные обозначения вместо модификаций модель не видит: «имена пиши так же, как у заведённых» делало
        # их образцом, и она заводила новые «…-230-5-100A-…» (раздел 172).
        raw_ids = naming.junk_ids(db, [meter_type.id])
        mods = [mod for mod in mods if mod.id not in raw_ids]
        current_ids = {spelling.get("current") for spelling in chunk}
        current_mods = [mod for mod in mods if mod.id in current_ids]
        mods = (current_mods + [mod for mod in mods if mod.id not in current_ids])[:PROMPT_MODIFICATIONS_LIMIT]
        if cell_mode:
            unmapped = [spelling for spelling in chunk if spelling.get("current") is None]
            if unmapped:
                db.commit()
                mapping_answer = yield dict(
                    system_prompt=MAPPING_SYSTEM_PROMPT,
                    user_text=_user_text(meter_type, list(mods), unmapped, description, manual_codes, lessons),
                    response_model=MappingAnswer,
                    temperature=0.0,
                    max_output_tokens=4_000,
                    fallback_on_length=True,
                )
                add(_apply_mapping_answer(db, meter_type, unmapped, mapping_answer, recheck=recheck, code_entries=manual_codes))
                db.commit()
                if not has_manual_codes:
                    add({"script": characteristics.apply_script_to_type(db, meter_type, full_description, recheck=script_recheck)})
                mods = db.scalars(
                    select(MeterMarketModification)
                    .where(MeterMarketModification.type_id == meter_type.id)
                    .order_by(MeterMarketModification.name)
                ).all()
            tasks = _missing_cells(db, chunk, list(mods))
            for task_start in range(0, len(tasks), CELL_TASKS_LIMIT):
                task_chunk = tasks[task_start : task_start + CELL_TASKS_LIMIT]
                db.commit()
                cell_answer = yield dict(
                    system_prompt=CELL_SYSTEM_PROMPT,
                    user_text=_cell_user_text(meter_type, list(mods), task_chunk, description, manual_codes, lessons),
                    response_model=CellAnswer,
                    temperature=0.0,
                    max_output_tokens=CELL_MAX_OUTPUT_TOKENS,
                    fallback_on_length=True,
                )
                add(_apply_cell_answer(db, meter_type, task_chunk, cell_answer))
                # Следующий сбой не отменяет уже полученные ячейки этой пачки написаний.
                db.commit()
        else:
            db.commit()
            answer = yield dict(
                system_prompt=SYSTEM_PROMPT,
                user_text=_user_text(meter_type, list(mods), chunk, description, manual_codes, lessons),
                response_model=MarkupAnswer,
                temperature=0.0,
                fallback_on_length=True,
            )
            add(apply_answer(
                db, meter_type, chunk, answer, recheck=recheck, has_code_dictionary=has_manual_codes,
                code_entries=manual_codes,
            ))
        if not has_manual_codes:
            add({"script": characteristics.apply_script_to_type(db, meter_type, full_description, recheck=script_recheck)})
        db.commit()

    # Запросы — в потоках, у каждого своя сессия на движке (настройки модели, учёт токенов); база
    # песочницы — одно соединение, его трогает только главный поток. Без движка (тесты: всё в одной
    # транзакции) — по одному запросу прямо здесь, порядок тот же.
    engine = _model_engine(db) if PARALLEL > 1 else None
    workers = PARALLEL if engine is not None else 1
    executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="markup") if engine is not None else None
    queue = deque(chunks)
    active: dict[Future[Any], tuple[int, Generator[dict[str, Any], Any, None]]] = {}
    order = 0
    finished = 0
    output_limit_failures = 0
    stop = False

    def submit(request: dict[str, Any]) -> Future[Any]:
        if executor is not None:
            # Свой снимок contextvars на запрос: пользователь, задача, выбранная модель (`ai_context`).
            return executor.submit(contextvars.copy_context().run, _ask_model, engine, request)
        future: Future[Any] = Future()
        try:
            future.set_result(run_structured(db, **request))
        except BaseException as exc:  # noqa: BLE001 - отдаём пачке так же, как из потока
            future.set_exception(exc)
        return future

    def advance(seq: int, steps: Generator[dict[str, Any], Any, None], answer: Any = None,
                error: BaseException | None = None) -> None:
        """Довести пачку до следующего запроса (и отправить его) или до конца."""

        nonlocal finished, output_limit_failures, stop
        try:
            request = steps.throw(error) if error is not None else steps.send(answer)
        except StopIteration:
            output_limit_failures = 0
        except (AiNotConfiguredError, AiQuotaExceededError):
            # Ключа нет, отклонён или лимит исчерпан — следующие пачки упадут так же; ночное
            # задание не должно сотню раз писать одну и ту же ошибку в журнал ИИ.
            db.rollback()
            raise
        except Exception as exc:  # noqa: BLE001 - сбой одной пачки не должен ронять остальные
            db.rollback()
            stats["failed"] += 1
            logger.warning(f"Разметка ИИ: тип {meter_type.mit_number} не размечен: {exc}")
            if "оборван по лимиту токенов" in str(exc).lower():
                output_limit_failures += 1
                if output_limit_failures >= OUTPUT_LIMIT_FAILURES_STOP:
                    stats["stopped"] = 1
                    stop = True
            else:
                output_limit_failures = 0
        else:
            active[submit(request)] = (seq, steps)
            return
        finished += 1
        if on_progress:
            on_progress(finished, len(chunks))

    if on_progress:
        on_progress(0, len(chunks))
    try:
        while queue or active:
            while not stop and queue and len(active) < workers:
                if should_stop is not None and should_stop():
                    stop = True
                    stats["cancelled"] = 1
                    break
                order += 1
                advance(order, chunk_steps(queue.popleft()))
            if not active:
                break
            ready, _ = wait(list(active), return_when=FIRST_COMPLETED)
            for future in sorted(ready, key=lambda f: active[f][0]):
                seq, steps = active.pop(future)
                error = future.exception()
                if error is not None and not isinstance(error, Exception):
                    raise error  # JobCancelled, KeyboardInterrupt — не сбой пачки, а остановка
                advance(seq, steps, None if error is not None else future.result(), error)
    finally:
        for _, steps in active.values():
            steps.close()
        if executor is not None:
            # Уже ушедшие запросы дойдут сами (учёт токенов пишут своей сессией), ждать их незачем.
            executor.shutdown(wait=False, cancel_futures=True)
    return stats


def _model_engine(db: Session) -> Engine | None:
    """Движок для параллельных запросов: у песочницы — внешний (`outside_bind`), иначе — свой. Соединение
    (тестовая транзакция) делить между потоками нельзя — тогда последовательно."""

    bind = db.info.get("outside_bind") or db.get_bind()
    return bind if isinstance(bind, Engine) else None


def _ask_model(engine: Engine, request: dict[str, Any]) -> Any:
    with Session(bind=engine) as session:
        return run_structured(session, **request)

def run(
    db: Session,
    *,
    mit_numbers: list[str] | None = None,
    min_count: int = 1,
    since: datetime | None = None,
    recheck: bool = False,
    cell_mode: bool = False,
    preview_run_id: int | None = None,
    auto_fill: bool = False,
) -> dict[str, int]:
    """Размечает неразмеченные написания типов отчёта (или только `mit_numbers`; `since` — только
    новые написания, так зовёт ночное задание; `recheck` — расшифровать заново и привязанные).

    `preview_run_id` — каждый тип в песочнице, итог — предложения запуска (раздел 161); `auto_fill` — пустое
    заполнить сразу, перезапись оставить на предпросмотр (ночное задание)."""

    query = select(MeterMarketType).where(MeterMarketType.in_report.is_(True))
    if mit_numbers:
        query = query.where(MeterMarketType.mit_number.in_(mit_numbers))
    pending_types = set(
        db.execute(
            sql_text(
                "SELECT DISTINCT type_id FROM meter_market_variants WHERE "
                + ("mapped_by IS DISTINCT FROM 'manual'" if recheck else "modification_id IS NULL")
                + (" AND created_at >= :s" if since else "")
            ),
            {"s": since},
        ).scalars()
    )
    total = {"types": 0, "mapped": 0, "created": 0, "skipped": 0, "corrected": 0, "failed": 0, "script": 0}
    for meter_type in db.scalars(query.order_by(MeterMarketType.mit_number)).all():
        if meter_type.id not in pending_types:
            continue
        total["types"] += 1
        try:
            if preview_run_id is not None:
                from app.services import meter_market_proposals as proposals

                type_id = meter_type.id
                done = proposals.preview(
                    db,
                    preview_run_id,
                    [type_id],
                    lambda session: markup_type(
                        session, session.get(MeterMarketType, type_id), min_count=min_count, since=since,
                        recheck=recheck, cell_mode=cell_mode,
                    ),
                    auto_fill=auto_fill,
                )
                db.commit()
            else:
                done = markup_type(db, meter_type, min_count=min_count, since=since, recheck=recheck, cell_mode=cell_mode)
        except (AiNotConfiguredError, AiQuotaExceededError) as exc:
            logger.warning(f"Разметка ИИ остановлена: {exc}")
            total["failed"] += 1
            total["stopped"] = 1
            break
        for key, value in done.items():
            total[key] = total.get(key, 0) + value
        if done.get("stopped"):
            total["stopped"] = 1
            break
    return total


if __name__ == "__main__":
    from app.db.session import SessionLocal

    usage = "python -m app.services.meter_market_markup run [--types 61544-15,87229-22] [--min-count N] [--recheck]"
    if len(sys.argv) < 2 or sys.argv[1] != "run":
        raise SystemExit(usage)

    def _arg(flag: str) -> str | None:
        if flag not in sys.argv:
            return None
        position = sys.argv.index(flag)
        if position + 1 >= len(sys.argv):
            raise SystemExit(usage)
        return sys.argv[position + 1]

    selected = [x.strip() for x in (_arg("--types") or "").split(",") if x.strip()] or None
    with SessionLocal() as session:
        print(
            run(
                session,
                mit_numbers=selected,
                min_count=int(_arg("--min-count") or 1),
                recheck="--recheck" in sys.argv,
            )
        )
