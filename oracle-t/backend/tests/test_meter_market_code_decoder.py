"""Справочник расшифровки кодов — источник интерфейса написаний и расшифровки в детализации (раздел 144)."""

from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text

from app.services import meter_market_code_decoder as decoder
from app.services import meter_market_dictionary as dictionary
from app.services import meter_market_explain as explain
from app.services import meter_market_interface as iface
from app.services import meter_market_report as report
from app.services.meter_market_normalize import modification_key
from tests.test_meter_market_characteristics import COLLEAGUE_CASES

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _migration(name: str):
    path = next(VERSIONS.glob(f"{name}*.py"))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIX = _migration("0126")
PRELOADED = _migration("0123").ENTRIES
FULL = json.loads((VERSIONS / "data" / "0124_code_dictionary.json").read_text(encoding="utf-8"))


def _book(mit_number: str) -> decoder.Codebook:
    entries = [tuple(e) for e in FULL.get(mit_number) or PRELOADED[mit_number]]
    entries = [(c, FIX.FOBOS3_W_NEW if m == FIX.FOBOS3_W_OLD else m) for c, m in entries]
    return decoder.codebook(entries)


def _channels(raw: str, mit_number: str) -> set[str]:
    return {c for hit in decoder.interface_hits(raw, _book(mit_number)) for c in hit.channels}


@pytest.mark.parametrize("number,raw,phase,design,channels", COLLEAGUE_CASES)
def test_colleague_examples_by_code_dictionary(number, raw, phase, design, channels):
    """21 пример «Телематические решения и МиР» (27.11.2026) — по справочнику, без описания типа."""

    mit = "66753-17" if raw.startswith("ФОБОС 1") else "66754-17" if raw.startswith("ФОБОС 3") else "61678-15"
    assert _channels(raw, mit) == channels


def test_letter_position_is_respected():
    # «E» после функций у МИР — наружная установка, не Ethernet; «С» в «МИР С-04» — не CAN.
    assert "Ethernet" not in _channels("МИР С-04.10-230-5(100)-GZ1B-KNQ-E-D", "61678-15")
    assert _channels("МИР С-04.10-230-5(100)", "61678-15") == set()


def test_nartis_dictionary_with_analyst_table():
    book, table = _book("86199-22"), iface.parse_table(iface.NARTIS_INTERFACE_CODES)
    raw = "НАРТИС-И100-SP1-2-A1R1-230-5-100A-ST-RF2400/2-RS485-P1-EHKMOQ1V3-D"
    decision = iface.decode_with_codebook(raw, book, table)
    assert decision.label == "RS, Bluetooth"  # точная строка аналитика RF2400/2 главнее «RF2400/n — 2400 МГц»
    assert "RS485 — Основной или дополнительный интерфейс RS-485" in decision.note
    violet = iface.decode_with_codebook("НАРТИС-И100-W113-2-A1R1-230-5-80A-ST-G/5-P1-EHKLMOQ1V3-D", book, table)
    assert violet.label == "NB-IoT"
    # 2400 МГц без номера модуля в таблице и без канала в справочнике — на согласование
    disputed = iface.decode_with_codebook("НАРТИС-И100-W113-2-A1R1-230-5-80A-ST-RF2400/3-P1", book, iface.CodeTable())
    assert disputed.label is None and "2400" in disputed.review
    # кода интерфейса нет — справочник не решает, остаётся правило таблицы («н/д»)
    assert iface.decode_with_codebook("НАРТИС-И100 -W113-2-A1R1-230-5-80A-S", book, table) is None


