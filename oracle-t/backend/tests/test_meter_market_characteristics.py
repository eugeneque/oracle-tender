"""Справочник приборов: разные оформления описаний СИ и проверка характеристик (27.11.2026)."""

from __future__ import annotations

import uuid

from sqlalchemy import select, text

from app.adapters.fgis import SiSearchResult
from app.models.meter_market import MeterMarketCodeEntry, MeterMarketManufacturer, MeterMarketModification, MeterMarketType, MeterMarketVariant
from app.services import meter_market_characteristics as characteristics
from app.services import meter_market_dictionary as dictionary
from app.services import meter_market_interface as interface_rules
from app.services import meter_market_sync

FOBOS_RAW = "ФОБОС 1 230В 5(80)А IQOG(2)LM(1)-C"
FOBOS_DESCRIPTION = """Лист № 1
Описание средства измерений
Счетчики электрической энергии статические однофазные ФОБОС 1
Лист № 6
Структура обозначения исполнений счетчиков
S(n) - счетчик исполнения «Сплит»
М(n) - счетчик шкафного исполнения с возможностью установки сменного модуля связи
W - модификация без радиомодема
нет символа W - счетчик c радиомодемом
O - наличие оптического порта
Q - счетчик измеряет показатели качества электроэнергии
I - наличие контроля силы переменного тока в нулевом проводе
""" + "Промежуточный текст. " * 600 + """
Лист № 11
Таблица 3 – Технические характеристики
Наличие дополнительных интерфейсов связи1, 2, 3:
– модификация R – RS-485, скорость, бит/с, не менее 9600
– модификация E** – Ethernet, скорость, Мбит/с, не менее 10
– модификация Wi – Wi-Fi, скорость, Мбит/с, не менее 1
– модификация G(1) – G(5), G(6) – GSM (GPRS, 2G, 3G, 4G, 5G),
NB-IoT соответственно -
Основные поддерживаемые протоколы обмена:
– по радиоинтерфейсу NB-Fi, СПОДЭС
"""

NARTIS_DESCRIPTION = """Лист № 1
Описание средства измерений
Счетчики электрической энергии однофазные многофункциональные «НАРТИС-12-МТ»
Лист № 2
Структура условного обозначения
W1 – для установки на щиток, модификация 1
D1 – для установки на DIN-рейку, модификация 1
Основной интерфейс
RS485 – интерфейс RS-485
RF2400/n – радиоинтерфейс 2400 МГц, где n – номер модификации модуля
Дополнительные интерфейсы
G/n – радиоинтерфейс GSM/GPRS, где n – номер модификации модуля
Поддерживаемые протоколы передачи данных
P1 – протокол DLMS/COSEM
"""


FOBOS3_DESCRIPTION = """Счетчики электрической энергии статические трехфазные ФОБОС 3
Структура обозначения исполнений счетчиков
S(n) - счетчик исполнения «Сплит»
М(n) - шкафного исполнения с возможностью установки сменного модуля связи
нет символа М - счетчик без возможности установки сменного модуля связи
W - модификация без радиомодема
нет символа W - счетчик c радиомодемом
Наличие дополнительных интерфейсов(1), (2), (3):
– модификация R – RS-485, скорость, бит/с, не менее 9600
– модификация E – Ethernet, скорость, Мбит/с, не менее 10
– модификация G(1) – G(5), G(6): GSM (GPRS, 2G, 3G, 4G, 5G),
NB-IoT соответственно -
Поддерживаемые протоколы обмена:
– по радиоинтерфейсу NB-Fi, СПОДЭС
"""

MIR_DESCRIPTION = """Счетчики электрической энергии типа МИР С-04, МИР С-05, МИР С-07
Счетчики МИР С-04 предназначены для непосредственного подключения к трехфазным цепям
Счетчики МИР С-05 предназначены для непосредственного подключения к однофазным цепям
Счетчики МИР С-07 предназначены для непосредственного подключения к трехфазным цепям
Протокол обмена
D – протокол DLMS/COSEM/СПОДЭС
Дополнительные функции
E – счетчик наружной установки
S – счетчик внутренней установки на DIN-рейку
Gn – интерфейс GSM
Rn – интерфейс RS-485
Pn – интерфейс PLC
En – интерфейс Ethernet
Zn – интерфейс ZigBee
Bn – интерфейс Bluetooth
Fn – радиоинтерфейс
"""

