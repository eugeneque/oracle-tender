"""Расхождения у одинаковых обозначений (08.12.2026, раздел 166): одно обозначение — разные значения в отчёте."""

from sqlalchemy import text

from app.services import meter_market_ownership as ownership
from app.services import meter_market_twins as twins


def test_twin_key_ignores_spacing_brackets_and_alphabet():
    assert twins.twin_key("230В 5(80)А IQOG(2)LM1-С") == twins.twin_key("230В 5(80)А IQOG(2)LM(1)-C")
    assert twins.twin_key("СЕ 307 R34.543.OAG") == twins.twin_key("CE307 R34.543.OAG")
    assert twins.twin_key("мод. NP71L.1-1-3") == twins.twin_key("NP71L 1-1-3")
    assert twins.twin_key("RF433/1") == twins.twin_key("RF4331")
    assert twins.twin_key("ФОБОС 1 G(4)") != twins.twin_key("ФОБОС 1 G(2)")


def _setup(conn):
    t = conn.execute(text("INSERT INTO meter_market_types (mit_number, notation, in_report, review_status) "
                          "VALUES ('99997-08', 'ДВОЙНИК', true, 'included') RETURNING id")).scalar()
    mods = [conn.execute(text("INSERT INTO meter_market_modifications (type_id, name, design, interface) "
                              "VALUES (:t, :n, 'din', :i) RETURNING id"), {"t": t, "n": n, "i": i}).scalar()
            for n, i in (("ДВОЙНИК G", "GSM"), ("ДВОЙНИК GM", "GSM, mod"))]
    ids = []
    for raw, mod, count in (("ДВОЙНИК LM(1)-C", mods[1], 100), ("ДВОЙНИК LM (1)-С", mods[1], 30), ("ДВОЙНИК LM1-C", mods[0], 455),
                            ("ДВОЙНИК ДРУГОЙ", mods[0], 5)):
        v = conn.execute(text("INSERT INTO meter_market_variants (type_id, raw, norm_key, modification_id, mapped_by) "
                              "VALUES (:t, :r, :r, :m, 'auto') RETURNING id"), {"t": t, "r": raw, "m": mod}).scalar()
        conn.execute(text("INSERT INTO meter_verification_monthly (variant_id, month, count) VALUES (:v, '2026-08-01', :c)"),
                     {"v": v, "c": count})
        ids.append(v)
    return t, mods, ids


def test_group_found_with_majority_and_dismiss_until_values_change(db_session):
    t, mods, ids = _setup(db_session.connection())
    (group,) = twins.groups(db_session, type_id=t)
    assert group["fields"] == ["interface"]
    assert [v["id"] for v in group["variants"]] == [ids[2], ids[0], ids[1]]  # «ДРУГОЙ» — не двойник
    # большинство по поверкам — «GSM» (455 против 130): образец выбирает человек, а не правило
    assert group["majority"]["interface"]["label"] == "GSM" and group["at_stake"] == 130
    value, targets = twins.targets(group, "modification", source_variant_id=ids[0])
    assert value == mods[1] and [v["id"] for v in targets] == [ids[2]]

    twins.dismiss(db_session, type_id=t, key=group["key"], reason="разные модули, так и есть", user_id=None)
    assert twins.groups(db_session, type_id=t) == []
    # значения изменились — расхождение снова на виду
    db_session.execute(text("UPDATE meter_market_variants SET interface = 'RS', interface_source = 'manual' WHERE id = :v"),
                       {"v": ids[1]})
    assert len(twins.groups(db_session, type_id=t)) == 1


def test_align_over_http_writes_journal_and_protects_from_automation(client, admin_token):
    from app.db.session import engine

    headers = {"Authorization": f"Bearer {admin_token}"}
    with engine.begin() as conn:
        t, mods, ids = _setup(conn)
    try:
        listing = client.get("/meter-market/twins", params={"type_id": t}, headers=headers).json()
        (group,) = listing["items"]
        body = {"type_id": t, "key": group["key"], "field": "modification", "source_variant_id": ids[0]}
        # перепривязка заполненного — нужна причина
        assert client.post("/meter-market/twins/align", json=body, headers=headers).status_code == 422
        done = client.post("/meter-market/twins/align", json={**body, "reason": "LM1 — опечатка, это LM(1)",
                                                               "reason_kind": "verifier"}, headers=headers)
        assert done.status_code == 200, done.text
        assert done.json() == {"changed": 1, "value": "ДВОЙНИК GM"}
        assert client.get("/meter-market/twins", params={"type_id": t}, headers=headers).json()["total"] == 0
        with engine.begin() as conn:
            assert conn.execute(text("SELECT modification_id FROM meter_market_variants WHERE id = :v"), {"v": ids[2]}).scalar() == mods[1]
            # решение пользователя — автоматика его больше не трогает (раздел 165)
            assert ownership.touched(conn, [t]).variant(ids[2], "modification")
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM meter_market_edits WHERE type_id = :t"), {"t": t})
            conn.execute(text("DELETE FROM meter_market_types WHERE id = :t"), {"t": t})