def test_exact_code_beats_family_mirtek():
    """Видео аналитика 04.12.2026: «2400/6 — Bluetooth», добавленное в «Расшифровку кодов» МИРТЕК-12-РУ,
    не применялось — семейство «RF2400/n» (длиннее шаблон) находилось раньше; «MOD» без номера не читался."""

    raw = "МИРТЕК-12-РУ-SP17-2-A1R1-230-5-100A-ST-RF2400/6-MOD-P2-B-D-F"
    table = iface.parse_table(iface.MIRTEK_INTERFACE_CODES)
    entries = [tuple(e) for e in FULL["61891-15"]]
    # с 04.12.2026 таблица каналов МИРТЕК сама знает «RF2400/6 = Bluetooth»; старая таблица без этой строки — RF
    assert iface.decode_with_codebook(raw, decoder.codebook(entries), table).label == "Bluetooth, mod"
    old_table = iface.parse_table(iface.MIRTEK_INTERFACE_CODES.replace("RF2400/6 = Bluetooth", ""))
    assert iface.decode_with_codebook(raw, decoder.codebook(entries), old_table).label == "RF, mod"
    table = old_table
    for code in ("2400/6", "RF2400/6"):  # аналитик вводит код и без «RF»
        book = decoder.codebook(entries + [(code, "Bluetooth")])
        assert iface.decode_with_codebook(raw, book, table).label == "Bluetooth, mod"
        # другие номера модуля по-прежнему по семейству
        other = iface.decode_with_codebook(raw.replace("RF2400/6", "RF2400/1"), book, table)
        assert other.label == "RF, mod"
    # без таблицы аналитика (МИРТЕК-32-РУ): точные коды справочника решают, «MOD/2» и «MOD» — mod
    book32 = decoder.codebook([tuple(e) for e in FULL["65634-16"]] + [("RF2400/1", "ZigBee"), ("RF2400/6", "Bluetooth")])
    assert _labels(book32, "МИРТЕК-32-РУ-SP37-2-A1R1-230-5-100A-T-RF2400/6-MOD/2-P1-B-D-F") == "Bluetooth, mod"
    assert _labels(book32, "МИРТЕК-32-РУ-SP31-A1R1-230-5-100A-T-RF433/1-RF2400/1-P2-HKMOQ1V3-D") == "RF, ZigBee"
    # ФОБОС M(n) «с возможностью установки сменного модуля связи» — «mod» (аналитик 07.12.2026)
    assert "mod" in _channels("ФОБОС 1 230В 5(80)А IQOG(4)LM(1)-C", "66753-17")
    assert "mod" not in _channels("ФОБОС 1 230В 5(80)А IQOG(4)L-C", "66753-17")


def _labels(book: decoder.Codebook, raw: str) -> str | None:
    return iface.decode_with_codebook(raw, book, iface.CodeTable()).label


def test_glued_suffixes_of_nartis_300():
    assert _channels("НАРТИС-300.153RA", "77263-20") == {"RS", "RF"}
    assert _channels("НАРТИС-300.253GAE", "77263-20") == {"RS", "GSM", "Ethernet"}
    assert _channels("Нартис 100.121RL", "77904-20") == {"RF"}


def test_channels_of_all_modifications():
    # «(все модификации) — RS-485 и Bluetooth» у НАРТИС-Р3 к коду ZB не добавляется (аналитик 14.12.2026, раздел 189)
    assert _channels("НАРТИС-Р3-М- 1010-400-100-ZB", "97367-25") == {"ZigBee"}
    assert _channels("НАРТИС-Р3", "97367-25") == set()


def test_decoding_lists_codes_in_order():
    text_ = decoder.decoding("МИР С-07.05S-230-5(10)-G2R-HQ-G-D", _book("61678-15"))
    lines = text_.splitlines()
    assert lines[0].startswith("05S — ") and any(l.startswith("G2 — ") for l in lines)
    assert len(lines) == len(set(lines))


# ── База: пересчёт и детализация ───────────────────────────────────────────────────────────


@pytest.fixture()
def mir(db_session):
    db = db_session
    maker = db.execute(text("INSERT INTO meter_market_manufacturers (name) VALUES ('НПО МИР') RETURNING id")).scalar()
    type_id = db.execute(
        text("INSERT INTO meter_market_types (mit_number, notation, title, manufacturer_id, in_report, review_status) "
             "VALUES ('61678-15', 'МИР С-04', 'Счетчики', :m, true, 'included') RETURNING id"),
        {"m": maker},
    ).scalar()
    mod = db.execute(
        text("INSERT INTO meter_market_modifications (type_id, name, phase, design, interface) "
             "VALUES (:t, 'МИР С-07', '3ф', 'din', 'RS') RETURNING id"),
        {"t": type_id},
    ).scalar()
    raw = "МИР С-07.05S-230-5(10)-G2R-HQ-G-D"
    variant = db.execute(
        text("INSERT INTO meter_market_variants (type_id, raw, norm_key, modification_id, mapped_by) "
             "VALUES (:t, :r, :k, :m, 'auto') RETURNING id"),
        {"t": type_id, "r": raw, "k": modification_key(raw), "m": mod},
    ).scalar()
    db.execute(text("INSERT INTO meter_verification_monthly (variant_id, month, count) VALUES (:v, '2026-08-01', 7)"),
               {"v": variant})
    db.flush()
    return {"type_id": type_id, "variant": variant}