# Все 21 замечание из «27.11.26. Телематические решения и МиР.docx».
# M(n)/SM(n) у ФОБОС — «+ mod» (аналитик 07.12.2026; в примерах 27.11.2026 mod у них не было).
COLLEAGUE_CASES = [
    (1, "ФОБОС 1 230В 5(80)А IQORL(1)-C", "1ф", "cabinet", {"RS", "NB-Fi"}),
    (2, "ФОБОС 1 230В 5(80)А IQOG(2)LM(1)-C", "1ф", "cabinet", {"GSM", "NB-Fi", "mod"}),
    (3, "ФОБОС 3 T 230В 5(10)А IQORG(4)-A", "3ф", "cabinet", {"GSM", "RS", "NB-Fi"}),
    (4, "ФОБОС 3 230В 5(100)А IQORT(16)LM-D", "3ф", "cabinet", {"RS", "NB-Fi", "mod"}),
    (5, "ФОБОС 3 T 230В 5(10)А IQORLM-A", "3ф", "cabinet", {"RS", "NB-Fi", "mod"}),
    (6, "ФОБОС 3", "3ф", "nd", set()),
    (7, "ФОБОС 3 T 230В 5(10)А IQORT(16)L-A", "3ф", "cabinet", {"RS", "NB-Fi"}),
    (8, "МИР С-04.10-230-5(100)-GZ1B-KNQ-E-D", "3ф", "split", {"GSM", "ZigBee", "Bluetooth"}),
    (9, "МИР С-04.10-230-5(100)-PF-KNQ-E-D", "3ф", "split", {"RF", "PLC"}),
    (10, "МИР С-04.10-230-5(100)-G2R-KNQ-S-D", "3ф", "din", {"RS", "GSM"}),
    (11, "МИР С-05.10-230-5(100)-G5Z1B-KNQ-E-D", "1ф", "split", {"NB-IoT", "ZigBee", "Bluetooth"}),
    (12, "МИР С-05.10-230-5(100)-P2Z1B-KNQW-E-D", "1ф", "split", {"PLC", "ZigBee", "Bluetooth"}),
    (13, "МИР С-05.10-230-5(80)-PZF-KNQ-E-D", "1ф", "split", {"RF", "PLC", "ZigBee"}),
    (14, "МИР С-05.10-230-5(80)-Z1B-KNQ-E-D", "1ф", "split", {"ZigBee", "Bluetooth"}),
    (15, "МИР С-05.10-230-5(80)-GP-KNQ-D", "1ф", "cabinet", {"PLC", "GSM"}),
    (16, "МИР С-07.05S-230-5(10)-G2R-HQ-G-D", "3ф", "cabinet", {"RS", "GSM"}),
    # №17 в документе — шкафное; 30.11.2026 мы решили «DIN» (в группе есть S), аналитик 16.12.2026 подтвердила документ:
    # «S2T2HQ» — функции, S здесь слаботочное реле, DIN-рейка — S в дополнительных функциях (раздел 201)
    (17, "МИР С-07.05S-230-5(10)-RR-S2T2HQ-D", "3ф", "cabinet", {"RS"}),
    (18, "МИР С-07.05S-230-5(10)-R-Q-D", "3ф", "cabinet", {"RS"}),
    (19, "МИР С-07.05S-230-5(10)-RPZ1B-HQ-D", "3ф", "cabinet", {"RS", "PLC", "ZigBee", "Bluetooth"}),
    (20, "МИР С-07.05S-230-5(10)-G2RPZ1B-S2T2Q-SZG-D", "3ф", "din", {"RS", "PLC", "GSM", "ZigBee", "Bluetooth"}),
    (21, "МИР С-07.05S-230-5(10)-RZ1B-Q-S-D", "3ф", "din", {"RS", "ZigBee", "Bluetooth"}),
]


def test_all_colleague_examples_are_decoded_from_type_descriptions():
    for number, raw, phase, design, channels in COLLEAGUE_CASES:
        description = FOBOS_DESCRIPTION if raw.startswith("ФОБОС 1") else FOBOS3_DESCRIPTION if raw.startswith("ФОБОС 3") else MIR_DESCRIPTION
        attributes = characteristics.script_attributes(raw, description)
        assert attributes["phase"].value == phase, (number, raw, attributes)
        if design is None:
            assert "design" not in attributes, (number, raw, attributes)
        else:
            assert attributes["design"].value == design, (number, raw, attributes)
        actual = set(interface_rules.split_label(attributes["interface"].value)) if "interface" in attributes else set()
        assert actual == channels, (number, raw, attributes)
        if raw.startswith("МИР С-05"):
            assert attributes["smart_890"].value is True, (number, raw, attributes)


def _modification(db_session, raw=FOBOS_RAW, description=FOBOS_DESCRIPTION):
    code = f"9{uuid.uuid4().int % 10000:04d}-17"
    meter_type = MeterMarketType(mit_number=code, notation="ФОБОС 1", description_type_text=description)
    db_session.add(meter_type)
    db_session.flush()
    modification = MeterMarketModification(type_id=meter_type.id, name=raw)
    db_session.add(modification)
    db_session.flush()
    return meter_type, modification


def test_relevant_description_reaches_remote_interface_table():
    excerpt = characteristics.relevant_description(FOBOS_DESCRIPTION)
    assert "М(n) - счетчик шкафного" in excerpt
    assert "модификация G(1)" in excerpt and "NB-IoT соответственно" in excerpt


def test_fobos_script_decodes_parenthesized_codes_and_radio_modem():
    codes = interface_rules.parse_table(interface_rules.codes_from_description(FOBOS_DESCRIPTION))
    assert codes.exact["G(2)"].label == "GSM" and codes.exact["G(6)"].label == "NB-IoT"
    assert codes.exact["R"].label == "RS" and codes.exact["E"].label == "Ethernet"
    assert "O" not in codes.exact and "Q" not in codes.exact and "I" not in codes.exact

    attributes = characteristics.script_attributes(FOBOS_RAW, FOBOS_DESCRIPTION)
    assert attributes["phase"].value == "1ф"
    assert attributes["design"].value == "cabinet"
    assert attributes["interface"].value == "GSM, NB-Fi, mod"  # M(1) — сменный модуль (07.12.2026)
    assert attributes["design"].evidence[0]["page"] == "6"
    assert attributes["interface"].evidence[0]["page"] == "11"
    assert "нет символа W" in attributes["interface"].reason


