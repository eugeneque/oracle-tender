"""ИИ-разметка неразмеченных написаний «Рынка ПУ» по структуре условного обозначения
(замечание аналитика 12.11.2026: «НЕВА МТ 114 AS E4PC» — «нет данных — не размечено», хотя
описание типа даёт и исполнение, и интерфейс, и несоответствие ПП 890)."""

import uuid

from sqlalchemy import select, text

from app.models.meter_market import MeterMarketCodeEntry, MeterMarketModification, MeterMarketType, MeterMarketVariant
from app.services import meter_market_markup as markup
from app.services.meter_market_normalize import modification_key

DESCRIPTION = (
    "Титульный лист\nОписание средства измерений\nСчетчики однофазные многотарифные НЕВА МТ 1.\n"
    + "Общий текст описания. " * 200
    + "\nРисунок 1 – Структура условного обозначения\nТип корпуса: 1 – для крепления винтами; "
    "2 – для установки на рейку ТН 35\nВид измеряемой энергии: A – активная; 2AR – активная в прямом, "
    "обратном направлениях и реактивная\nТип интерфейса: O – без интерфейса удалённого доступа; E4 – интерфейс EIA 485"
)


def _type(db, mods):
    from app.models.manufacturer import Manufacturer

    code = f"9{uuid.uuid4().int % 10000:04d}-15"
    maker = Manufacturer(legal_name=f"АО «Тайпит {code}»", brand_name="Тайпит", is_mirtek=False)
    db.add(maker)
    db.flush()
    db.execute(
        text("INSERT INTO si_types (manufacturer_id, si_code, description_type_text) VALUES (:m, :c, :t)"),
        {"m": maker.id, "c": code, "t": DESCRIPTION},
    )
    meter_type = MeterMarketType(mit_number=code, notation="НЕВА МТ 1", in_report=True, mpi_years=16)
    db.add(meter_type)
    db.flush()
    created = []
    for name in mods:
        mod = MeterMarketModification(type_id=meter_type.id, name=name, phase="1ф", design="cabinet", interface="RS")
        db.add(mod)
        created.append(mod)
    db.flush()
    return meter_type, created


def _variant(db, type_id, raw):
    variant = MeterMarketVariant(type_id=type_id, raw=raw, norm_key=modification_key(raw))
    db.add(variant)
    db.flush()
    db.execute(
        text("INSERT INTO meter_verification_monthly (variant_id, month, count) VALUES (:v, '2026-07-01', 10)"),
        {"v": variant.id},
    )
    return variant


def test_excerpt_reaches_designation_structure(db_session):
    meter_type, _ = _type(db_session, [])
    excerpt = markup.designation_excerpt(db_session, meter_type.mit_number)
    assert "Описание средства измерений" in excerpt
    # Расшифровка дальше первых 2,5 тыс. знаков — окно вокруг неё всё равно попадает модели.
    assert "E4 – интерфейс EIA 485" in excerpt and "1 – для крепления винтами" in excerpt