def _interface(db, variant_id):
    return db.execute(text("SELECT interface FROM meter_market_variants WHERE id = :v"), {"v": variant_id}).scalar()


def test_dictionary_edit_recomputes_report_and_export(mir, db_session):
    db = db_session
    period = report.parse_period("quarter:2026-3", date(2026, 10, 1))
    assert _interface(db, mir["variant"]) is None  # справочника нет — отчёт берёт модификацию «RS»

    entry = dictionary.save_code_entry(db, {"code": "G2", "meaning": "Тип интерфейса — интерфейс сотовой связи GSM"},
                                       type_id=mir["type_id"])
    dictionary.save_code_entry(db, {"code": "R", "meaning": "Тип интерфейса — интерфейс RS-485"}, type_id=mir["type_id"])
    # справочник не отмечен проверенным: код («RS, GSM») расходится с модификацией («RS») — на согласование,
    # отчёт остаётся на модификации (раздел 158)
    assert _interface(db, mir["variant"]) is None
    review = db.execute(text("SELECT interface_review, interface_suggested FROM meter_market_variants WHERE id = :v"),
                        {"v": mir["variant"]}).one()
    assert review.interface_suggested == "RS, GSM" and "не проверена аналитиком" in review.interface_review
    assert dictionary.code_preview(db, mir["type_id"])["conflicts"]["verifications"] == 7
    dictionary.update_type(db, mir["type_id"], {"codes_confirmed": True})
    assert _interface(db, mir["variant"]) == "RS, GSM"
    interfaces = {r["key"]: r["count"] for r in report.overview(db, period, report.Filters())["interfaces"]}
    assert interfaces == {"RS, GSM": 7}

    result = explain.attach_decodings(db, explain.explain_overview(db, period, report.Filters()))
    position = result["positions"][0]
    assert "G2 — Тип интерфейса — интерфейс сотовой связи GSM" in position["decoding"]
    assert any("по справочнику расшифровки кодов" in r for r in position["rules"])
    workbook = explain.to_xlsx(result, "проверка")
    from io import BytesIO

    from openpyxl import load_workbook

    sheet = load_workbook(BytesIO(workbook)).worksheets[0]
    header = [c.value for c in sheet[4]]
    column = header.index("Расшифровка обозначения (справочник кодов)") + 1
    assert header[-1] == "Комментарии"
    assert "R — Тип интерфейса — интерфейс RS-485" in sheet.cell(row=5, column=column).value

    # без G2 группа «G2R» целиком не раскладывается — значение правила снято, отчёт снова берёт модификацию
    dictionary.delete_code_entry(db, entry.id)
    assert _interface(db, mir["variant"]) is None
    interfaces = {r["key"]: r["count"] for r in report.overview(db, period, report.Filters())["interfaces"]}
    assert interfaces == {"RS": 7}


# ── Исполнение и тип ПУ (раздел 145) ────────────────────────────────────────────────────────


@pytest.mark.parametrize("number,raw,phase,design,channels", COLLEAGUE_CASES)
def test_colleague_designs_by_code_dictionary(number, raw, phase, design, channels):
    """Где справочник исполнение определил, оно совпадает с ответом аналитика; где не определил — модификация."""

    mit = "66753-17" if raw.startswith("ФОБОС 1") else "66754-17" if raw.startswith("ФОБОС 3") else "61678-15"
    found, _ = decoder.attributes(raw, _book(mit))
    assert found is None or found.value == design, (raw, found)


def test_fobos_module_slot_keeps_design():
    """M(n) у ФОБОС даёт «mod» в интерфейсе (07.12.2026) и по-прежнему — исполнение корпуса."""

    assert decoder.attributes("ФОБОС 1 230В 5(80)А IQOG(2)LM(1)-C", _book("66753-17"))[0].value == "cabinet"
    assert decoder.attributes("ФОБОС 3 230В 5(100)А IQORT(16)LM-D", _book("66754-17"))[0].value == "cabinet"
    # справочник, исправленный аналитиком на сервере 07.12.2026: «M(n) — Счётчик исполнения Дин-рейка …»
    book = decoder.codebook([("M(n)", "Счётчик исполнения Дин-рейка с возможностью установки сменного модуля связи; "
                                      "n — номер модели корпуса"), ("G(4)", "Дополнительный интерфейс GSM (4G)")])
    assert decoder.attributes("230В 5(100)А G(4)M(1)-C", book)[0].value == "din"


