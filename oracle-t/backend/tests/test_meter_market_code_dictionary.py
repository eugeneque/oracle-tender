"""Ручной справочник «код СИ → буква/код — значение» (30.11.2026, раздел 139)."""

from __future__ import annotations

import uuid

from sqlalchemy import text

from app.db.session import SessionLocal


def _user_token(client, admin_token: str, *, role: str = "user") -> str:
    username = f"{role}_{uuid.uuid4().hex[:8]}"
    headers = {"Authorization": f"Bearer {admin_token}"}
    created = client.post(
        "/users",
        json={"username": username, "password": "Analyst123!", "full_name": "Сотрудник", "role": role},
        headers=headers,
    )
    assert created.status_code in (200, 201), created.text
    login = client.post("/auth/login", json={"username": username, "password": "Analyst123!"})
    return login.json()["access_token"]


def test_type_and_code_entries_crud_with_permissions(client, admin_token):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as session:
        manufacturer_id = session.execute(
            text("INSERT INTO meter_market_manufacturers (name, synonyms) VALUES (:n, '[]') RETURNING id"),
            {"n": f"Тестовый производитель {suffix}"},
        ).scalar_one()
        session.commit()

    viewer = {"Authorization": f"Bearer {_user_token(client, admin_token)}"}
    editor = {"Authorization": f"Bearer {_user_token(client, admin_token, role='analyst')}"}
    mit_number = f"9{uuid.uuid4().int % 10000:04d}-26"
    body = {
        "mit_number": mit_number,
        "manufacturer_id": manufacturer_id,
        "notation": "ТЕСТ-1",
        "title": "Счётчики тестовые",
    }
    assert client.post("/meter-market/types", json=body, headers=viewer).status_code == 403

    created = client.post("/meter-market/types", json=body, headers=editor)
    assert created.status_code == 200, created.text
    type_id = created.json()["id"]
    assert created.json()["review_status"] == "new" and created.json()["in_report"] is False
    assert client.post("/meter-market/types", json=body, headers=editor).status_code == 409
    assert client.post(
        "/meter-market/types", json={**body, "mit_number": f"8{suffix[:4]}-26", "manufacturer_id": 999999}, headers=editor
    ).status_code == 404

    listed = client.get(f"/meter-market/types?search={mit_number}", headers=editor)
    assert listed.status_code == 200 and listed.json()[0]["code_entries"] == 0
    entry_url = f"/meter-market/types/{type_id}/code-entries"
    assert client.post(entry_url, json={"code": " ", "meaning": "GSM"}, headers=editor).status_code == 422
    created_entry = client.post(entry_url, json={"code": "G3E", "meaning": "NB-IoT и RS-485"}, headers=editor)
    assert created_entry.status_code == 200, created_entry.text
    entry_id = created_entry.json()["id"]
    assert client.post(entry_url, json={"code": "G3E", "meaning": "GSM"}, headers=editor).status_code == 409
    assert client.post(entry_url, json={"code": "G3E", "meaning": "GSM"}, headers=viewer).status_code == 403

    entries = client.get(entry_url, headers=editor)
    assert entries.status_code == 200 and entries.json()[0]["meaning"] == "NB-IoT и RS-485"
    # правка заполненного значения без причины не сохраняется (раздел 160)
    refused = client.put(f"/meter-market/code-entries/{entry_id}", json={"code": "G3E", "meaning": "NB-IoT"}, headers=editor)
    assert refused.status_code == 422 and "почему" in refused.json()["detail"]
    assert client.get(entry_url, headers=editor).json()[0]["meaning"] == "NB-IoT и RS-485"
    changed = client.put(
        f"/meter-market/code-entries/{entry_id}",
        json={"code": "G3E", "meaning": "NB-IoT", "reason": "RS-485 в G3E нет по РЭ", "reason_kind": "source"},
        headers=editor,
    )
    assert changed.status_code == 200 and changed.json()["meaning"] == "NB-IoT"
    assert client.delete(f"/meter-market/code-entries/{entry_id}", headers=editor).status_code == 422
    assert client.delete(f"/meter-market/code-entries/{entry_id}", params={"reason": "такого кода нет"}, headers=editor).status_code == 200
    journal = client.get(f"/meter-market/edits?type_id={type_id}", headers={"Authorization": f"Bearer {admin_token}"}).json()
    assert [i["action"] for i in journal["items"]] == ["code_entry_delete", "code_entry_edit", "code_entry_add"]
    assert journal["items"][1]["changes"]["meaning"] == {"before": "NB-IoT и RS-485", "after": "NB-IoT"}
    assert journal["items"][1]["reason_kind"] == "source"
    assert client.get("/meter-market/edits", headers=editor).status_code == 403  # журнал — только администратору
    assert client.get(entry_url, headers=editor).json() == []
    with SessionLocal() as session:
        session.execute(text("DELETE FROM meter_market_types WHERE id = :i"), {"i": type_id})
        session.execute(text("DELETE FROM meter_market_manufacturers WHERE id = :i"), {"i": manufacturer_id})
        session.commit()