def test_markup_creates_modification_and_maps_spellings(db_session, monkeypatch):
    meter_type, (mt115,) = _type(db_session, ["НЕBA MT 115 2AR E4"])
    a = _variant(db_session, meter_type.id, "НЕВА МТ 114 AS E4PC 5(60)A")
    b = _variant(db_session, meter_type.id, "НЕВА МТ 114 AS Е4 РС")
    bare = _variant(db_session, meter_type.id, "НЕВА МТ 1")
    known = _variant(db_session, meter_type.id, "НЕВА МТ 115 2AR2S E4PC 5(80)A")
    seen = {}

    def fake(db, *, system_prompt, user_text, response_model, temperature, **_):
        seen["text"] = user_text
        return response_model(
            items=[
                {"id": a.id, "name": "НЕВА МТ 114 AS E4PC", "phase": "1ф", "design": "cabinet", "interface": "RS",
                 "smart_890": "no", "confidence": "high", "reason": "114 — винты (шкаф); AS — только активная; E4 — EIA 485"},
                {"id": b.id, "name": "НЕВА МТ 114 AS Е4РС", "phase": "1ф", "design": "cabinet", "interface": "RS",
                 "smart_890": "no", "confidence": "high", "reason": "то же исполнение"},
                {"id": bare.id, "name": "НЕВА МТ 1", "confidence": "low", "reason": "без кодов"},
                {"id": known.id, "modification_id": mt115.id, "confidence": "high"},
                {"id": 10**9, "name": "выдумано", "confidence": "high"},
            ]
        )

    monkeypatch.setattr(markup, "run_structured", fake)
    stats = markup.markup_type(db_session, meter_type)

    assert "E4 – интерфейс EIA 485" in seen["text"] and "НЕBA MT 115 2AR E4" in seen["text"]
    assert stats["created"] == 1 and stats["mapped"] == 3 and stats["skipped"] == 1
    new = db_session.scalars(
        select(MeterMarketModification).where(
            MeterMarketModification.type_id == meter_type.id, MeterMarketModification.name == "НЕВА МТ 114 AS E4PC"
        )
    ).one()
    assert (new.phase, new.design, new.interface, new.smart_890, new.smart_890_source) == ("1ф", "cabinet", "RS", False, "ai")
    assert new.mpi_years == 16 and "шкаф" in new.comment
    for variant in (a, b):
        db_session.refresh(variant)
        # «Е4 РС» кириллицей — тот же ключ, что у заведённой модификации: одно исполнение, не два.
        assert (variant.modification_id, variant.mapped_by) == (new.id, "ai")
    db_session.refresh(known)
    # Шаблоны справочника аналитика — раньше модели: «115 2AR2S E4PC» нашёл шаблон «115 2AR E4».
    assert (known.modification_id, known.mapped_by) == (mt115.id, "auto")
    db_session.refresh(bare)
    assert bare.modification_id is None  # низкая уверенность — остаётся человеку


def test_markup_reports_progress_by_chunks(db_session, monkeypatch):
    """Полоса прогресса задания движется по пачкам внутри типа (08.12.2026): у МИРТЕК-32-РУ ~25 пачек по
    минуте, а счётчик «1 из 4 типов» стоял по десять минут. Сбой пачки прогресс не останавливает."""

    meter_type, _ = _type(db_session, [])
    for n in range(markup.CHUNK * 2 + 1):  # три пачки
        _variant(db_session, meter_type.id, f"НЕВА МТ 1{n:02d} AS O")
    calls = []

    def fake(db, *, response_model, **_):
        calls.append(1)
        if len(calls) == 2:
            raise ValueError("ответ не по схеме")
        return response_model(items=[])

    monkeypatch.setattr(markup, "run_structured", fake)
    seen = []
    stats = markup.markup_type(db_session, meter_type, on_progress=lambda step, steps: seen.append((step, steps)))
    assert seen == [(0, 3), (1, 3), (2, 3), (3, 3)]  # после каждой готовой пачки, и последней
    assert stats["failed"] == 1 and len(calls) == 3