def test_number_without_brackets():
    """«IQOG(2)LM1-C» — поверитель опустил скобки у «M(1)»: всё равно M(n), DIN и mod (замечание 08.12.2026).
    Без запасного чтения вся группа оставалась нерасшифрованной, и интерфейс брался из модификации без mod."""

    book = decoder.codebook([
        ("M(n)", "Счётчик исполнения Дин-рейка с возможностью установки сменного модуля связи; n — номер модели корпуса"),
        ("G(2)", "Дополнительный интерфейс GSM (2G)"), ("I", "Наличие контроля силы тока в нулевом проводе"),
        ("Q", "Счётчик измеряет показатели качества электроэнергии"), ("O", "Наличие оптического порта"),
        ("L", "Наличие реле нагрузки"), ("W", "Модификация без радиомодема (нет символа W — счётчик с радиомодемом NB-Fi)"),
        ("5(80)А", "Базовый ток 5 А (максимальный 80 А)"),
    ])
    for raw in ("230В 5(80)А IQOG(2)LM1-С", "230В 5(80)А IQOG2LM(1)-С"):
        assert [c.code for g in decoder.groups(raw, book) if g.text.startswith("IQ") for c in g.codes] == \
            ["I", "Q", "O", "G(2)", "L", "M(n)"], raw
        assert decoder.attributes(raw, book)[0].value == "din"
        channels = {ch for h in decoder.interface_hits(raw, book) for ch in h.channels}
        assert channels == {"GSM", "mod", "NB-Fi"}, raw
    # скобки у тока не трогаем: «5(80)А» без скобок — не ток
    assert not any(g.codes for g in decoder.groups("580А", book))


def test_confirm_codes_except_selected_variants(client, mir, db_session, admin_user):
    """«Верны все, кроме одной позиции» (аналитик 16.12.2026, раздел 201): отметка справочника без причины, у снятых
    обозначений — интерфейс модификации решением аналитика, и тогда причина обязательна."""

    from app.api.endpoints import meter_market as endpoints
    from app.schemas.meter_market import ConfirmCodesIn
    from app.services import meter_market_edits as edits

    db = db_session
    dictionary.save_code_entry(db, {"code": "G2", "meaning": "Тип интерфейса — интерфейс сотовой связи GSM"}, type_id=mir["type_id"])
    dictionary.save_code_entry(db, {"code": "R", "meaning": "Тип интерфейса — интерфейс RS-485"}, type_id=mir["type_id"])
    mod = db.execute(text("SELECT modification_id FROM meter_market_variants WHERE id = :v"), {"v": mir["variant"]}).scalar()
    raw = "МИР С-07.05S-57-5(10)-G2R-HQ-G-D"
    other = db.execute(
        text("INSERT INTO meter_market_variants (type_id, raw, norm_key, modification_id, mapped_by) "
             "VALUES (:t, :r, :k, :m, 'auto') RETURNING id"),
        {"t": mir["type_id"], "r": raw, "k": modification_key(raw), "m": mod},
    ).scalar()
    dictionary.reapply_codebook(db, mir["type_id"])
    conflicts = dictionary.code_preview(db, mir["type_id"])["conflicts"]
    assert {e["id"] for e in conflicts["examples"]} == {mir["variant"], other}

    with pytest.raises(edits.ReasonRequired):  # снята галочка — нужна причина (проверка до любых изменений)
        endpoints.post_confirm_codes(mir["type_id"], ConfirmCodesIn(keep_modification=[other]), db=db, user=admin_user)
    done = endpoints.post_confirm_codes(
        mir["type_id"], ConfirmCodesIn(keep_modification=[other], reason="по описанию типа G2R — только RS", reason_kind="rule_wrong"),
        db=db, user=admin_user,
    )
    assert done == {"id": mir["type_id"], "codes_confirmed": True, "kept_modification": 1}
    assert _interface(db, mir["variant"]) == "RS, GSM"  # отмеченное — по коду
    kept = db.execute(text("SELECT interface, interface_source FROM meter_market_variants WHERE id = :v"), {"v": other}).one()
    assert tuple(kept) == ("RS", "manual")  # снятое — модификация, решением аналитика
    # снятое больше не расходится с отчётом: при снятии отметки вернётся на согласование только отмеченное
    assert [e["id"] for e in dictionary.code_preview(db, mir["type_id"])["conflicts"]["examples"]] == [mir["variant"]]


