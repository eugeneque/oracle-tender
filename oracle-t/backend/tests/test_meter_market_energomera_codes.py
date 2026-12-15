"""Энергомера CE208: код модуля связи из «Расшифровки кодов» — в «Приборы» (замечание аналитика 14.12.2026, раздел 190)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import text

from app.services import meter_market_code_decoder as decoder
from app.services import meter_market_interface as iface
from app.services import meter_market_ownership as ownership
from app.services.meter_market_normalize import modification_key

FULL = json.loads((Path(__file__).resolve().parents[1] / "alembic" / "versions" / "data" / "0124_code_dictionary.json")
                  .read_text(encoding="utf-8"))
CE208 = [tuple(e) for e in FULL["55454-13"]]
ANALYST = [("GB01", "GSM, RF"), ("GB04", "GSM")]  # записи аналитика на сервере 14.12.2026


def _verdict(raw: str, mod: str | None = None, *, extra=(), own=frozenset({"GB01", "GB04"}), energomera=True):
    book = decoder.codebook([*CE208, *ANALYST, *extra], "СЕ208")
    return iface.decide(raw, book, iface.CodeTable(), mod, confirmed=False, own_codes=own, energomera=energomera)


@pytest.mark.parametrize(
    ("raw", "mod", "expected"),
    [
        # код модуля главнее букв позиции «OGR1» (RF, GSM) и запасного правила (было «Bluetooth, GSM»)
        ("CE208 C4.846.2.OGR1.QYUDVFZ GB04 SPDs", "Bluetooth, GSM", "GSM"),
        ("CE208 C4.846.2.OGR1.QYUDVFZ GB04 SPDs*", None, "GSM"),
        # «см» — сменный модуль PLC+RF, в любом склеивании
        ("CE208 C4.846.2.OGR1.QYUDVFZM GB04cмPLCRf*", "Bluetooth, GSM + mod (PLC+RF)", "GSM + mod (PLC+RF)"),
        ("CE208 C4.846.2.OGR1.QYUDVFZM GB04смPLCRF", None, "GSM + mod (PLC+RF)"),
        ("CE208 C4.846.2.OGR1.QYUDVFZM GB04мPLCRF", None, "GSM + mod (PLC+RF)"),
        ("CE208 C4.846.2.OGR1.QYUDVFZM GB04cPLCRF", None, "GSM + mod (PLC+RF)"),
        ("CE208 C4.846.2.OGR1.QYUDVFZM GB04+plcrf", None, "GSM + mod (PLC+RF)"),
        # склеенный с функциями код модуля; «0GR1» с нулём не читается — решает GB01
        ("C4.846.2.0GR1.QYUDVFZGB01", "RF, GSM", "RF, GSM"),
        # кода модуля в справочнике нет — прежние однозначные коды аналитика (раздел 128)
        ("CE208 R7.849.2.OG.QYUVLFZ NB02 SPDs", "RS", "RS, NB-IoT"),
        ("CE208 R7.749.2.OR1G.QYUVLFZM LG14 spDS", None, "GSM, LoRaWAN"),
        # нет ни кода модуля, ни правила — буквы позиции
        ("CE208 R7.849.2.OG.QYUVLFZ GS01 SPDs", "GSM", "GSM"),
        ("CE208 S7.849.2.OPR1.QYUVLFZ RP01", "RF, PLC", "RF, PLC"),
    ],
)
def test_module_code_decides(raw, mod, expected):
    verdict = _verdict(raw, mod)
    assert verdict is not None and (verdict.label, verdict.review) == (expected, None)


def test_analyst_label_with_swappable_module_is_kept():
    # запись аналитика «GSM + mod (PLC+RF)» — подпись дословно, а не «RF, PLC, GSM, mod»
    verdict = _verdict("CE208 C4.846.2.OGR1.QYUDVFZM GB04cмPLCRf*", extra=[("GB04CMPLCRF", "GSM + mod (PLC+RF)")])
    assert verdict.label == "GSM + mod (PLC+RF)"


def test_letters_of_type_name_are_not_codes():
    # «CE 208 …» — «CE» не картоприёмник + RS-232
    verdict = _verdict("CE 208 S7.846.2.OG.QYUVFLZ GS04", "GSM")
    assert verdict.label == "GSM" and "RS232" not in verdict.decision.note
    assert "CE" in decoder.model_names("СЕ208") and decoder.model_names("AD13S, AD13A") == frozenset()


def test_unconfirmed_positional_letters_still_need_review():
    # буквы позиции из справочника, заведённого по описанию типа, без проверки модификацию не перекрывают (раздел 158)
    verdict = _verdict("CE208 C2.849.2.OPR1.QD", "без интерфейса")
    assert verdict.label is None and verdict.review and verdict.decision.suggested == "RF, PLC"
    # а поправленные аналитиком коды — перекрывают
    verdict = _verdict("CE208 C2.849.2.OPR1.QD", "без интерфейса", own=frozenset({"P", "R1"}))
    assert (verdict.label, verdict.review) == ("RF, PLC", None)


def test_other_types_do_not_drop_later_interface_codes_silently():
    # без записи «последняя группа — модуль связи» поздняя группа — не код модуля; но и не теряется молча
    # (раздел 191): на согласование с подсказкой, а запись аналитика учитывается
    book = decoder.codebook([("OG", "Интерфейс — GSM"), ("GB04", "GSM, Bluetooth")])
    assert not book.module_group
    d = iface.decode_with_codebook("X-OG-Q-GB04", book, iface.CodeTable())
    assert d.label is None and "GB04" in d.review and d.suggested == "GSM, Bluetooth"
    own = iface.decode_with_codebook("X-OG-Q-GB04", book, iface.CodeTable(), frozenset({"GB04"}))
    assert (own.label, own.review) == ("GSM, Bluetooth", None)


def _ce208(conn) -> dict:
    maker = conn.execute(text("INSERT INTO meter_market_manufacturers (name) VALUES ('Энергомера') RETURNING id")).scalar()
    t = conn.execute(
        text("INSERT INTO meter_market_types (mit_number, notation, title, manufacturer_id, in_report, review_status) "
             "VALUES ('55454-13', 'СЕ208', 'Счетчики', :m, true, 'included') RETURNING id"),
        {"m": maker},
    ).scalar()
    for code, meaning in CE208:
        conn.execute(text("INSERT INTO meter_market_code_entries (type_id, code, meaning) VALUES (:t, :c, :m)"),
                     {"t": t, "c": code, "m": meaning})
    mods = {
        name: conn.execute(text("INSERT INTO meter_market_modifications (type_id, name, design, interface) "
                                "VALUES (:t, :n, 'split', :i) RETURNING id"), {"t": t, "n": name, "i": interface}).scalar()
        for name, interface in (("CE208 C4 GB04", "Bluetooth, GSM"), ("CE208 C4 BPL03", "замена брака"))
    }
    ids = {}
    for raw, mod in (("CE208 C4.846.2.OGR1.QYUDVFZ GB04 SPDs", "CE208 C4 GB04"),
                     ("CE208 C4.846.2.OGR1.QYUDVFZM GB04cмPLCRf*", "CE208 C4 GB04"),
                     ("CE208 C4.846.2.OPR1.QYUDVFZ BPL03 SPDS", "CE208 C4 BPL03")):
        ids[raw] = conn.execute(
            text("INSERT INTO meter_market_variants (type_id, raw, norm_key, modification_id, mapped_by) "
                 "VALUES (:t, :r, :k, :m, 'auto') RETURNING id"),
            {"t": t, "r": raw, "k": modification_key(raw), "m": mods[mod]},
        ).scalar()
    return {"type_id": t, "ids": ids, "maker": maker}


def _interface(conn, variant_id):
    return conn.execute(text("SELECT interface, interface_review FROM meter_market_variants WHERE id = :v"),
                        {"v": variant_id}).one()


def test_codes_entered_by_analyst_reach_devices_over_http(client, admin_token):
    from app.db.session import engine

    headers = {"Authorization": f"Bearer {admin_token}"}
    with engine.begin() as conn:
        ce = _ce208(conn)
    t, ids = ce["type_id"], ce["ids"]
    gb04, plcrf, bpl03 = ids.values()
    try:
        with engine.begin() as conn:
            iface.apply_interface_codes(conn, [t])
            # до записи аналитика — запасное правило Энергомеры; BPL03 по буквам не стёрт, а на согласовании
            assert _interface(conn, gb04)[0] == "GSM" and _interface(conn, plcrf)[0] == "GSM + mod (PLC+RF)"
            assert _interface(conn, bpl03)[1] and conn.execute(
                text("SELECT interface_suggested FROM meter_market_variants WHERE id = :v"), {"v": bpl03}).scalar() == "RF, PLC"

        # аналитик вносит код модуля BPL03 — сразу в «Приборы», хотя справочник не отмечен проверенным
        done = client.post(f"/meter-market/types/{t}/code-entries", json={"code": "BPL03", "meaning": "RF, PLC"}, headers=headers)
        assert done.status_code == 200, done.text
        # ответ говорит, что сделала правка (раздел 191): код найден в одном обозначении, оно изменилось
        effect = done.json()["effect"]
        assert (effect["found"], effect["changed"], effect["warning"]) == (1, 1, None)
        with engine.begin() as conn:
            assert tuple(_interface(conn, bpl03)) == ("RF, PLC", None)
            assert ownership.own_code_entries(conn, [t])[t] == frozenset({"BPL03"})

        # правит значение «P» — буквы позиции с её записями тоже применяются
        with engine.begin() as conn:
            conn_entry = conn.execute(text("SELECT id FROM meter_market_code_entries WHERE type_id = :t AND code = 'P'"),
                                      {"t": t}).scalar()
        entry = client.put(f"/meter-market/code-entries/{conn_entry}", json={"code": "P", "meaning": "Интерфейс — PLC (проверено)",
                                                                             "reason": "сверила с РЭ"}, headers=headers)
        assert entry.status_code == 200, entry.text
        with engine.begin() as conn:
            assert "P" in ownership.own_code_entries(conn, [t])[t]

        # значение, которое ничего не задаёт, — предупреждение сразу (раздел 193)
        silent = client.post(f"/meter-market/types/{t}/code-entries", json={"code": "QYUDVFZ", "meaning": "набор функций"},
                             headers=headers)
        assert silent.status_code == 200, silent.text
        assert "не называет ни канал" in silent.json()["effect"]["warning"]

        # код, которого нет ни в одном обозначении, — не молча: предупреждение с подсказкой
        missing = client.post(f"/meter-market/types/{t}/code-entries", json={"code": "LR09", "meaning": "LoRaWAN"}, headers=headers)
        assert missing.status_code == 200, missing.text
        assert missing.json()["effect"]["found"] == 0 and "не встретился" in missing.json()["effect"]["warning"]

        # ручное решение по обозначению правка справочника не трогает — и об этом сказано
        with engine.begin() as conn:
            conn.execute(text("UPDATE meter_market_variants SET interface = 'PLC', interface_source = 'manual' WHERE id = :v"),
                         {"v": bpl03})
            bpl = conn.execute(text("SELECT id FROM meter_market_code_entries WHERE type_id = :t AND code = 'BPL03'"),
                               {"t": t}).scalar()
        again = client.put(f"/meter-market/code-entries/{bpl}", json={"code": "BPL03", "meaning": "PLC, RF",
                                                                      "reason": "порядок"}, headers=headers)
        assert again.status_code == 200, again.text
        kept = again.json()["effect"]["kept"]
        assert kept and kept[0]["reason"] == "ручное решение по обозначению" and kept[0]["count"] == 1
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM meter_market_edits WHERE type_id = :t"), {"t": t})
            conn.execute(text("DELETE FROM meter_market_types WHERE id = :t"), {"t": t})
            conn.execute(text("DELETE FROM meter_market_manufacturers WHERE id = :m"), {"m": ce["maker"]})


def test_old_meaning_only_edit_is_recognised(db_session):
    """Правки до 14.12 без кода в контексте: запись узнаётся по нынешнему значению."""

    conn = db_session.connection()
    ce = _ce208(conn)
    conn.execute(text("UPDATE meter_market_code_entries SET meaning = 'GSM' WHERE type_id = :t AND code = 'G'"), {"t": ce["type_id"]})
    conn.execute(
        text("INSERT INTO meter_market_edits (action, type_id, changes, context) "
             "VALUES ('code_entry_edit', :t, CAST(:c AS jsonb), '{}'::jsonb)"),
        {"t": ce["type_id"], "c": json.dumps({"meaning": {"before": "Интерфейс — GSM", "after": "GSM"}})},
    )
    assert ownership.own_code_entries(conn, [ce["type_id"]])[ce["type_id"]] == frozenset({"G"})


def test_module_code_before_verifier_mark():
    # «BPL03'изм.бл» — апостроф и приписка поверителя сразу за кодом модуля
    extra = [("BPL03", "RF, PLC")]
    for raw in ("CE208 C4.846.2.OPR1.QYUDVFZ BPL03'изм.бл", "CE208 C4.846.2.OPR1.QYUDVFZ BPL03 изм.бл"):
        verdict = _verdict(raw, "замена брака", extra=extra, own=frozenset({"BPL03"}))
        assert (verdict.label, verdict.review) == ("RF, PLC", None), raw


def test_module_code_with_plain_label_is_taken_as_written():
    """«BPL03 — замена брака» (аналитик на сервере, 15.12.2026, раздел 193): подпись — как записано, у всех написаний,
    и с опечаткой поверителя «0PR1», и при привязке к чужой модификации («…BRP05» — «RF, PLC»)."""

    for raw, mod in (("мод. СЕ208 C4.846.2.0PR1.QUDVFZ BPL03", "замена брака"),
                     ("мод. CE208 C4.846.2.OPR1.QYUDVFZ BPL03", "RF, PLC"),
                     ("CE208 C4.846.2.OPR1.QYUDVFZ BPL03'изм.бл", "замена брака")):
        verdict = _verdict(raw, mod, extra=[("BPL03", "замена брака")], own=frozenset({"BPL03"}))
        assert (verdict.label, verdict.review) == ("замена брака", None), raw
    # у типа без записи «последняя группа — модуль связи» такое значение интерфейсом не становится
    book = decoder.codebook([("BPL03", "замена брака"), ("O", "Интерфейс — оптопорт")])
    assert iface.decode_with_codebook("X O BPL03", book, iface.CodeTable()) is None
