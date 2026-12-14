"""НАРТИС-Р1/Р3: интерфейс — только по коду в написании; решение аналитика — всем написаниям обозначения
(замечание аналитика 14.12.2026, раздел 189)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from sqlalchemy import text

from app.services import meter_market_code_decoder as decoder
from app.services import meter_market_dictionary as dictionary
from app.services import meter_market_interface as iface
from app.services.meter_market_normalize import modification_key

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _migration(name: str):
    path = next(VERSIONS.glob(f"{name}*.py"))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PRELOADED = _migration("0123").ENTRIES
MIG = _migration("0148")


def _book(mit_number: str, *extra: tuple[str, str]) -> decoder.Codebook:
    return decoder.codebook([*PRELOADED[mit_number], *extra])


def _label(raw: str, mit_number: str, *extra: tuple[str, str]) -> str | None:
    d = iface.decode_with_codebook(raw, _book(mit_number, *extra), iface.CodeTable())
    return d.label if d else None


def test_all_modifications_note_is_not_added_to_spelling():
    # «(все модификации) — RS-485 и Bluetooth» — сведение о типе; в написании закодирован только ZigBee
    assert _label("НАРТИС-Р1-С-1010-230-100-ZB", "97366-25") == "ZigBee"
    assert _label("НАРТИС-Р1-М-1010-230-100-ZB", "97366-25") == "ZigBee"
    assert _label("НАРТИС-Р3-М- 1010-400-100-ZB", "97367-25") == "ZigBee"
    assert _label("НАРТИС-Р1-С-1010-230-100-ZB-RS", "97366-25") == "RS, ZigBee"
    # кода интерфейса нет — решает модификация, как у всех типов без таблицы кодов
    assert _label("НАРТИС-Р1-С-1010-230-100", "97366-25") is None


def test_interface_with_module_number():
    # «1–9 — номер модификации интерфейса, добавляется к обозначению» (описание типа Р1/Р3)
    assert _label("НАРТИС-Р1-С-1010-230-100-ZB2-2G", "97366-25") == "GSM, ZigBee"
    assert _label("НАРТИС-Р3-С-1010-400-100-LR1", "97367-25") == "LoRaWAN"
    # корпус с цифрой интерфейсом не становится; у типов без записи «1–9» номер не читается
    assert "M2" not in {g.text for g in decoder.groups("НАРТИС-Р1-M2-1010-230-100", _book("97366-25")) if g.codes}
    no_numbers = decoder.codebook([e for e in PRELOADED["97366-25"] if e[0] != "1–9"])
    assert not decoder.interface_hits("НАРТИС-Р1-С-1010-230-100-ZB2", no_numbers)


def test_bt_of_verifiers_is_bluetooth():
    assert _label("НАРТИС-Р1-С-1010-230-100-RS-BT", "97366-25") == "RS"  # без записи «BT» — только RS
    assert _label("НАРТИС-Р1-С-1010-230-100-RS-BT", "97366-25", ("BT", MIG.BT_MEANING)) == "RS, Bluetooth"


def _nartis_r1(conn) -> dict:
    maker = conn.execute(text("INSERT INTO meter_market_manufacturers (name) VALUES ('Завод НАРТИС (тест Р1)') RETURNING id")).scalar()
    t = conn.execute(
        text("INSERT INTO meter_market_types (mit_number, notation, title, manufacturer_id, in_report, review_status, codes_confirmed) "
             "VALUES ('97366-25', 'НАРТИС-Р1', 'Счетчики', :m, true, 'included', true) RETURNING id"),
        {"m": maker},
    ).scalar()
    for code, meaning in PRELOADED["97366-25"]:
        conn.execute(text("INSERT INTO meter_market_code_entries (type_id, code, meaning) VALUES (:t, :c, :m)"),
                     {"t": t, "c": code, "m": meaning})
    mods = {
        name: conn.execute(text("INSERT INTO meter_market_modifications (type_id, name, design, interface) "
                                "VALUES (:t, :n, 'split', :i) RETURNING id"), {"t": t, "n": name, "i": interface}).scalar()
        for name, interface in (("НАРТИС-Р1-С-1010-230-100-ZB", "ZigBee"), ("НАРТИС-Р1-С-1010-230-100", "н/д"))
    }
    ids = {}
    for raw, mod, count in (
        ("        НАРТИС-Р1-С-1010-230-100-ZB", "НАРТИС-Р1-С-1010-230-100-ZB", 40),
        ("НАРТИС-Р1-С-1010-230-100-ZB", "НАРТИС-Р1-С-1010-230-100-ZB", 25),
        ("НАРТИС-Р1-C-1010-230-100-zb", "НАРТИС-Р1-С-1010-230-100-ZB", 3),  # латинская C, строчные
        ("НАРТИС-Р1-С-1010-230-100-RS-BT", "НАРТИС-Р1-С-1010-230-100", 5),
        ("НАРТИС-Р1-С-1010-230-100", "НАРТИС-Р1-С-1010-230-100", 9),
    ):
        ids[raw] = conn.execute(
            text("INSERT INTO meter_market_variants (type_id, raw, norm_key, modification_id, mapped_by) "
                 "VALUES (:t, :r, :k, :m, 'auto') RETURNING id"),
            {"t": t, "r": raw, "k": modification_key(raw), "m": mods[mod]},
        ).scalar()
        conn.execute(text("INSERT INTO meter_verification_monthly (variant_id, month, count) VALUES (:v, '2026-08-01', :c)"),
                     {"v": ids[raw], "c": count})
    return {"type_id": t, "ids": ids}


def _interface(conn, variant_id: int):
    return conn.execute(text("SELECT interface, interface_source FROM meter_market_variants WHERE id = :v"), {"v": variant_id}).one()


def test_migration_adds_bt_and_recomputes(db_session, monkeypatch):
    conn = db_session.connection()
    r1 = _nartis_r1(conn)
    ids = r1["ids"]
    # как на сервере до правки: к каждому написанию добавлялись RS и Bluetooth
    conn.execute(text("UPDATE meter_market_variants SET interface = 'RS, ZigBee, Bluetooth', interface_source = 'rule' "
                      "WHERE id = :v"), {"v": ids["НАРТИС-Р1-С-1010-230-100-ZB"]})
    monkeypatch.setattr(MIG.op, "get_bind", lambda: conn)
    MIG.upgrade()
    assert _interface(conn, ids["НАРТИС-Р1-С-1010-230-100-ZB"]) == ("ZigBee", "rule")
    assert _interface(conn, ids["НАРТИС-Р1-С-1010-230-100-RS-BT"]) == ("RS, Bluetooth", "rule")
    assert _interface(conn, ids["НАРТИС-Р1-С-1010-230-100"]) == (None, None)  # отчёт берёт модификацию — «н/д»
    MIG.upgrade()  # повторный запуск второй записи «BT» не заводит
    assert conn.execute(text("SELECT count(*) FROM meter_market_code_entries WHERE type_id = :t AND code = 'BT'"),
                        {"t": r1["type_id"]}).scalar() == 1


def test_twins_listed_in_edit_scope(db_session):
    r1 = _nartis_r1(db_session.connection())
    ids = r1["ids"]
    scope = dictionary.edit_scope(db_session, ids["НАРТИС-Р1-С-1010-230-100-ZB"], "interface")
    assert [t["raw"] for t in scope["twins"]] == ["        НАРТИС-Р1-С-1010-230-100-ZB", "НАРТИС-Р1-C-1010-230-100-zb"]
    assert all(t["follows"] for t in scope["twins"]) and scope["twins"][0]["count"] == 40
    assert dictionary.edit_scope(db_session, ids["НАРТИС-Р1-С-1010-230-100"], "interface")["twins"] == []


def test_analyst_decision_reaches_twins_over_http(client, admin_token):
    from app.db.session import engine

    headers = {"Authorization": f"Bearer {admin_token}"}
    with engine.begin() as conn:
        r1 = _nartis_r1(conn)
    ids = r1["ids"]
    main, spaced, latin = (ids["НАРТИС-Р1-С-1010-230-100-ZB"], ids["        НАРТИС-Р1-С-1010-230-100-ZB"],
                           ids["НАРТИС-Р1-C-1010-230-100-zb"])
    try:
        with engine.begin() as conn:
            # у одного двойника своё другое решение аналитика — его не трогаем
            conn.execute(text("UPDATE meter_market_variants SET interface = 'RS, ZigBee', interface_source = 'manual' WHERE id = :v"),
                         {"v": latin})
        done = client.put(f"/meter-market/variants/{main}/interface",
                          json={"interface": "ZigBee", "reason": "в обозначении только ZB", "reason_kind": "other"}, headers=headers)
        assert done.status_code == 200, done.text
        assert done.json()["interface"] == "ZigBee" and done.json()["twins_changed"] == 1
        with engine.begin() as conn:
            assert _interface(conn, spaced) == ("ZigBee", "manual")
            assert _interface(conn, latin) == ("RS, ZigBee", "manual")
            journal = conn.execute(text("SELECT variant_id, context FROM meter_market_edits WHERE type_id = :t ORDER BY id"),
                                   {"t": r1["type_id"]}).all()
            assert [j.variant_id for j in journal] == [main, spaced] and journal[1].context.get("twin_of") == main

        # снять решение — снимается и у двойника, который получил его вместе с этой строкой
        undone = client.put(f"/meter-market/variants/{main}/interface",
                            json={"interface": None, "reason": "вернуть расшифровку по коду"}, headers=headers)
        assert undone.status_code == 200, undone.text
        with engine.begin() as conn:
            assert _interface(conn, main)[1] == "rule" and _interface(conn, spaced)[1] == "rule"
            assert _interface(conn, latin) == ("RS, ZigBee", "manual")
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM meter_market_edits WHERE type_id = :t"), {"t": r1["type_id"]})
            maker = conn.execute(text("SELECT manufacturer_id FROM meter_market_types WHERE id = :t"), {"t": r1["type_id"]}).scalar()
            conn.execute(text("DELETE FROM meter_market_types WHERE id = :t"), {"t": r1["type_id"]})
            conn.execute(text("DELETE FROM meter_market_manufacturers WHERE id = :m"), {"m": maker})
