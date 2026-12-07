"""Замечания аналитика 07.12.2026 (раздел 157): окно правки ПП 890/интерфейса и проверка справочника кодов."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.services import meter_market_dictionary as dictionary
from app.services import meter_market_rules as rules
from tests.test_meter_market_mirtek_04_12 import _mod, _row, _variant, mirtek  # noqa: F401 — фикстура


def _counted(db, variant_id, count):
    db.execute(
        text("INSERT INTO meter_verification_monthly (variant_id, month, count) VALUES (:v, '2026-01-01', :c)"),
        {"v": variant_id, "c": count},
    )


@pytest.fixture()
def w9(mirtek, db_session):
    """Модификация W9 с ручным «да» (так на сервере 07.12.2026) и три её обозначения."""

    db = db_session
    t12 = mirtek["61891-15"]
    mod = _mod(db, t12, "МИРТЕК-12-РУ W9", "1ф", "н/д")
    full = _variant(db, t12, "МИРТЕК-12-РУ-W9-A1R1-230-5-60A-ST-G/5-P2-HKLMOV3-D", mod)
    short = _variant(db, t12, "МИРТЕК-12-РУ-W9", mod)
    odd = _variant(db, t12, "Миртек -12-РУ-W9-A1.R1", mod)
    for variant_id, count in ((full, 898), (short, 3), (odd, 1)):
        _counted(db, variant_id, count)
    dictionary.update_modification(db, db.get(dictionary.MeterMarketModification, mod), {"smart_890": True})
    rules.apply_mirtek_protocol(db.connection())
    from app.services import meter_market_interface as iface

    iface.apply_mirtek_codes(db.connection())
    iface.apply_interface_codes(db.connection())
    db.flush()
    return {"mod": mod, "full": full, "short": short, "odd": odd}


def test_edit_scope_smart_shows_who_follows_modification(w9, db_session):
    scope = dictionary.edit_scope(db_session, w9["short"], "smart_890")
    assert scope["variant"]["raw"] == "МИРТЕК-12-РУ-W9" and scope["variant"]["pick"] == "m"
    assert scope["modification"]["manual"] is True and scope["modification"]["value"] is True
    # ручное решение модификации перекрывает правило по коду у всех обозначений
    assert [s["raw"] for s in scope["siblings"]][0].endswith("-D") and all(s["follows"] for s in scope["siblings"])

    # решение у одного обозначения — только у него, и оно выходит из-под модификации
    dictionary.set_variant_smart(db_session, w9["short"], False)
    assert _row(db_session, w9["short"])["smart"] is False
    assert _row(db_session, w9["odd"])["smart"] is True and _row(db_session, w9["full"])["smart"] is True
    scope = dictionary.edit_scope(db_session, w9["odd"], "smart_890")
    follows = {s["raw"]: s["follows"] for s in scope["siblings"]}
    assert follows["МИРТЕК-12-РУ-W9"] is False and follows["Миртек -12-РУ-W9-A1.R1"] is True


def test_edit_scope_interface_code_values_stay(w9, db_session):
    scope = dictionary.edit_scope(db_session, w9["short"], "interface")
    follows = {s["raw"]: s["follows"] for s in scope["siblings"]}
    # у полного обозначения интерфейс по коду (G/5 — NB-IoT) — правка модификации его не меняет
    assert follows["МИРТЕК-12-РУ-W9-A1R1-230-5-60A-ST-G/5-P2-HKLMOV3-D"] is False


def test_edit_scope_rejects_other_fields(w9, db_session):
    with pytest.raises(Exception):
        dictionary.edit_scope(db_session, w9["short"], "design")


def test_code_preview_explains_entries_and_spellings(db_session):
    db = db_session
    maker = db.execute(text("INSERT INTO meter_market_manufacturers (name) VALUES ('Телематические решения') RETURNING id")).scalar()
    t = db.execute(
        text("INSERT INTO meter_market_types (mit_number, notation, title, manufacturer_id, in_report, review_status) "
             "VALUES ('66753-17', 'ФОБОС 1', 'Счетчики', :m, true, 'included') RETURNING id"),
        {"m": maker},
    ).scalar()
    # справочник как на сервере 07.12.2026 (аналитик правила M(n), добавила «M — +mod» и «G — GSM»)
    for code, meaning in (
        ("G(4)", "Дополнительный интерфейс GSM (4G)"),
        ("M", "+mod"),
        ("M(n)", "Счётчик исполнения Дин-рейка с возможностью установки сменного модуля связи; n — номер модели корпуса"),
        ("W", "Модификация без радиомодема (нет символа W — счётчик с радиомодемом NB-Fi)"),
        ("L", "Наличие реле нагрузки"),
        ("I", "Наличие контроля силы переменного тока в нулевом проводе"),
        ("Q", "Показатели качества электроэнергии"),
        ("O", "Наличие оптического порта"),
        ("C", "Класс точности 1"),
    ):
        db.execute(text("INSERT INTO meter_market_code_entries (type_id, code, meaning) VALUES (:t, :c, :m)"),
                   {"t": t, "c": code, "m": meaning})
    v = _variant(db, t, "230В 5(100)А IQOG(4)LM(1)-C", None)
    _counted(db, v, 1)
    db.flush()

    preview = dictionary.code_preview(db, t)
    roles = {e["code"]: e["roles"] for e in preview["entries"]}
    assert roles["M"] == ["интерфейс: mod"]
    assert "интерфейс: mod" in roles["M(n)"] and "исполнение: DIN-рейка" in roles["M(n)"]
    assert roles["L"] == []  # реле — не интерфейс, не исполнение
    sample = preview["samples"][0]
    assert sample["raw"] == "230В 5(100)А IQOG(4)LM(1)-C" and sample["count"] == 1
    assert sample["interface"] == "GSM, NB-Fi, mod" and sample["design"] == "DIN-рейка"
    assert {"text": "IQOG(4)LM(1)", "codes": ["I", "Q", "O", "G(4)", "L", "M(n)"]} in sample["groups"]

    typed = dictionary.code_preview(db, t, "ФОБОС 1 230В 5(80)А IQOG(2)L-C")["samples"]
    assert len(typed) == 1 and typed[0]["count"] is None and "mod" not in (typed[0]["interface"] or "")


def test_edit_scope_and_code_preview_over_http(client, admin_token):
    """Эндпоинты окна правки и проверки справочника: ответ, 404 и понятная ошибка на чужое поле."""

    from app.db.session import engine

    headers = {"Authorization": f"Bearer {admin_token}"}
    with engine.begin() as conn:
        maker = conn.execute(text("INSERT INTO meter_market_manufacturers (name) VALUES ('Проверка 07.12') RETURNING id")).scalar()
        t = conn.execute(
            text("INSERT INTO meter_market_types (mit_number, notation, manufacturer_id, in_report, review_status) "
                 "VALUES ('99999-07', 'ТЕСТ', :m, true, 'included') RETURNING id"), {"m": maker}).scalar()
        conn.execute(text("INSERT INTO meter_market_code_entries (type_id, code, meaning) VALUES (:t, 'G2', 'GSM')"), {"t": t})
        mod = conn.execute(text("INSERT INTO meter_market_modifications (type_id, name, design, interface) "
                                "VALUES (:t, 'ТЕСТ 1', 'nd', 'GSM и RS') RETURNING id"), {"t": t}).scalar()
        v = conn.execute(text("INSERT INTO meter_market_variants (type_id, raw, norm_key, modification_id) "
                              "VALUES (:t, 'ТЕСТ-1-G2', 'k', :m) RETURNING id"), {"t": t, "m": mod}).scalar()
    try:
        scope = client.get(f"/meter-market/variants/{v}/edit-scope?field=interface", headers=headers)
        assert scope.status_code == 200, scope.text
        assert scope.json()["modification"]["name"] == "ТЕСТ 1" and len(scope.json()["siblings"]) == 1
        bad = client.get(f"/meter-market/variants/{v}/edit-scope?field=design", headers=headers)
        assert bad.status_code == 422 and "ПП 890 или интерфейс" in bad.json()["detail"]
        assert client.get("/meter-market/variants/987654321/edit-scope?field=smart_890", headers=headers).status_code == 404
        preview = client.get(f"/meter-market/types/{t}/code-preview", params={"raw": "ТЕСТ-1-G2"}, headers=headers)
        assert preview.status_code == 200, preview.text
        assert preview.json()["entries"][0]["roles"] == ["интерфейс: GSM"]
        assert preview.json()["samples"][0]["interface"] == "GSM"
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM meter_market_types WHERE id = :t"), {"t": t})
            conn.execute(text("DELETE FROM meter_market_manufacturers WHERE id = :m"), {"m": maker})


def test_protocol_counts_only_verifications_since_2023(mirtek, db_session):
    db = db_session
    t12 = mirtek["61891-15"]
    raw = "МИРТЕК-12-РУ-W3-A1R1-230-5-80A-ST-RS485-RF433/1-P2-HKLMOQ2V3"
    variant = _variant(db, t12, raw, None)
    for month, count in (("2022-06-01", 500), ("2023-01-01", 60), ("2024-03-01", 41)):
        db.execute(text("INSERT INTO meter_verification_monthly (variant_id, month, count) VALUES (:v, :m, :c)"),
                   {"v": variant, "m": month, "c": count})
    db.flush()
    rules.apply_mirtek_protocol(db.connection())
    assert _row(db, variant)["smart"] is True  # 60 + 41 = 101 с 2023 года; 500 за 2022 не считаются
    db.execute(text("UPDATE meter_verification_monthly SET count = 40 WHERE variant_id = :v AND month = '2024-03-01'"),
               {"v": variant})
    rules.apply_mirtek_protocol(db.connection())
    assert _row(db, variant)["smart"] is False
