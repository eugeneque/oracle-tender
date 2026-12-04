"""Замечания аналитика по МИРТЕК 04.12.2026 («комментарии 04.12.26.docx», раздел 155) — строки со скриншотов."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import text

from app.services import meter_market_code_decoder as decoder
from app.services import meter_market_dictionary as dictionary
from app.services import meter_market_interface as iface
from app.services import meter_market_report as report
from app.services import meter_market_rules as rules
from app.services.meter_market_normalize import modification_key

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
FULL = json.loads((VERSIONS / "data" / "0124_code_dictionary.json").read_text(encoding="utf-8"))
TABLE = iface.parse_table(iface.MIRTEK_INTERFACE_CODES)


def _book(mit_number: str) -> decoder.Codebook:
    return decoder.codebook([tuple(e) for e in FULL[mit_number]] + list(iface.MIRTEK_ANALYST_CODES))


def _label(mit_number: str, raw: str) -> str | None:
    found = iface.decode_with_codebook(raw, _book(mit_number), TABLE)
    return (found or iface.decode(raw, TABLE)).label


@pytest.mark.parametrize(
    ("mit_number", "raw", "label"),
    [
        # «RF433/1-2400/2 — это RF+ZigBee, аналогично RF433/1-2400/3»
        ("61891-15", "МИРТЕК-12-РУ-SP1-A1R1-230-5-60A-ST-RF433/1-RF2400/2-HKMOQ1V3", "RF, ZigBee"),
        ("61891-15", "МИРТЕК-12-РУ-SP1-A1R1-230-5-60A-ST-RF433/1-RF24002-P2-HKMOQ1V3", "RF, ZigBee"),
        ("61891-15", "МИРТЕК-12-РУ-SP1-A1R1-230-5-60A-ST-RF433/1-RF24003-HKMOQ1V3", "RF, ZigBee"),
        ("61891-15", "МИРТЕК-12-РУ-SP1-A1R1-230-5-60A-ST-RF433/1-2400/2-P2-HKMOQ1V3-D", "RF, ZigBee"),
        ("61891-15", "МИРТЕК-12-РУ-SP1-A1R1-230-5-60A-ST-RF433/1-RF2400/3-PF/1-HKMOQ1V3", "RF, PLC, ZigBee"),
        # «Интерфейс 2400/2 для ПУ МИРТЕК — ZigBee»
        ("61891-15", "МИРТЕК-12-PY-W9-A1R1-230-5-60A-ST-RF2400/2-P2-HKLMOV3-D", "ZigBee"),
        # «RF2400/6-MOD — это Bluetooth + mod» (исправлено 04.12.2026 утром, раздел 154)
        ("61891-15", "МИРТЕК-12-РУ-D17-2-A1R1-230-5-80A-ST-RF2400/6-MOD/2-P1-B-D-F", "Bluetooth, mod"),
        # «G/5 — NbIoT», «RS485-G/5 — это NB-IoT и RS», «RS485-mod — это RS, MOD» — у 32-РУ таблицы не было
        ("65634-16", "МИРТЕК-32-РУ-D37-A0.5R1-230-5-10A-T-RS485-G/5-P2-HLMOQ2V3Z-D", "RS, NB-IoT"),
        ("65634-16", "МИРТЕК-32-РУ-D37-2-A1R1-230-5-100A-T-RS485-MOD-P2-B-D", "RS, mod"),
        # без кода интерфейса — «н/д», а не интерфейс модификации («додумывает»)
        ("65634-16", "исп. МИРТЕК-32-РУ-W32-A1R1-230-5-100A", "н/д"),
        ("65634-16", "МИРТЕК-32-р-РУ-W32-A0", "н/д"),
        ("65634-16", "Миртек-32-РУ-D37-A1.R1", "н/д"),
        ("65634-16", "МИРТЕК-32-РУ D37-2 5-100", "н/д"),
        ("65634-16", "Без модификации", "н/д"),
    ],
)
def test_mirtek_interfaces(mit_number, raw, label):
    assert _label(mit_number, raw) == label


@pytest.mark.parametrize(
    ("raw", "own", "expected"),
    [
        ("МИРТЕК-32-РУ-D37-2-A1R1-230-5-100A-T-RS485-MOD-P2-B-D", "61891-15", "65634-16"),
        ("Миртек-32-РУ-W32", "61891-15", "65634-16"),
        ("Миртек -32-РУ-D37-A1.R1", "61891-15", "65634-16"),
        ("МИРТЕК-212-РУ-W9-A1R1-230-5-80A-ST-G/5-P2-HKLMOV3-D", "65634-16", "67662-17"),
        ("МИРТЕК-12-РУ-D17-A1R1-230-5-80A-ST-RS485-MOD-P2-HKLMOQ1V4-D", "65634-16", "61891-15"),
        ("МИРТЕК-12-РУ-W2", "61891-15", None),  # свой тип
        ("МИРТЕК-32-РУ-W32", "11111-11", None),  # не тип МИРТЕК
        ("W32-A1R1", "61891-15", None),
    ],
)
def test_named_type(raw, own, expected):
    found = decoder.named_type(raw, own)
    assert (found.mit_number if found else None) == expected


# ── База: пересчёт написаний ───────────────────────────────────────────────────────────────


@pytest.fixture()
def mirtek(db_session):
    db = db_session
    maker = db.execute(text("INSERT INTO meter_market_manufacturers (name) VALUES ('МИРТЕК') RETURNING id")).scalar()
    types = {}
    for mit, notation in (("61891-15", "МИРТЕК-12-РУ"), ("65634-16", "МИРТЕК-32-РУ"), ("67662-17", "МИРТЕК-212-РУ")):
        types[mit] = db.execute(
            text("INSERT INTO meter_market_types (mit_number, notation, title, manufacturer_id, in_report, review_status) "
                 "VALUES (:n, :o, 'Счетчики', :m, true, 'included') RETURNING id"),
            {"n": mit, "o": notation, "m": maker},
        ).scalar()
        for code, meaning in FULL[mit]:
            db.execute(text("INSERT INTO meter_market_code_entries (type_id, code, meaning) VALUES (:t, :c, :m)"),
                       {"t": types[mit], "c": code, "m": meaning})
    db.flush()
    return types


def _mod(db, type_id, name, phase, interface, smart=None):
    return db.execute(
        text("INSERT INTO meter_market_modifications (type_id, name, phase, design, interface, smart_890, smart_890_source) "
             "VALUES (:t, :n, :p, 'nd', :i, :s, CASE WHEN :s IS NULL THEN NULL ELSE 'ai' END) RETURNING id"),
        {"t": type_id, "n": name, "p": phase, "i": interface, "s": smart},
    ).scalar()


def _variant(db, type_id, raw, mod):
    return db.execute(
        text("INSERT INTO meter_market_variants (type_id, raw, norm_key, modification_id, mapped_by) "
             "VALUES (:t, :r, :k, :m, 'ai') RETURNING id"),
        {"t": type_id, "r": raw, "k": modification_key(raw), "m": mod},
    ).scalar()


def _row(db, variant_id):
    return db.execute(
        text(f"SELECT {report.INTERFACE_SQL} AS interface, {report.DESIGN_SQL} AS design, {report.PHASE_SQL} AS phase, "
             f"{report.SMART_SQL} AS smart, {report.SMART_SOURCE_SQL} AS smart_source "
             "FROM meter_market_variants v LEFT JOIN meter_market_modifications m ON m.id = v.modification_id "
             "WHERE v.id = :v"),
        {"v": variant_id},
    ).mappings().one()


def test_foreign_type_designations_and_no_code(mirtek, db_session):
    db = db_session
    t12, t32, t212 = mirtek["61891-15"], mirtek["65634-16"], mirtek["67662-17"]
    # модификации заведены под чужим ГРСИ с ошибочным типом ПУ — так в справочнике у аналитика
    d37_mod = _mod(db, t12, "МИРТЕК-32-РУ D37-2", "1ф", "RS, mod")
    d37 = _variant(db, t12, "МИРТЕК-32-РУ-D37-2-A1R1-230-5-100A-T-RS485-MOD-P2-B-D", d37_mod)
    w32_existing = _mod(db, t32, "МИРТЕК-32-РУ W32", "3ф", "NB-IoT и RS", smart=True)
    w32 = _variant(db, t12, "Миртек-32-РУ-W32", _mod(db, t12, "МИРТЕК-32-РУ W32", "1ф", None))
    w9 = _variant(db, t32, "МИРТЕК-212-РУ-W9-A1R1-230-5-80A-ST-G/5-P2-HKLMOV3-D",
                  _mod(db, t32, "МИРТЕК-212-РУ W9", "3ф", "GSM"))
    short = _variant(db, t32, "исп. МИРТЕК-32-РУ-W32-A1R1-230-5-100A", w32_existing)
    none = _variant(db, t32, "Без модификации", _mod(db, t32, "МИРТЕК-32-РУ", "3ф", None, smart=True))

    # «надо отнести ПУ к верному номеру СИ»
    assert rules.apply_foreign_types(db.connection()) == 3
    assert rules.apply_foreign_types(db.connection()) == 0
    where = lambda v: tuple(db.execute(text(
        "SELECT v.type_id, m.type_id FROM meter_market_variants v JOIN meter_market_modifications m "
        "ON m.id = v.modification_id WHERE v.id = :v"), {"v": v}).one())
    assert where(d37) == (t32, t32)  # модификация переехала вместе с написанием
    assert where(w9) == (t212, t212)
    assert db.execute(text("SELECT modification_id FROM meter_market_variants WHERE id = :v"), {"v": w32}).scalar() == w32_existing

    iface.apply_mirtek_codes(db.connection())
    iface.apply_mirtek_analyst_codes(db.connection())
    rules.apply_mirtek_protocol(db.connection())

    # «D37 — 3-фазный ПУ, исполнение DIN-рейка» (тип ПУ — по справочнику типа; модификация с ошибочным 1ф)
    row = _row(db, d37)
    assert (row["interface"], row["design"], row["phase"], row["smart"], row["smart_source"]) == (
        "RS, mod", "din", "3ф", True, "rule")
    assert _row(db, w9)["phase"] == "1ф"  # 212-РУ однофазный, у модификации под 32-РУ было «3ф»
    assert (_row(db, w32)["phase"], _row(db, w32)["design"], _row(db, w32)["interface"]) == ("3ф", "cabinet", "н/д")
    # 212-РУ: W9 — шкафное, G/5 — NB-IoT
    assert (_row(db, w9)["design"], _row(db, w9)["interface"]) == ("cabinet", "NB-IoT")
    # без кода интерфейса — «н/д», а не «NB-IoT и RS» модификации; неполное обозначение — «соответствует»
    assert (_row(db, short)["interface"], _row(db, short)["smart"]) == ("н/д", True)
    # «Без модификации»: интерфейс «н/д»; ПП 890 — «соответствует» по правилу с объяснением, а не «да» модификации
    row = _row(db, none)
    assert (row["interface"], row["smart"], row["smart_source"]) == ("н/д", True, "rule")
    assert iface.apply_mirtek_analyst_codes(db.connection()) == 0


def test_named_type_codebook_before_move(mirtek, db_session):
    """До переноса (нового типа ещё нет в базе или поверка только загружена) — справочник типа из обозначения."""

    db = db_session
    t12 = mirtek["61891-15"]
    d37 = _variant(db, t12, "МИРТЕК-32-РУ-D37-2-A1R1-230-5-100A-T-RS485-MOD-P2-B-D",
                   _mod(db, t12, "МИРТЕК-32-РУ D37-2", "1ф", "RS, mod"))
    iface.apply_interface_codes(db.connection(), [mirtek["65634-16"]])  # правка справочника 32-РУ — и написания под 12-РУ
    assert (_row(db, d37)["design"], _row(db, d37)["phase"]) == ("din", "3ф")


def test_manual_smart_same_as_ai_value_is_kept(mirtek, db_session):
    """«Пыталась внести изменения вручную, но они не сохраняются»: «нет» вручную поверх «нет» от ИИ оставляло
    источник `ai`, и правило по обозначению продолжало показывать «да»."""

    db = db_session
    t12 = mirtek["61891-15"]
    mod_id = _mod(db, t12, "МИРТЕК-12-РУ W9 RF", "1ф", "RF", smart=False)
    variant = _variant(db, t12, "МИРТЕК-12-РУ-W9-A1R1-230-5-80A-S-RF433/1-P2-HKLMOV3-D", mod_id)
    rules.apply_mirtek_protocol(db.connection())
    assert _row(db, variant)["smart"] is True  # по написанию: есть P2 и D

    from app.models.meter_market import MeterMarketModification

    dictionary.update_modification(db, db.get(MeterMarketModification, mod_id), {"smart_890": False})
    row = _row(db, variant)
    assert (row["smart"], row["smart_source"]) == (False, "manual")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("исп. M2M-3T 5(10)", "89846-23"),
        ("М2М-3T-5(10)", "89846-23"),
        ("М2М-1-5(80)", None),  # свой тип
        # «M2M-1С» (95882-25) и «М2М-1S» (свой) — поверители путают С и S, модель общая: не переносим
        ("M2M-1С-5(80)-RF", None),
        ("М2М-1S-5(80)", None),
        ("М2М-35(10)", None),  # за «М2М-3» вплотную цифра — не модель
        ("ТЕ1000", None),  # «ТЕ1» другого производителя здесь не ищется, а за моделью цифра
        ("Милур 107", None),  # модель у двух ГРСИ — не переносим
    ],
)
def test_model_target_other_manufacturers(raw, expected):
    types = {
        1: ("79474-20", "М2М-1 и М2М-1S"), 2: ("95882-25", "M2M-1С"), 3: ("89846-23", "M2M-3T"), 6: ("79481-20", "М2М-3"),
        4: ("81364-21", "Милур 107"), 5: ("76141-19", "Милур 107"),
    }
    models: dict[str, set[int]] = {}
    for type_id, (_, notation) in types.items():
        for key in rules._notation_models(notation):
            models.setdefault(key, set()).add(type_id)
    found = rules.model_target(raw, 1, models)
    assert (types[found][0] if found else None) == expected


def test_foreign_types_other_manufacturer(db_session):
    db = db_session
    maker = db.execute(text("INSERT INTO meter_market_manufacturers (name) VALUES ('Ленэлектро') RETURNING id")).scalar()
    le2, le3 = (
        db.execute(text("INSERT INTO meter_market_types (mit_number, notation, title, manufacturer_id, in_report) "
                        "VALUES (:n, :o, 'Счетчики', :m, true) RETURNING id"), {"n": n, "o": o, "m": maker}).scalar()
        for n, o in (("82119-21", "ЛЕ-2"), ("71336-18", "ЛЕ-3"))
    )
    wrong = _variant(db, le2, "ЛЕ-3 5(100) RS", _mod(db, le2, "ЛЕ-3", "1ф", "RS"))
    own = _variant(db, le2, "ЛЕ-2 5(80)", _mod(db, le2, "ЛЕ-2", "1ф", "RS"))
    assert rules.apply_foreign_types(db.connection()) == 1
    type_of = lambda v: db.execute(text("SELECT type_id FROM meter_market_variants WHERE id = :v"), {"v": v}).scalar()
    assert (type_of(wrong), type_of(own)) == (le3, le2)
    # модификация переехала, тип ПУ не трогали (для других производителей фазность по номеру СИ не известна)
    assert db.execute(text("SELECT type_id, phase FROM meter_market_modifications WHERE name = 'ЛЕ-3'")).one() == (le3, "1ф")