def test_nartis_design_and_analyst_interface_table():
    raw = "НАРТИС-12-МТ-W1-A1R1-230-5-80A-ST-RS485-G/2-P1-D"
    assert characteristics.script_attributes(raw, NARTIS_DESCRIPTION)["design"].value == "cabinet"
    din = raw.replace("-W1-", "-D1-")
    assert characteristics.script_attributes(din, NARTIS_DESCRIPTION)["design"].value == "din"
    decision = interface_rules.decode(raw, interface_rules.parse_table(interface_rules.NARTIS_INTERFACE_CODES))
    assert decision.label == "RS, GSM" and decision.review is None


def test_script_wins_over_pending_ai_and_manual_is_protected(db_session):
    meter_type, modification = _modification(db_session)
    characteristics.apply_attribute(
        db_session,
        modification,
        "interface",
        "н/д",
        source="ai",
        status="pending",
        reason="Прежнее предложение ИИ",
    )
    assert characteristics.apply_script_to_type(db_session, meter_type) == 3
    assert (modification.phase, modification.design, modification.interface) == ("1ф", "cabinet", "GSM, NB-Fi, mod")
    metadata = characteristics.attributes_for(db_session, [modification.id])[modification.id]
    assert metadata["interface"]["source"] == "script" and metadata["interface"]["status"] == "confirmed"

    characteristics.apply_attribute(
        db_session, modification, "design", "din", source="ai", status="pending", reason="Новая догадка"
    )
    assert characteristics.confirm_attribute(db_session, modification, "design")
    characteristics.apply_attribute(
        db_session,
        modification,
        "design",
        "split",
        source="script",
        status="confirmed",
        only_if_unknown=True,
    )
    assert modification.design == "din"


def test_full_recheck_corrects_old_automatic_value_but_not_manual(db_session):
    meter_type, modification = _modification(db_session)
    characteristics.apply_attribute(
        db_session, modification, "design", "din", source="ai", status="confirmed", reason="Старая догадка"
    )
    assert characteristics.apply_script_to_type(db_session, meter_type, recheck=True) > 0
    assert modification.design == "cabinet"
    characteristics.apply_attribute(
        db_session, modification, "design", "din", source="manual", status="confirmed", reason="Решение аналитика"
    )
    characteristics.apply_script_to_type(db_session, meter_type, recheck=True)
    assert modification.design == "din"


def test_reject_leaves_unresolved_and_blocks_repeated_automation(db_session):
    _, modification = _modification(db_session)
    characteristics.apply_attribute(
        db_session, modification, "design", "cabinet", source="ai", status="pending", reason="M(1)"
    )
    assert characteristics.reject_attribute(db_session, modification, "design")
    assert modification.design == "nd"
    review = characteristics.attributes_for(db_session, [modification.id])[modification.id]["design"]
    assert review["source"] == "manual" and review["status"] == "unresolved"
    characteristics.apply_script_to_type(db_session, db_session.get(MeterMarketType, modification.type_id))
    assert modification.design == "nd"


def test_manual_patch_marks_only_changed_fields(db_session):
    _, modification = _modification(db_session)
    modification.phase = "1ф"
    db_session.flush()
    dictionary.update_modification(db_session, modification, {"phase": "1ф", "design": "cabinet", "interface": None})
    metadata = characteristics.attributes_for(db_session, [modification.id])[modification.id]
    assert set(metadata) == {"design"}
    assert metadata["design"]["source"] == "manual"