def test_full_spelling_is_not_a_new_modification(db_session, monkeypatch):
    """08.12.2026: модель вернула name = всё написание поверителя («…-D17-2-A1R1-230-5-80А-ST-RS485-MOD-P2-B-D»),
    и предпросмотр предложил завести такую «модификацию» и перевести на неё 66 865 поверок. Имя с кодами тока,
    напряжения и класса точности («Расшифровка кодов» типа или вид «80А») не заводится, написание остаётся."""

    meter_type, (d172,) = _type(db_session, ["НЕВА МТ 1 D17-2"])
    for code, meaning in (("A1R1", "Класс точности: класс 1 и 1"), ("230", "Номинальное напряжение: 230 В"), ("5", "Базовый ток: 5 А")):
        db_session.add(MeterMarketCodeEntry(type_id=meter_type.id, code=code, meaning=meaning))
    db_session.flush()
    full = _variant(db_session, meter_type.id, "НЕВА-МТ-1-D17-2-A1R1-230-5-80А-ST-RS485-MOD-P2-B-D")
    fine = _variant(db_session, meter_type.id, "НЕВА МТ 1 D17-3 RS485")
    db_session.execute(
        text("UPDATE meter_market_variants SET modification_id = :m, mapped_by = 'auto' WHERE id = :v"),
        {"m": d172.id, "v": full.id},
    )

    def fake(db, *, response_model, **_):
        return response_model(items=[
            {"id": full.id, "name": "НЕВА-МТ-1-D17-2-A1R1-230-5-80А-ST-RS485-MOD-P2-B-D", "interface": "RS", "confidence": "high"},
            {"id": fine.id, "name": "НЕВА МТ 1 D17-3", "interface": "RS", "design": "din", "confidence": "high"},
        ])

    monkeypatch.setattr(markup, "run_structured", fake)
    stats = markup.markup_type(db_session, meter_type, recheck=True)
    names = set(db_session.scalars(select(MeterMarketModification.name).where(MeterMarketModification.type_id == meter_type.id)))
    assert names == {"НЕВА МТ 1 D17-2", "НЕВА МТ 1 D17-3"}
    assert stats["created"] == 1 and stats["skipped"] >= 1
    db_session.refresh(full)
    assert full.modification_id == d172.id  # прежняя привязка цела
    # Части обозначения типа и заведённых имён — не параметры, даже если совпали с кодом тока.
    assert markup._name_parameters("НЕВА МТ 1 D17-2 5", meter_type, [d172], [{"code": "5", "meaning": "Базовый ток: 5 А"}]) == ["5"]
    assert markup._name_parameters("НЕВА МТ 1 D17-2", meter_type, [d172], [{"code": "1", "meaning": "Базовый ток: 1 А"}]) == []


def test_run_stops_when_model_not_configured(db_session, monkeypatch):
    from app.services.ai_provider_service import AiNotConfiguredError

    meter_type, _ = _type(db_session, [])
    _variant(db_session, meter_type.id, "НЕВА МТ 124 AS O 230 5(60)A")
    calls = []

    def fake(db, **kwargs):
        calls.append(1)
        raise AiNotConfiguredError("ключ не задан")

    monkeypatch.setattr(markup, "run_structured", fake)
    stats = markup.run(db_session, mit_numbers=[meter_type.mit_number])
    assert stats["stopped"] == 1 and len(calls) == 1


def test_recheck_splits_grouped_modification_by_analyst_codes(db_session, monkeypatch):
    """Замечание 13.11.2026 (Тайпит): «НЕВА СТ221 …BCS-G3» привязан шаблоном к сведённой строке
    «G4/G3» — «GSM и RS», хотя G3 — NB-IoT (по РЭ). Перепроверка с расшифровкой кодов аналитика
    переносит написание в свою модификацию, ровную строку правит, ручную привязку не трогает."""

    meter_type, (group, g3e) = _type(db_session, ["НЕВА СТ221 G4/G3", "НЕВА СТ221 G3E"])
    meter_type.code_notes = "G3 — NB-IoT; G3E — NB-IoT и RS"
    g3 = _variant(db_session, meter_type.id, "НЕВА СТ221 2AR2S 29 BCS-G3")
    g4 = _variant(db_session, meter_type.id, "НЕВА СТ221 2AR2S 29 BCS-G4")
    exact = _variant(db_session, meter_type.id, "НЕВА СТ221 2AR2S 29 BCS-G3E")
    manual = _variant(db_session, meter_type.id, "НЕВА СТ221 G3 вручную")
    for variant, mod, by in ((g3, group, "auto"), (g4, group, "auto"), (exact, g3e, "auto"), (manual, group, "manual")):
        variant.modification_id, variant.mapped_by = mod.id, by
    db_session.flush()
    seen = {}

    def fake(db, *, system_prompt, user_text, response_model, temperature, **_):
        seen["text"] = user_text
        return response_model(
            items=[
                {"id": g3.id, "name": "НЕВА СТ221 G3", "phase": "1ф", "design": "din", "interface": "NB-IoT",
                 "smart_890": "yes", "confidence": "high", "reason": "G3 — NB-IoT по расшифровке аналитика"},
                {"id": g4.id, "modification_id": group.id, "interface": "RS", "confidence": "high"},
                {"id": exact.id, "name": "НЕВА СТ221 G3E", "interface": "NB-IoT и RS", "confidence": "high",
                 "reason": "G3E — NB-IoT и RS"},
            ]
        )

    monkeypatch.setattr(markup, "run_structured", fake)
    stats = markup.markup_type(db_session, meter_type, recheck=True)

    assert "G3 — NB-IoT" in seen["text"] and "сейчас: НЕВА СТ221 G4/G3" in seen["text"]
    assert "вручную" not in seen["text"]
    assert stats["created"] == 1 and stats["mapped"] == 1 and stats["corrected"] == 1
    for variant in (g3, g4, exact, manual):
        db_session.refresh(variant)
    new = db_session.get(MeterMarketModification, g3.modification_id)
    assert (new.name, new.interface, g3.mapped_by) == ("НЕВА СТ221 G3", "NB-IoT", "ai")
    assert g4.modification_id == group.id  # интерфейс противоречит строке — привязку не меняем
    db_session.refresh(g3e)
    assert exact.modification_id == g3e.id and g3e.interface == "RS, NB-IoT" and "RS» → «RS, NB-IoT" in g3e.comment
    assert (manual.modification_id, manual.mapped_by) == (group.id, "manual")