def test_confirm_codes_needs_no_reason_when_all_correct(client, mir, db_session, admin_user):
    from app.api.endpoints import meter_market as endpoints
    from app.schemas.meter_market import ConfirmCodesIn

    db = db_session
    dictionary.save_code_entry(db, {"code": "G2", "meaning": "Тип интерфейса — интерфейс сотовой связи GSM"}, type_id=mir["type_id"])
    dictionary.save_code_entry(db, {"code": "R", "meaning": "Тип интерфейса — интерфейс RS-485"}, type_id=mir["type_id"])
    done = endpoints.post_confirm_codes(mir["type_id"], ConfirmCodesIn(), db=db, user=admin_user)
    assert done["codes_confirmed"] is True and done["kept_modification"] == 0
    assert _interface(db, mir["variant"]) == "RS, GSM"


def test_design_respects_letter_role():
    book = _book("61678-15")
    # E после функций — наружная установка (сплит); нет ни E, ни S — «внутренней установки на щит»
    assert decoder.attributes("МИР С-05.10-230-5(80)-Z1B-KNQ-E-D", book)[0].value == "split"
    assert decoder.attributes("МИР С-07.05S-230-5(10)-R-Q-D", book)[0].value == "cabinet"
    assert decoder.attributes("МИР С-07.05S-230-5(10)-RZ1B-Q-S-D", book)[0].value == "din"
    # «S2T2HQ» — функции: два слаботочных реле, два входа ТС, H, Q. S здесь реле, а не DIN-рейка, — шкафное
    # (аналитик 16.12.2026, раздел 201: «первое встречающееся S — реле, вторая S — DIN-рейка»)
    assert decoder.attributes("МИР С-07.05S-230-5(10)-RR-S2T2HQ-D", book)[0].value == "cabinet"
    for raw in ("МИР C-07.02S-57-5(10)-G2R-S2T2HQ-G-D", "МИР C-07.02S-57-5(10)-G2R-S2T2LQ-G-D",
                "МИР C-07.02S-57-5(10)-RR-S2T2HQ-D", "МИР C-07.02S-57-5(10)-RR-S2T2LQ-D", "МИР С-04.10-230-5(100)-R-S3T1-D"):
        assert decoder.attributes(raw, book)[0].value == "cabinet", raw
    for raw in ("МИР C-07.02S-57-5(10)-RRZ1B-S2T2LQ-SZ-D", "МИР C-07.02S-57-5(10)-RRZ1B-S2T2LQW-SZ-D"):
        assert decoder.attributes(raw, book)[0].value == "din", raw
    # количество не делает L (LPWAN/резервное питание) интерфейсом: серия интерфейсов — только «RR»
    assert _channels("МИР C-07.02S-57-5(10)-RR-S2T2LQ-D", "61678-15") == {"RS"}


def test_mir_module_digit_after_interface_letter():
    """«PZ1F» — PLC, ZigBee (модуль 1), радиоинтерфейс (аналитик 16.12.2026, раздел 201). Группа не раскладывалась, и
    интерфейсом становилась «E» наружной установки после функций — «Ethernet». Цифра после буквы интерфейса — исполнение
    модуля, раз справочник типа так пишет («G2 — … (цифра — исполнение модуля)»)."""

    book = decoder.codebook([
        ("P", "Тип интерфейса — интерфейс PLC; в протоколе обмена — протокол счётчиков НПО «МИР»"),
        ("Z", "Тип интерфейса — интерфейс ZigBee; в дополнительных функциях — разъём для внешней антенны ZigBee"),
        ("F", "Тип интерфейса — радиоинтерфейс; в дополнительных функциях — разъём для внешней антенны радиомодема"),
        ("G", "Тип интерфейса — интерфейс сотовой связи; в дополнительных функциях — разъём для внешней антенны"),
        ("R", "Тип интерфейса — интерфейс RS-485"), ("K", "Функции — силовое реле"), ("N", "Функции — контроль тока в нейтрали"),
        ("Q", "Функции — измерение показателей качества электроэнергии"),
        ("E", "Тип интерфейса — интерфейс Ethernet; в дополнительных функциях — счётчик наружной установки"),
        ("G2", "Тип интерфейса — интерфейс сотовой связи GSM (цифра — исполнение модуля)"),
    ])
    raw = "МИР С-05.10-230-5(80)-PZ1F-KNQ-E-D"
    assert {c for h in decoder.interface_hits(raw, book) for c in h.channels} == {"PLC", "ZigBee", "RF"}
    assert decoder.attributes(raw, book)[0].value == "split"
    assert {c for h in decoder.interface_hits("МИР С-07.05S-230-5(10)-GRPZ1F-S2T2LQ-G-D", book) for c in h.channels} == \
        {"GSM", "RS", "PLC", "ZigBee", "RF"}
    # без слова справочника про исполнение модуля цифра у кода интерфейса не читается
    plain = decoder.codebook([(c.code, c.meaning) for c in book.codes if c.code != "G2"])
    assert not any(g.codes for g in decoder.groups("X-PZ1F", plain) if g.text == "PZ1F")