def test_attribute_confirmation_route(client, admin_token):
    from app.db.session import SessionLocal

    with SessionLocal() as session:
        _, modification = _modification(session)
        characteristics.apply_attribute(
            session, modification, "design", "cabinet", source="ai", status="pending", reason="M(1)"
        )
        session.commit()
        modification_id = modification.id
        type_id = modification.type_id
    response = client.post(
        f"/meter-market/modifications/{modification_id}/attributes/design/confirm",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["attributes"]["design"]["source"] == "manual"
    repeated = client.post(
        f"/meter-market/modifications/{modification_id}/attributes/design/confirm",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert repeated.status_code == 409
    with SessionLocal() as session:
        modification = session.get(MeterMarketModification, modification_id)
        if modification is not None:
            session.delete(modification)
        meter_type = session.get(MeterMarketType, type_id)
        if meter_type is not None:
            session.delete(meter_type)
        session.commit()


class _DescriptionAdapter:
    def fetch_description_type_text(self, url, *, mirror_url=None):
        assert url == "https://example.test/description.pdf"
        return FOBOS_DESCRIPTION


def test_refresh_description_uses_meter_type_document(db_session):
    meter_type, _ = _modification(db_session)
    meter_type.description_type_url = "https://example.test/description.pdf"
    meter_type.description_type_text = None
    extracted = characteristics.refresh_description(db_session, meter_type, adapter=_DescriptionAdapter())
    assert extracted == FOBOS_DESCRIPTION
    assert meter_type.description_type_text == FOBOS_DESCRIPTION
    assert meter_type.description_type_fetched_at is not None


class _RegistryAdapter(_DescriptionAdapter):
    def find_by_code(self, code):
        return SiSearchResult(si_code=code, description_type_url="https://example.test/description.pdf")


def test_refresh_description_restores_missing_url_by_mit_number(db_session):
    meter_type, _ = _modification(db_session)
    meter_type.description_type_url = None
    meter_type.description_type_text = None
    extracted = characteristics.refresh_description(db_session, meter_type, adapter=_RegistryAdapter())
    assert extracted == FOBOS_DESCRIPTION
    assert meter_type.description_type_url == "https://example.test/description.pdf"


class _FakeAdapter:
    def __init__(self, results):
        self.results = results

    def search_by_manufacturer(self, legal_name, *, fetch_cards=True):
        return self.results


def test_sync_adds_registry_devices_without_including_them_in_report(db_session):
    manufacturer = MeterMarketManufacturer(name="Телематические Решения")
    db_session.add(manufacturer)
    db_session.flush()
    code = f"8{uuid.uuid4().int % 10000:04d}-25"
    result = SiSearchResult(
        si_code=code,
        type_name="Счетчики электрической энергии статические однофазные ФОБОС 1",
        notation="ФОБОС 1",
        tested_modifications=[FOBOS_RAW],
        description_type_url="https://example.test/description.pdf",
        description_type_version="1",
    )
    stats = meter_market_sync.sync_manufacturer(db_session, manufacturer, adapter=_FakeAdapter([result]))
    assert (stats.found, stats.types_created, stats.modifications_created) == (1, 1, 1)
    meter_type = db_session.scalar(select(MeterMarketType).where(MeterMarketType.mit_number == code))
    assert meter_type.in_report is False and meter_type.review_status == "new"
    assert meter_type.description_type_url.endswith("description.pdf")
    assert db_session.scalar(select(MeterMarketModification).where(MeterMarketModification.type_id == meter_type.id)).name == FOBOS_RAW
    again = meter_market_sync.sync_manufacturer(db_session, manufacturer, adapter=_FakeAdapter([result]))
    assert again.types_created == 0 and again.modifications_created == 0



def _delete_type(session, type_id):
    meter_type = session.get(MeterMarketType, type_id)
    if meter_type is not None:
        session.delete(meter_type)
        session.commit()


def test_devices_route_returns_flat_rows_and_review_filter(client, admin_token):
    from app.db.session import SessionLocal

    with SessionLocal() as session:
        meter_type, modification = _modification(session)
        characteristics.apply_attribute(
            session, modification, "design", "cabinet", source="ai", status="pending", reason="M(1)"
        )
        session.commit()
        type_id = meter_type.id
        modification_id = modification.id
        mit_number = meter_type.mit_number
    try:
        response = client.get("/meter-market/devices?review=pending", headers={"Authorization": f"Bearer {admin_token}"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] >= 1
        row = next(item for item in body["items"] if item["modification"] and item["modification"]["id"] == modification_id)
        assert row["mit_number"] == mit_number
        assert row["modification"]["attributes"]["design"]["status"] == "pending"
        excluded = client.get("/meter-market/devices?review=unresolved", headers={"Authorization": f"Bearer {admin_token}"})
        assert modification_id not in [item["modification"]["id"] for item in excluded.json()["items"] if item["modification"]]
    finally:
        with SessionLocal() as session:
            _delete_type(session, type_id)


def test_devices_one_row_per_arshin_spelling_with_its_own_attributes(db_session):
    """03.12.2026: строка таблицы — одно обозначение из Аршина, а не модификация.

    В модификацию «МИРТЕК-12-РУ D1» попали приборы с RS и с GSM — в таблице это разные строки,
    у каждой свой интерфейс (по коду в обозначении), а без своего значения — модификации.
    """

    meter_type, modification = _modification(db_session, raw="МИРТЕК-12-РУ D1")
    modification.interface = "RF"
    rs = MeterMarketVariant(type_id=meter_type.id, raw="МИРТЕК-12-РУ-D1-RS485-P1", norm_key="a", modification_id=modification.id, interface="RS")
    gsm = MeterMarketVariant(type_id=meter_type.id, raw="МИРТЕК-12-РУ-D1-G1-P1", norm_key="b", modification_id=modification.id, interface="GSM")
    plain = MeterMarketVariant(type_id=meter_type.id, raw="МИРТЕК-12-РУ-D1", norm_key="c", modification_id=modification.id)
    empty = MeterMarketModification(type_id=meter_type.id, name="МИРТЕК-12-РУ без поверок")
    db_session.add_all([rs, gsm, plain, empty])
    db_session.flush()

    page = dictionary.devices(db_session, type_ids=[meter_type.id])
    assert page["total"] == 4
    by_raw = {item["raw"]: item for item in page["items"]}
    assert by_raw[rs.raw]["interface"] == "RS" and by_raw[rs.raw]["interface_by_variant"]
    assert by_raw[gsm.raw]["interface"] == "GSM"
    assert by_raw[plain.raw]["interface"] == "RF" and not by_raw[plain.raw]["interface_by_variant"]
    assert by_raw[rs.raw]["modification"]["name"] == "МИРТЕК-12-РУ D1"
    assert by_raw[rs.raw]["key"] == f"v{rs.id}"
    assert by_raw[None]["modification"]["name"] == "МИРТЕК-12-РУ без поверок"
    assert by_raw[None]["key"] == f"m{empty.id}"

    found = dictionary.devices(db_session, search="D1-G1-P1")
    assert [item["variant_id"] for item in found["items"]] == [gsm.id]



def _wait_job(client, token, key, timeout=10.0):
    """Дождаться конца фоновой задачи справочника — по времени, а не числом опросов.

    С предпросмотром (раздел 161) каждый тип размечается в песочнице со слепками до/после; под нагрузкой
    полного прогона 50 опросов подряд кончались раньше задачи, и тест падал через раз.
    """
    import time

    deadline = time.monotonic() + timeout
    while True:
        jobs = client.get("/meter-market/catalog-jobs", headers={"Authorization": f"Bearer {token}"}).json()
        job = next(item for item in jobs if item["key"] == key)
        if job["state"] != "running" or time.monotonic() > deadline:
            return job
        time.sleep(0.05)

def test_selected_types_markup_route_processes_only_requested_ids(client, admin_token, monkeypatch):
    from app.db.session import SessionLocal
    from app.services import meter_market_markup

    with SessionLocal() as session:
        meter_type, _ = _modification(session)
        session.commit()
        type_id = meter_type.id
        mit_number = meter_type.mit_number
    called = []

    def fake_markup(session, meter_type, **kwargs):
        called.append(meter_type.mit_number)
        return {"script": 2, "mapped": 0, "created": 0, "corrected": 2, "failed": 0}

    monkeypatch.setattr(meter_market_markup, "markup_type", fake_markup)
    try:
        response = client.post(
            "/meter-market/types/markup",
            json={"type_ids": [type_id]},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert response.status_code == 200, response.text
        key = response.json()["job"]
        job = _wait_job(client, admin_token, key)
        assert job["state"] == "done", job
        assert job["result"]["script"] == 2 and job["result"]["corrected"] == 2
        assert called == [mit_number]
    finally:
        with SessionLocal() as session:
            _delete_type(session, type_id)


def test_output_limit_stops_markup_after_two_failed_chunks(db_session, monkeypatch):
    from app.services import meter_market_markup

    meter_type, _ = _modification(db_session)
    for index in range(18):
        variant = MeterMarketVariant(type_id=meter_type.id, raw=f"Написание {index}", norm_key=f"key-{index}")
        db_session.add(variant)
        db_session.flush()
        db_session.execute(
            text("INSERT INTO meter_verification_monthly (variant_id, month, count) VALUES (:v, '2026-07-01', 10)"),
            {"v": variant.id},
        )
    calls = []

    def fail(db, **kwargs):
        calls.append(1)
        raise ValueError("ответ оборван по лимиту токенов")

    monkeypatch.setattr(meter_market_markup, "run_structured", fail)
    stats = meter_market_markup.markup_type(db_session, meter_type, recheck=True)
    assert stats["stopped"] == 1 and stats["failed"] == 2
    assert len(calls) == 2


def test_batch_markup_error_contains_partial_result_and_progress(client, admin_token, monkeypatch):
    from app.db.session import SessionLocal
    from app.services import meter_market_markup

    with SessionLocal() as session:
        first, _ = _modification(session)
        second, _ = _modification(session)
        session.commit()
        ids = [first.id, second.id]
    called = []

    def fake_markup(session, meter_type, **kwargs):
        called.append(meter_type.mit_number)
        return {"script": 3, "mapped": 0, "created": 0, "failed": 2, "stopped": 1}

    monkeypatch.setattr(meter_market_markup, "markup_type", fake_markup)
    try:
        response = client.post(
            "/meter-market/types/markup",
            json={"type_ids": ids},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert response.status_code == 200, response.text
        key = response.json()["job"]
        job = _wait_job(client, admin_token, key)
        assert job["state"] == "error", job
        assert job["result"]["types"] == 1 and job["result"]["script"] == 3
        assert job["progress"]["current"] == 1 and job["progress"]["total"] == 2
        assert len(called) == 1
    finally:
        with SessionLocal() as session:
            for type_id in ids:
                _delete_type(session, type_id)


def test_full_markup_only_selects_types_with_missing_attributes(client, admin_token, monkeypatch):
    from app.db.session import SessionLocal
    from app.services import meter_market_markup

    with SessionLocal() as session:
        complete_type, complete = _modification(session)
        complete.phase = "1ф"
        complete.design = "cabinet"
        complete.interface = "RS"
        missing_type, missing = _modification(session)
        missing.design = "nd"
        session.commit()
        ids = [complete_type.id, missing_type.id]
        missing_mit = missing_type.mit_number
    called = []

    def fake_markup(session, meter_type, **kwargs):
        called.append(meter_type.mit_number)
        return {"script": 0, "mapped": 0, "created": 0, "failed": 0}

    monkeypatch.setattr(meter_market_markup, "markup_type", fake_markup)
    try:
        response = client.post(
            "/meter-market/types/markup",
            json={"type_ids": None},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert response.status_code == 200, response.text
        key = response.json()["job"]
        job = _wait_job(client, admin_token, key)
        assert job["state"] == "done", job
        assert called == [missing_mit]
    finally:
        with SessionLocal() as session:
            for type_id in ids:
                _delete_type(session, type_id)


def test_batch_markup_is_scoped_to_selected_manufacturer(client, admin_token, monkeypatch):
    from app.db.session import SessionLocal
    from app.services import meter_market_markup

    with SessionLocal() as session:
        selected = MeterMarketManufacturer(name="МИРТЕК — тест области")
        other = MeterMarketManufacturer(name="Другой производитель — тест области")
        session.add_all([selected, other])
        session.flush()
        first, _ = _modification(session)
        second, _ = _modification(session)
        foreign, _ = _modification(session)
        first.manufacturer_id = selected.id
        second.manufacturer_id = selected.id
        foreign.manufacturer_id = other.id
        session.commit()
        ids = [first.id, second.id, foreign.id]
        expected = {first.mit_number, second.mit_number}
        manufacturer_id = selected.id
        manufacturer_ids = [selected.id, other.id]
    called = []

    def fake_markup(session, meter_type, **kwargs):
        called.append(meter_type.mit_number)
        return {"script": 0, "mapped": 0, "created": 0, "corrected": 0, "failed": 0}

    monkeypatch.setattr(meter_market_markup, "markup_type", fake_markup)
    try:
        response = client.post(
            "/meter-market/types/markup",
            json={"type_ids": None, "manufacturer_id": manufacturer_id, "only_missing": False},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["types"] == 2
        key = response.json()["job"]
        job = _wait_job(client, admin_token, key)
        assert job["state"] == "done", job
        assert set(called) == expected
    finally:
        with SessionLocal() as session:
            for type_id in ids:
                _delete_type(session, type_id)
            for item_id in manufacturer_ids:
                manufacturer = session.get(MeterMarketManufacturer, item_id)
                if manufacturer is not None:
                    session.delete(manufacturer)
            session.commit()


def test_missing_description_is_data_gap_not_ai_error(client, admin_token, monkeypatch):
    from app.db.session import SessionLocal
    from app.services import meter_market_markup

    with SessionLocal() as session:
        meter_type, _ = _modification(session, description="")
        session.commit()
        type_id = meter_type.id

    def no_description(*args, **kwargs):
        raise characteristics.DescriptionNotFoundError("В карточке ФГИС нет описания")

    monkeypatch.setattr(characteristics, "refresh_description", no_description)
    monkeypatch.setattr(meter_market_markup, "markup_type", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("ИИ не нужен")))
    try:
        response = client.post(
            "/meter-market/types/markup",
            json={"type_ids": [type_id]},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        key = response.json()["job"]
        job = _wait_job(client, admin_token, key)
        assert job["state"] == "done", job
        assert job["result"]["without_description"] == 1
        assert job["result"]["failed"] == 0 and job["result"]["errors"] == []
    finally:
        with SessionLocal() as session:
            _delete_type(session, type_id)


def test_cancel_batch_markup_stops_with_partial_result(client, admin_token, monkeypatch):
    import time

    from app.db.session import SessionLocal
    from app.services import meter_market_markup

    with SessionLocal() as session:
        first, _ = _modification(session)
        second, _ = _modification(session)
        session.commit()
        ids = [first.id, second.id]
    called = []

    def fake_markup(session, meter_type, **kwargs):
        called.append(meter_type.mit_number)
        time.sleep(0.05)
        return {"script": 1, "mapped": 0, "created": 0, "failed": 0}

    monkeypatch.setattr(meter_market_markup, "markup_type", fake_markup)
    try:
        response = client.post(
            "/meter-market/types/markup",
            json={"type_ids": ids},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        key = response.json()["job"]
        cancelled = client.post(f"/meter-market/catalog-jobs/{key}/cancel", headers={"Authorization": f"Bearer {admin_token}"})
        assert cancelled.status_code == 200, cancelled.text
        job = _wait_job(client, admin_token, key)
        assert job["state"] == "error" and job["error"] == "Остановлено пользователем"
        assert job["result"]["types"] <= 1
        assert len(called) <= 1
    finally:
        with SessionLocal() as session:
            for type_id in ids:
                _delete_type(session, type_id)


def _variant_with_count(db_session, meter_type, modification=None, raw=FOBOS_RAW):
    variant = MeterMarketVariant(
        type_id=meter_type.id,
        raw=raw,
        norm_key=f"variant-{uuid.uuid4().hex}",
        modification_id=modification.id if modification else None,
    )
    db_session.add(variant)
    db_session.flush()
    db_session.execute(
        text("INSERT INTO meter_verification_monthly (variant_id, month, count) VALUES (:v, '2026-07-01', 10)"),
        {"v": variant.id},
    )
    return variant


def test_cell_mode_requests_only_missing_fields_and_preserves_existing_values(db_session, monkeypatch):
    from app.services import meter_market_markup

    meter_type, modification = _modification(db_session)
    meter_type.description_type_text = "Текст без структуры обозначения"
    db_session.add(MeterMarketCodeEntry(type_id=meter_type.id, code="M(1)", meaning="шкафное исполнение"))
    modification.phase = "1ф"
    modification.interface = "RS"
    modification.mpi_years = 16
    modification.smart_890 = True
    modification.design = "nd"
    variant = _variant_with_count(db_session, meter_type, modification)
    seen = {}

    def fake(db, *, system_prompt, user_text, response_model, temperature, **_):
        seen["system"] = system_prompt
        seen["text"] = user_text
        return response_model(
            items=[{
                "id": variant.id,
                "field": "design",
                "value": "cabinet",
                "confidence": "high",
                "reason": "M(1) — шкафное исполнение",
                "evidence": [
                    {"code": "M(1)", "page": "6", "quote": "шкафное исполнение"},
                    {"code": "M(1)", "page": "6", "quote": "вторая цитата"},
                    {"code": "M(1)", "page": "6", "quote": "X" * 500},
                ],
            }]
        )

    monkeypatch.setattr(meter_market_markup, "run_structured", fake)
    stats = meter_market_markup.markup_type(db_session, meter_type, recheck=True, cell_mode=True)
    assert stats["corrected"] == 1
    assert (modification.phase, modification.interface, modification.design) == ("1ф", "RS", "cabinet")
    assert seen["system"] == meter_market_markup.CELL_SYSTEM_PROMPT
    assert "Ручной справочник расшифровки кодов" in seen["text"] and "M(1) — шкафное исполнение" in seen["text"]
    requested = seen["text"].split("Заполни ТОЛЬКО эти ячейки: ", 1)[1].splitlines()[0]
    assert requested == "design"
    metadata = characteristics.attributes_for(db_session, [modification.id])[modification.id]
    assert metadata["design"]["status"] == "pending" and metadata["design"]["evidence"][0]["page"] == "6"
    assert len(metadata["design"]["evidence"]) == 1
    assert all(len(item["quote"]) <= 180 for item in metadata["design"]["evidence"])


def test_cell_mode_first_maps_spelling_then_fills_only_requested_cells(db_session, monkeypatch):
    from app.services import meter_market_markup

    meter_type, _ = _modification(db_session)
    meter_type.description_type_text = "Текст без структуры обозначения и без фазности"
    db_session.add(MeterMarketCodeEntry(type_id=meter_type.id, code="M(1)", meaning="шкафное исполнение"))
    variant = _variant_with_count(db_session, meter_type)
    calls = []
    texts = []

    def fake(db, *, system_prompt, user_text, response_model, temperature, **_):
        calls.append(response_model.__name__)
        texts.append(user_text)
        if response_model.__name__ == "MappingAnswer":
            return response_model(items=[{"id": variant.id, "name": "ФОБОС 1 IQOG(2)LM(1)-C", "confidence": "high", "reason": "Коды совпали"}])
        return response_model(items=[{
            "id": variant.id,
            "field": "design",
            "value": "cabinet",
            "confidence": "high",
            "reason": "M(1)",
            "evidence": [],
        }])

    monkeypatch.setattr(meter_market_markup, "run_structured", fake)
    stats = meter_market_markup.markup_type(db_session, meter_type, recheck=True, cell_mode=True)
    modification = db_session.scalar(
        select(MeterMarketModification).where(
            MeterMarketModification.type_id == meter_type.id,
            MeterMarketModification.name == "ФОБОС 1 IQOG(2)LM(1)-C",
        )
    )
    assert stats["created"] == 1 and stats["mapped"] == 1 and stats["corrected"] == 1
    assert calls == ["MappingAnswer", "CellAnswer", "CellAnswer", "CellAnswer"]
    assert all("M(1) — шкафное исполнение" in text for text in texts)
    assert modification.design == "cabinet"
    assert modification.phase is None and modification.interface is None and modification.smart_890 is None
    assert modification.mpi_years is None


def test_cell_mode_splits_missing_cells_into_small_batches(db_session, monkeypatch):
    from app.services import meter_market_markup

    meter_type, modification = _modification(db_session)
    meter_type.description_type_text = "Текст без структуры обозначения"
    modification.design = "nd"
    modification.interface = None
    modification.mpi_years = None
    modification.smart_890 = None
    _variant_with_count(db_session, meter_type, modification)
    _variant_with_count(db_session, meter_type, modification, raw=FOBOS_RAW + " A")
    calls = []

    def fake(db, *, system_prompt, user_text, response_model, temperature, **_):
        cells = user_text.split("Ячейки (id; field; написание; модификация):", 1)[1]
        calls.append((response_model.__name__, cells.count("- id=")))
        return response_model(items=[])

    monkeypatch.setattr(meter_market_markup, "run_structured", fake)
    meter_market_markup.markup_type(db_session, meter_type, recheck=True, cell_mode=True)
    assert calls == [("CellAnswer", 2), ("CellAnswer", 2), ("CellAnswer", 1)]


def test_cell_mode_commits_successful_batch_before_next_output_limit(db_session, monkeypatch):
    from app.services import meter_market_markup

    meter_type, modification = _modification(db_session)
    meter_type.description_type_text = "Текст без структуры обозначения"
    variant = _variant_with_count(db_session, meter_type, modification)
    calls = []

    def fake(db, *, response_model, **_):
        calls.append(1)
        if len(calls) == 2:
            raise ValueError("ответ оборван по лимиту токенов")
        return response_model(items=[
            {"id": variant.id, "field": "phase", "value": "1ф", "confidence": "high", "reason": "однофазный", "evidence": []},
            {"id": variant.id, "field": "design", "value": "cabinet", "confidence": "high", "reason": "M(1)", "evidence": []},
        ])

    monkeypatch.setattr(meter_market_markup, "run_structured", fake)
    stats = meter_market_markup.markup_type(db_session, meter_type, recheck=True, cell_mode=True)
    db_session.refresh(modification)
    assert stats["corrected"] == 2 and stats["failed"] == 1
    assert (modification.phase, modification.design) == ("1ф", "cabinet")
    assert len(calls) == 2


def test_full_recheck_does_not_split_modification_by_spelling(db_session):
    """08.12.2026, раздел 172: полный опрос копировал модификацию и называл копию полным написанием поверителя.
    Теперь написание остаётся у записи аналитика, интерфейс по коду — у написания; исполнения у записи нет —
    «соседа» не заводим (решит разметка ячеек)."""

    meter_type, current = _modification(db_session, raw="ФОБОС1")
    current.in_rpp = True
    current.score = 115.0
    variant = _variant_with_count(db_session, meter_type, current)
    characteristics.apply_script_to_type(db_session, meter_type, recheck=True)
    db_session.refresh(variant)
    assert variant.modification_id == current.id
    names = db_session.scalars(select(MeterMarketModification.name).where(MeterMarketModification.type_id == meter_type.id)).all()
    assert names == ["ФОБОС1"]
    assert variant.interface == "GSM, NB-Fi, mod" and variant.interface_source == "rule"
    assert variant.interface_note.startswith("По описанию типа")


def test_full_recheck_other_design_goes_to_short_sibling(db_session):
    """Другое исполнение по коду — запись «<модификация> (шкаф)» с РПП и баллами записи аналитика, а не копия с
    именем всего написания (W113-2 «DIN» и написание «…-W113-2-…» шкафное — 2257 у НАРТИС-И100)."""

    meter_type, current = _modification(db_session, raw="ФОБОС1")
    current.in_rpp, current.score = True, 115.0
    characteristics.apply_attribute(db_session, current, "design", "din", source="manual", status="confirmed")
    variant = _variant_with_count(db_session, meter_type, current)
    characteristics.apply_script_to_type(db_session, meter_type, recheck=True)
    db_session.refresh(variant)
    target = db_session.get(MeterMarketModification, variant.modification_id)
    assert target.name == "ФОБОС1 (шкафное)"
    assert target.design == "cabinet" and target.in_rpp is True and target.score == 115.0
    assert "Заведено скриптом" in target.comment
    assert variant.interface == "GSM, NB-Fi, mod"
    # Повторный опрос не плодит записи.
    characteristics.apply_script_to_type(db_session, meter_type, recheck=True)
    names = db_session.scalars(select(MeterMarketModification.name).where(MeterMarketModification.type_id == meter_type.id)).all()
    assert len(names) == 2


def test_full_recheck_takes_interface_from_codebook_and_does_not_split_modification(db_session):
    """08.12.2026: полный опрос брал интерфейс по таблице из описания типа, где «MOD/n» не канал: у МИРТЕК-12-РУ
    «…-RS485-MOD-P2-B-D» выходило «RS» против «RS, mod» модификации D17-2, и скрипт заводил модификацию с именем
    всего написания, переводил на неё 66 865 поверок и переписывал интерфейс написания. Теперь интерфейс — по
    «Расшифровке кодов» и таблице кодов типа (как в отчёте) и остаётся свойством написания."""

    description = (
        "Счетчики электрической энергии однофазные многофункциональные МИРТЕК-12-РУ.\n"
        "Структура условного обозначения\nОсновной интерфейс: RS485 – интерфейс RS-485\n"
    )
    meter_type, d172 = _modification(db_session, raw="МИРТЕК-12-РУ D17-2", description=description)
    meter_type.notation = "МИРТЕК-12-РУ"
    meter_type.codes_confirmed = True
    d172.phase, d172.interface = "1ф", "RS, mod"
    for code, meaning in (
        ("RS485", "Основной интерфейс / Дополнительные интерфейсы: интерфейс RS-485"),
        ("MOD/n", "Дополнительные интерфейсы: универсальный интерфейс для подключения сменного модуля связи, где n – номер модификации модуля интерфейса (для модификации 1 номер допускается не указывать)"),
        ("G/5", "Основной интерфейс / Дополнительные интерфейсы: радиоинтерфейс NB-IoT"),
    ):
        db_session.add(MeterMarketCodeEntry(type_id=meter_type.id, code=code, meaning=meaning))
    db_session.flush()
    with_mod = _variant_with_count(db_session, meter_type, d172, raw="МИРТЕК-12-РУ-D17-2-A1R1-230-5-80А-ST-RS485-MOD-P2-B-D")
    with_nbiot = _variant_with_count(db_session, meter_type, d172, raw="МИРТЕК-12-РУ-D17-2-A1R1-230-5-80А-ST-RS485-G/5-P2-B-D")
    for variant in (with_mod, with_nbiot):
        variant.mapped_by = "auto"
    db_session.flush()

    characteristics.apply_script_to_type(db_session, meter_type, description, recheck=True)
    db_session.flush()
    names = db_session.scalars(select(MeterMarketModification.name).where(MeterMarketModification.type_id == meter_type.id)).all()
    assert names == ["МИРТЕК-12-РУ D17-2"]
    db_session.refresh(with_mod)
    db_session.refresh(with_nbiot)
    assert (with_mod.modification_id, with_nbiot.modification_id) == (d172.id, d172.id)
    assert with_mod.interface == "RS, mod"
    assert with_nbiot.interface == "RS, NB-IoT" and "справочнику расшифровки кодов" in with_nbiot.interface_note