def test_structured_dictionary_drives_recheck_and_post_ai_script_does_not_overwrite(db_session, monkeypatch):
    """Новая пара «код — значение» главнее прежних заметок; после ответа ИИ описание повторно не применяется."""

    meter_type, (g3e,) = _type(db_session, ["НЕВА СТ221 G3E"])
    meter_type.code_notes = "G3E — GSM и RS"
    db_session.add(MeterMarketCodeEntry(type_id=meter_type.id, code="G3E", meaning="NB-IoT и RS-485"))
    variant = _variant(db_session, meter_type.id, "НЕВА СТ221 G3E")
    variant.modification_id, variant.mapped_by = g3e.id, "auto"
    db_session.flush()
    seen = {}
    script_calls = []
    original_script = markup.characteristics.apply_script_to_type

    def tracked_script(*args, **kwargs):
        script_calls.append(1)
        return original_script(*args, **kwargs)

    def fake(db, *, system_prompt, user_text, response_model, temperature, **_):
        seen["system"] = system_prompt
        seen["text"] = user_text
        return response_model(items=[{
            "id": variant.id,
            "name": "НЕВА СТ221 G3E",
            "interface": "NB-IoT и RS",
            "confidence": "high",
            "reason": "G3E — NB-IoT и RS-485 по ручному справочнику",
            "evidence": [{"field": "interface", "code": "G3E", "quote": "NB-IoT и RS-485"}],
        }])

    monkeypatch.setattr(markup.characteristics, "apply_script_to_type", tracked_script)
    monkeypatch.setattr(markup, "run_structured", fake)
    stats = markup.markup_type(db_session, meter_type, recheck=True)

    assert "Ручной справочник расшифровки кодов (НАИВЫСШИЙ ПРИОРИТЕТ)" in seen["text"]
    assert "G3E — NB-IoT и RS-485" in seen["text"] and "Прежняя расшифровка" in seen["text"]
    assert "НАИВЫСШИЙ ПРИОРИТЕТ" in seen["system"]
    assert stats["corrected"] == 1 and len(script_calls) == 1
    db_session.refresh(g3e)
    assert g3e.interface == "RS, NB-IoT"