def test_same_letter_is_allowed_for_different_si_types(client, admin_token):
    editor = {"Authorization": f"Bearer {_user_token(client, admin_token, role='analyst')}"}
    with SessionLocal() as session:
        manufacturer_id = session.execute(
            text("INSERT INTO meter_market_manufacturers (name, synonyms) VALUES (:n, '[]') RETURNING id"),
            {"n": f"Производитель {uuid.uuid4().hex[:8]}"},
        ).scalar_one()
        session.commit()
    type_ids = []
    for index, meaning in enumerate(("GSM", "NB-IoT"), start=1):
        created = client.post(
            "/meter-market/types",
            json={"mit_number": f"7{uuid.uuid4().int % 10000:04d}-26", "manufacturer_id": manufacturer_id},
            headers=editor,
        )
        assert created.status_code == 200, created.text
        type_id = created.json()["id"]
        type_ids.append(type_id)
        entry = client.post(
            f"/meter-market/types/{type_id}/code-entries", json={"code": "G", "meaning": meaning}, headers=editor
        )
        assert entry.status_code == 200, entry.text
    first = client.get(f"/meter-market/types/{type_ids[0]}/code-entries", headers=editor).json()
    second = client.get(f"/meter-market/types/{type_ids[1]}/code-entries", headers=editor).json()
    assert first[0]["meaning"] == "GSM" and second[0]["meaning"] == "NB-IoT"
    with SessionLocal() as session:
        session.execute(text("DELETE FROM meter_market_types WHERE id = ANY(:ids)"), {"ids": type_ids})
        session.execute(text("DELETE FROM meter_market_manufacturers WHERE id = :i"), {"i": manufacturer_id})
        session.commit()


def test_preloaded_seed_source_has_type_specific_unique_codes():
    import importlib.util
    from collections import Counter
    from pathlib import Path

    path = Path(__file__).parents[1] / "alembic" / "versions" / "0123_preloaded_code_dictionary.py"
    spec = importlib.util.spec_from_file_location("preloaded_code_dictionary", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    expected = {
        "84543-22": 5,
        "84861-22": 32,
        "84867-22": 41,
        "75607-19": 60,
        "77263-20": 30,
        "77904-20": 25,
        "86199-22": 47,
        "86200-22": 49,
        "97366-25": 20,
        "97367-25": 19,
        "76338-19": 63,
    }
    assert {code: len(entries) for code, entries in module.ENTRIES.items()} == expected
    assert sum(expected.values()) == 391
    for mit_number, entries in module.ENTRIES.items():
        assert not [code for code, count in Counter(code for code, _ in entries).items() if count > 1], mit_number
    assert dict(module.ENTRIES["86200-22"])["W131"].startswith("Корпус")
    assert dict(module.ENTRIES["97367-25"])["400"].startswith("Номинальное напряжение 3×230/400")
    assert "RFID" in dict(module.ENTRIES["84867-22"])["D"]
    assert "внешний дисплей" in dict(module.ENTRIES["84867-22"])["D"]
    assert "внешняя антенна" in dict(module.ENTRIES["77263-20"])["253RAE"]


def test_full_dictionary_seed_is_clean_and_complements_0123():
    """0124 (01.12.2026): ручная пересборка вместо авторазбора PDF — без дублей, пустот и мусора."""
    import importlib.util
    import json
    import re
    from collections import Counter
    from pathlib import Path

    versions = Path(__file__).parents[1] / "alembic" / "versions"
    data = json.loads((versions / "data" / "0124_code_dictionary.json").read_text(encoding="utf-8"))
    spec = importlib.util.spec_from_file_location("preloaded_code_dictionary", versions / "0123_preloaded_code_dictionary.py")
    preloaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preloaded)

    assert len(data) == 98 and sum(len(v) for v in data.values()) == 3192
    assert not set(data) & set(preloaded.ENTRIES)
    for mit_number, entries in data.items():
        codes = [code for code, _ in entries]
        assert not [c for c, n in Counter(codes).items() if n > 1], mit_number
        for code, meaning in entries:
            assert code.strip() and meaning.strip() and len(code) <= 100, (mit_number, code)
            # Признак прежнего авторазбора — значения из разрядки по буквам («2 3 0 В»).
            assert not re.search(r"(?:\b\w ){4,}", meaning), (mit_number, code, meaning)
    mir = dict(data["61678-15"])
    assert {"5(80)", "5(100)", "G2", "G5", "Z1B"} <= set(mir) and "W" not in mir and "S2" not in mir
    assert "G(2)" in dict(data["66753-17"]) and "M(n)" in dict(data["66753-17"])
    assert "87581-22" not in data