def test_counted_codes_stay_narrow():
    """Цифра-количество читается только между буквами и без кодов только об интерфейсе (раздел 201): «R1», «M7» в
    конце группы — номер или опечатка, «A1R2» — класс A1 и непрочитанное «R2», «JPQ2VZ» у Энергомеры не даёт PLC."""

    book = decoder.codebook([
        ("S", "Функции — слаботочное реле; в дополнительных функциях — счётчик внутренней установки на DIN-рейку"),
        ("T", "Функции — вход ТС"), ("Q", "Функции — измерение показателей качества"), ("A1", "Класс точности 1"),
        ("R", "Дополнительные функции — защита от выкручивания винтов"), ("P", "Интерфейс — PLC"),
    ])
    assert [c.code for g in decoder.groups("X-S2T2Q", book) for c in g.codes] == ["S", "T", "Q"]
    for raw in ("X-R1", "X-A1R2", "X-PS2Q"):
        assert not any(g.counted for g in decoder.groups(raw, book)), raw


def test_nartis_design_from_body_codes():
    assert decoder.attributes("НАРТИС-И100-W112-2-A1R1-230-5-60A-ST-RS485", _book("86199-22"))[0].value == "cabinet"
    assert decoder.attributes("НАРТИС-И100-SP1-2-A1R1-230-5-100A-ST", _book("86199-22"))[0].value == "split"
    # «С» сразу после «Р1» — код (следом класс точности 1010), а не часть названия
    assert decoder.attributes("НАРТИС-Р1-С-1010-230-100-RS-BT", _book("97366-25"))[0].value == "split"


def test_phase_from_dictionary_ignores_modems():
    book = decoder.codebook([
        ("1", "Количество фаз — однофазный"),
        ("02", "Встраиваемый модуль (yy): модем PLC M-2.01.01 (однофазный)"),
    ])
    assert decoder.attributes("X-1-02", book)[1].value == "1ф"
    assert decoder.attributes("X-02", book)[1] is None


def test_design_drives_report_and_export(mir, db_session):
    db = db_session
    period = report.parse_period("quarter:2026-3", date(2026, 10, 1))
    dictionary.save_code_entry(db, {"code": "S", "meaning": "Функции — слаботочное реле; в дополнительных функциях — "
                                    "счётчик внутренней установки на DIN-рейку"}, type_id=mir["type_id"])
    dictionary.save_code_entry(db, {"code": "(нет символа E/S)", "meaning": "Счётчик внутренней установки на щит"},
                               type_id=mir["type_id"])
    dictionary.save_code_entry(db, {"code": "G2", "meaning": "Тип интерфейса — GSM"}, type_id=mir["type_id"])
    dictionary.save_code_entry(db, {"code": "R", "meaning": "Тип интерфейса — интерфейс RS-485"}, type_id=mir["type_id"])
    row = db.execute(text("SELECT design, design_note FROM meter_market_variants WHERE id = :v"), {"v": mir["variant"]}).one()
    assert row.design == "cabinet" and "нет символа E/S" in row.design_note  # «…-G2R-HQ-G-D»: ни E, ни S
    designs = {r["key"]: r["count"] for r in report.overview(db, period, report.Filters())["designs"]}
    assert designs == {"Шкафное": 7}  # модификация — DIN-рейка, справочник главнее
    position = explain.explain_overview(db, period, report.Filters())["positions"][0]
    assert position["design"] == "Шкафное"
    assert any(r.startswith("Исполнение: Шкафное — по справочнику расшифровки кодов") for r in position["rules"])