def test_chunks_go_to_model_in_parallel(db_session, monkeypatch):
    """08.12.2026: пачки уходят к модели по `PARALLEL` одновременно (МИРТЕК — ~45 пачек по 10–45 с), запись в
    базу — в главном потоке. Новая пачка видит модификации, заведённые вернувшимися: одна и та же новая
    модификация из двух пачек заводится один раз."""

    import threading
    import time

    from app.db.session import engine

    meter_type, _ = _type(db_session, [])
    spellings = [_variant(db_session, meter_type.id, f"НЕВА МТ 1{n:02d} AS O") for n in range(markup.CHUNK * 5)]
    lock = threading.Lock()
    state = {"now": 0, "max": 0, "threads": set()}

    def fake(db, *, response_model, user_text, **_):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
            state["threads"].add(threading.get_ident())
        time.sleep(0.15)
        with lock:
            state["now"] -= 1
        ids = [s.id for s in spellings if f"id={s.id}; {s.raw};" in user_text]
        return response_model(items=[{"id": i, "name": "НЕВА МТ 1 AS O", "confidence": "high", "interface": "без интерфейса",
                                      "reason": "O — без интерфейса"} for i in ids])

    monkeypatch.setattr(markup, "run_structured", fake)
    monkeypatch.setattr(markup, "_model_engine", lambda db: engine)
    started = time.monotonic()
    stats = markup.markup_type(db_session, meter_type, cell_mode=False)
    elapsed = time.monotonic() - started
    assert state["max"] == markup.PARALLEL and len(state["threads"]) > 1
    assert elapsed < 5 * 0.15 * 0.8  # пять пачек последовательно — 0,75 с
    names = db_session.scalars(select(MeterMarketModification.name).where(MeterMarketModification.type_id == meter_type.id)).all()
    assert names == ["НЕВА МТ 1 AS O"] and stats["created"] == 1
    assert stats["mapped"] == len(spellings) and stats["failed"] == 0


def test_stop_between_chunks(db_session, monkeypatch):
    """«Остановить» не ждёт конца типа: новые пачки не уходят, начатые доходят."""

    meter_type, _ = _type(db_session, [])
    for n in range(markup.CHUNK * 4):
        _variant(db_session, meter_type.id, f"НЕВА МТ 1{n:02d} AS O")
    calls = []

    def fake(db, *, response_model, **_):
        calls.append(1)
        return response_model(items=[])

    monkeypatch.setattr(markup, "run_structured", fake)
    stats = markup.markup_type(db_session, meter_type, cell_mode=False, should_stop=lambda: len(calls) >= 2)
    assert len(calls) == 2 and stats.get("cancelled") == 1


def test_model_reason_reaches_preview(db_session, monkeypatch):
    """Подсказка «Почему» у предложения (08.12.2026): объяснение модели к привязке написания и к новой
    модификации доходит до предпросмотра; у привязки по шаблону — своё объяснение."""

    from app.services import meter_market_proposals as proposals

    meter_type, (mt115,) = _type(db_session, ["НЕВА МТ 115 2AR E4"])
    a = _variant(db_session, meter_type.id, "НЕВА МТ 114 AS E4PC 5(60)A")
    b = _variant(db_session, meter_type.id, "НЕВА МТ 115 особое")

    def fake(db, *, response_model, **_):
        return response_model(items=[
            {"id": a.id, "name": "НЕВА МТ 114 AS E4PC", "phase": "1ф", "design": "cabinet", "interface": "RS",
             "confidence": "high", "reason": "114 — корпус под винты; у заведённых нет кода AS"},
            {"id": b.id, "modification_id": mt115.id, "confidence": "medium", "reason": "115 и E4 совпадают с заведённой"},
        ])

    monkeypatch.setattr(markup, "run_structured", fake)
    run = proposals.start_run(db_session, kind="markup", label="тест", user_id=None)
    proposals.preview(db_session, run.id, [meter_type.id],
                      lambda s: markup.markup_type(s, s.get(MeterMarketType, meter_type.id), cell_mode=False))
    items = {i["label"]: i for t in proposals.listing(db_session, run_id=run.id)["types"]
             for g in t["groups"] for i in g["items"] if i["kind"] in ("mapping", "mod_new")}
    assert items["НЕВА МТ 114 AS E4PC 5(60)A"]["why"] == "114 — корпус под винты; у заведённых нет кода AS"
    assert items["НЕВА МТ 114 AS E4PC 5(60)A"]["why_by"] == "ai"
    assert items["НЕВА МТ 115 особое"]["why"] == "115 и E4 совпадают с заведённой"
    assert items["НЕВА МТ 115 особое"]["why_confidence"] == "medium"
    assert items["НЕВА МТ 114 AS E4PC"]["why"].startswith("114 — корпус")  # новая модификация
