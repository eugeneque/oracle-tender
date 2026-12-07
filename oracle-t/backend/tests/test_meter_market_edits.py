"""Журнал правок аналитика с причинами (раздел 160): запись было/стало, обязательная причина, уроки для ИИ."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.services import meter_market_edits as edits
from app.services import meter_market_markup as markup
from tests.test_meter_market_analyst_07_12 import w9  # noqa: F401 — фикстура
from tests.test_meter_market_mirtek_04_12 import _row, mirtek  # noqa: F401 — фикстура
from app.services import meter_market_dictionary as dictionary


def test_record_keeps_who_set_the_old_value_and_requires_reason(w9, db_session):
    db = db_session
    before = edits.snapshot_variant(db, w9["short"])
    assert before["values"]["interface"] in (None, "н/д") and before["context"]["count"] == 3
    dictionary.set_variant_interface(db, w9["short"], "RS")
    after = edits.snapshot_variant(db, w9["short"])
    # у обозначения своего интерфейса не было — заполнить «пустое» можно без причины
    entry = edits.record(db, user_id=None, action="variant_interface", before=before, after=after,
                         reason=None, reason_kind=None, what="интерфейс")
    assert entry.changes["interface"]["after"] == "RS"

    # полное обозначение: ПП 890 поставило правило по протоколу — без причины нельзя
    full_before = edits.snapshot_variant(db, w9["full"])
    assert full_before["meta"]["smart_890"]["source"] == "rule"
    dictionary.set_variant_smart(db, w9["full"], False)
    full_after = edits.snapshot_variant(db, w9["full"])
    with pytest.raises(edits.ReasonRequired):
        edits.record(db, user_id=None, action="variant_smart", before=full_before, after=full_after,
                     reason="  ", reason_kind=None, what="ПП 890")
    entry = edits.record(db, user_id=None, action="variant_smart", before=full_before, after=full_after,
                         reason="поверитель перепутал P2 и P1", reason_kind="verifier", what="ПП 890")
    change = entry.changes["smart_890"]
    assert change["before"] is True and change["after"] is False and change["source"] == "rule" and change["note"]
    # ничего не изменилось — записи нет
    assert edits.record(db, user_id=None, action="x", before=full_after, after=full_after,
                        reason=None, reason_kind=None, what="—") is None
    with pytest.raises(Exception):
        edits.record(db, user_id=None, action="variant_smart", before=full_after, after=full_before,
                     reason="проверка вида", reason_kind="не-такой", what="ПП 890")


def test_lessons_block_goes_to_markup_prompt(w9, db_session):
    db = db_session
    full_before = edits.snapshot_variant(db, w9["full"])
    dictionary.set_variant_smart(db, w9["full"], False)
    edits.record(db, user_id=None, action="variant_smart", before=full_before,
                 after=edits.snapshot_variant(db, w9["full"]), reason="без D это старая прошивка", reason_kind="ai_wrong",
                 what="ПП 890")
    type_id = db.execute(text("SELECT type_id FROM meter_market_variants WHERE id = :v"), {"v": w9["full"]}).scalar()
    block = edits.lessons_block(db, type_id)
    assert block.startswith("ПРАВКИ АНАЛИТИКА")
    assert "ПП 890: да (правило по коду" in block and "→ нет" in block
    assert "Причина (ии разметил неверно): без D это старая прошивка" in block
    from app.models.meter_market import MeterMarketType

    prompt = markup._user_text(db.get(MeterMarketType, type_id), [], [], None, None, block)
    assert block in prompt and prompt.index(block) < prompt.index("Описания типа")
    assert "ПРАВКИ АНАЛИТИКА" in markup.SYSTEM_PROMPT and "ПРАВКИ АНАЛИТИКА" in markup.CELL_SYSTEM_PROMPT


def test_variant_and_modification_edits_over_http(client, admin_token):
    from app.db.session import engine

    headers = {"Authorization": f"Bearer {admin_token}"}
    with engine.begin() as conn:
        maker = conn.execute(text("INSERT INTO meter_market_manufacturers (name) VALUES ('Журнал 07.12') RETURNING id")).scalar()
        t = conn.execute(text("INSERT INTO meter_market_types (mit_number, notation, manufacturer_id, in_report, review_status) "
                              "VALUES ('99998-07', 'ЖУРНАЛ', :m, true, 'included') RETURNING id"), {"m": maker}).scalar()
        mod = conn.execute(text("INSERT INTO meter_market_modifications (type_id, name, design, interface, smart_890, "
                                "smart_890_source, smart_890_note) VALUES (:t, 'ЖУРНАЛ 1', 'nd', 'RS', true, 'ai', "
                                "'есть RS-485') RETURNING id"), {"t": t}).scalar()
        v = conn.execute(text("INSERT INTO meter_market_variants (type_id, raw, norm_key, modification_id) "
                              "VALUES (:t, 'ЖУРНАЛ-1-X', 'k', :m) RETURNING id"), {"t": t, "m": mod}).scalar()
    try:
        url = f"/meter-market/modifications/{mod}"
        refused = client.patch(url, json={"smart_890": False}, headers=headers)
        assert refused.status_code == 422 and "почему" in refused.json()["detail"]
        ok = client.patch(url, json={"smart_890": False, "reason": "нет протокола СПОДЭС", "reason_kind": "ai_wrong"},
                          headers=headers)
        assert ok.status_code == 200, ok.text
        # пустое значение заполнить можно без причины; ответ — 200 и запись в журнале без причины
        assert client.put(f"/meter-market/variants/{v}/interface", json={"interface": "RS, GSM"}, headers=headers).status_code == 200
        # на согласовании: выбрать не то, что предлагал код, — только с причиной
        with engine.begin() as conn:
            conn.execute(text("UPDATE meter_market_variants SET interface = NULL, interface_source = 'rule', "
                              "interface_suggested = 'RS, GSM', interface_review = 'сочетание ждёт подтверждения' WHERE id = :v"), {"v": v})
        other = client.put(f"/meter-market/variants/{v}/interface", json={"interface": "RS"}, headers=headers)
        assert other.status_code == 422 and "предлагалось «RS, GSM»" in other.json()["detail"]
        with engine.begin() as conn:
            conn.execute(text("UPDATE meter_market_variants SET interface = 'RS, GSM', interface_source = 'manual', "
                              "interface_suggested = NULL, interface_review = NULL WHERE id = :v"), {"v": v})
        journal = client.get(f"/meter-market/edits?type_id={t}", headers=headers).json()
        assert [i["action"] for i in journal["items"]] == ["variant_interface", "modification"]
        mod_edit = journal["items"][1]
        assert mod_edit["changes"]["smart_890"]["source"] == "ai" and mod_edit["reason_label"] == "ИИ разметил неверно"
        assert "ПП 890: да (ИИ: есть RS-485) → нет" in mod_edit["summary"]
        export = client.get("/meter-market/edits/export?format=jsonl", headers=headers)
        assert export.status_code == 200 and "нет протокола СПОДЭС" in export.text
        xlsx = client.get("/meter-market/edits/export", headers=headers)
        assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
        kinds = client.get("/meter-market/edit-reasons", headers=headers).json()
        assert {"kind": "verifier", "label": "Ошибка поверителя в обозначении"} in kinds
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM meter_market_edits WHERE type_id = :t"), {"t": t})
            conn.execute(text("DELETE FROM meter_market_types WHERE id = :t"), {"t": t})
            conn.execute(text("DELETE FROM meter_market_manufacturers WHERE id = :m"), {"m": maker})
