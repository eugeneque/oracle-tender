"""Предпросмотр исправлений автозаполнения «Рынка ПУ» (07.12.2026, раздел 161).

Разметка больше не пишет в справочник: она работает в песочнице, разница — предложениями. Ручное значение
аналитика — истина: совпало — «ИИ прав», не совпало — её значение остаётся, предложение забывается."""

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.models.meter_market import MeterMarketEdit, MeterMarketModification, MeterMarketProposal
from app.services import meter_market_characteristics as characteristics
from app.services import meter_market_edits as edits
from app.services import meter_market_markup as markup
from app.services import meter_market_proposals as proposals

from tests.test_meter_market_markup import _type, _variant


def _answer(a, b, mt115):
    def fake(db, *, system_prompt, user_text, response_model, temperature, **_):
        return response_model(items=[
            {"id": a.id, "name": "НЕВА МТ 114 AS E4PC", "phase": "1ф", "design": "cabinet", "interface": "RS",
             "smart_890": "no", "confidence": "high", "reason": "AS — только активная"},
            {"id": b.id, "modification_id": mt115.id, "confidence": "high"},
        ])
    return fake


def _run(db, meter_type, **kwargs):
    run = proposals.start_run(db, kind="markup", label="тест", user_id=None)
    stats = proposals.preview(db, run.id, [meter_type.id], lambda s: markup.markup_type(s, s.get(type(meter_type), meter_type.id)),
                              **kwargs)
    proposals.finish_run(db, run.id, stats=stats)
    return run, stats


def _pending(db, run):
    return db.scalars(select(MeterMarketProposal).where(MeterMarketProposal.run_id == run.id,
                                                        MeterMarketProposal.status == "pending")).all()


def test_markup_goes_to_preview_and_nothing_changes_until_accepted(db_session, monkeypatch):
    meter_type, (mt115,) = _type(db_session, ["НЕBA MT 115 2AR E4"])
    a = _variant(db_session, meter_type.id, "НЕВА МТ 114 AS E4PC 5(60)A")
    b = _variant(db_session, meter_type.id, "НЕВА МТ 115 особое")
    monkeypatch.setattr(markup, "run_structured", _answer(a, b, mt115))

    run, stats = _run(db_session, meter_type)

    # Справочник не тронут: новой модификации нет, написания не привязаны.
    names = set(db_session.scalars(select(MeterMarketModification.name).where(MeterMarketModification.type_id == meter_type.id)))
    assert names == {"НЕBA MT 115 2AR E4"}
    db_session.refresh(a)
    db_session.refresh(b)
    assert a.modification_id is None and b.modification_id is None
    pending = _pending(db_session, run)
    kinds = sorted(p.kind for p in pending)
    assert kinds == ["mapping", "mapping", "mod_new"] and stats["proposals"] == 3

    listing = proposals.listing(db_session, run_id=run.id)
    assert listing["total"] == 3 and listing["fills"] == 3 and listing["changes"] == 0
    groups = {g["label"]: g for g in listing["types"][0]["groups"]}
    new_group = groups["НЕВА МТ 114 AS E4PC"]
    assert new_group["is_new"] and new_group["items"][0]["kind"] == "mod_new"
    assert {f["label"] for f in new_group["items"][0]["fields"]} >= {"интерфейс", "ПП 890", "исполнение"}

    # Принять привязку к новой модификации — модификация заводится сама.
    mapping = next(p for p in pending if p.kind == "mapping" and p.target_id == a.id)
    result = proposals.decide(db_session, accept=[mapping.id], reject=[], user_id=None)
    assert result["accepted"] == 1
    new = db_session.scalars(select(MeterMarketModification).where(
        MeterMarketModification.type_id == meter_type.id, MeterMarketModification.name == "НЕВА МТ 114 AS E4PC")).one()
    assert (new.interface, new.design, new.smart_890) == ("RS", "cabinet", False)
    db_session.refresh(a)
    assert (a.modification_id, a.mapped_by) == (new.id, "ai")
    parent = next(p for p in pending if p.kind == "mod_new")
    db_session.refresh(parent)
    assert parent.status == "accepted"
    assert db_session.scalars(select(MeterMarketEdit).where(MeterMarketEdit.action == "proposal_accept",
                                                            MeterMarketEdit.variant_id == a.id)).first() is not None


def test_reject_needs_reason_cascades_and_teaches_ai(db_session, monkeypatch):
    meter_type, (mt115,) = _type(db_session, ["НЕBA MT 115 2AR E4"])
    a = _variant(db_session, meter_type.id, "НЕВА МТ 114 AS E4PC 5(60)A")
    b = _variant(db_session, meter_type.id, "НЕВА МТ 115 особое")
    monkeypatch.setattr(markup, "run_structured", _answer(a, b, mt115))
    run, _ = _run(db_session, meter_type)
    new_mod = next(p for p in _pending(db_session, run) if p.kind == "mod_new")

    with pytest.raises(HTTPException) as err:
        proposals.decide(db_session, accept=[], reject=[new_mod.id], user_id=None)
    assert err.value.status_code == 422

    result = proposals.decide(db_session, accept=[], reject=[new_mod.id], user_id=None,
                              reason="114 AS — это МТ 114, отдельный тип", reason_kind="ai_wrong")
    # Отклонена модификация — отклонена и привязка к ней; привязка к существующей ждёт решения.
    assert result["rejected"] == 2
    left = _pending(db_session, run)
    assert [p.target_id for p in left] == [b.id]
    lesson = edits.lessons_block(db_session, meter_type.id)
    assert lesson and "отдельный тип" in lesson and "НЕВА МТ 114 AS E4PC" in lesson


def test_each_rejection_keeps_its_own_reason(db_session, monkeypatch):
    """08.12.2026: ошибки отмечают в разных таблицах и по разным поводам — у каждой своя причина (`rejections`);
    привязки отклонённой новой модификации получают её причину. Повтор id в двух причинах — 422."""

    meter_type, (mt115,) = _type(db_session, ["НЕBA MT 115 2AR E4"])
    a = _variant(db_session, meter_type.id, "НЕВА МТ 114 AS E4PC 5(60)A")
    b = _variant(db_session, meter_type.id, "НЕВА МТ 115 особое")
    monkeypatch.setattr(markup, "run_structured", _answer(a, b, mt115))
    run, _ = _run(db_session, meter_type)
    pending = _pending(db_session, run)
    new_mod = next(p for p in pending if p.kind == "mod_new")
    to_existing = next(p for p in pending if p.kind == "mapping" and p.target_id == b.id)

    with pytest.raises(HTTPException) as err:
        proposals.decide(db_session, accept=[], reject=[], user_id=None, rejections=[
            ([new_mod.id], "114 AS — отдельный тип", "ai_wrong"), ([new_mod.id], "другая причина", "ai_wrong"),
        ])
    assert err.value.status_code == 422

    result = proposals.decide(db_session, accept=[], reject=[], user_id=None, rejections=[
        ([new_mod.id], "114 AS — это МТ 114, отдельный тип", "ai_wrong"),
        ([to_existing.id], "«особое» — опечатка поверителя, не МТ 115", "verifier"),
    ])
    assert result["rejected"] == 3
    reasons = {p.target_id if p.kind == "mapping" else "mod": (p.reason, p.reason_kind) for p in db_session.scalars(
        select(MeterMarketProposal).where(MeterMarketProposal.run_id == run.id))}
    assert reasons["mod"] == ("114 AS — это МТ 114, отдельный тип", "ai_wrong")
    assert reasons[a.id] == ("114 AS — это МТ 114, отдельный тип", "ai_wrong")  # привязка к отклонённой модификации
    assert reasons[b.id] == ("«особое» — опечатка поверителя, не МТ 115", "verifier")


def test_analyst_value_is_truth_agreed_or_forgotten(db_session, monkeypatch):
    meter_type, (mt115,) = _type(db_session, ["НЕBA MT 115 2AR E4"])
    first = _variant(db_session, meter_type.id, "НЕВА МТ 115 особое")
    second = _variant(db_session, meter_type.id, "НЕВА МТ 115 другое")
    other = MeterMarketModification(type_id=meter_type.id, name="НЕВА МТ 115 иное", design="nd")
    db_session.add(other)
    db_session.flush()

    def fake(db, *, system_prompt, user_text, response_model, temperature, **_):
        return response_model(items=[{"id": first.id, "modification_id": mt115.id, "confidence": "high"},
                                     {"id": second.id, "modification_id": mt115.id, "confidence": "high"}])

    monkeypatch.setattr(markup, "run_structured", fake)
    run, _ = _run(db_session, meter_type)
    by_variant = {p.target_id: p for p in _pending(db_session, run)}

    # Пока предложение ждало, аналитик привязала первое написание так же, а второе — к другой модификации.
    first.modification_id, first.mapped_by = mt115.id, "manual"
    second.modification_id, second.mapped_by = other.id, "manual"
    db_session.flush()
    result = proposals.decide(db_session, accept=[by_variant[first.id].id, by_variant[second.id].id], reject=[], user_id=None)
    assert (result["agreed"], result["superseded"], result["accepted"]) == (1, 1, 0)
    db_session.refresh(second)
    assert second.modification_id == other.id  # её значение — истина
    actions = set(db_session.scalars(select(MeterMarketEdit.action).where(
        MeterMarketEdit.variant_id.in_([first.id, second.id]))))
    assert actions == {"proposal_agreed"}  # отброшенное не запоминается


def test_manual_attribute_never_proposed_and_auto_fill_applies_only_empty(db_session, monkeypatch):
    meter_type, (mt115,) = _type(db_session, ["НЕBA MT 115 2AR E4"])
    mt115.interface = "н/д"
    mt115.design = "nd"
    db_session.flush()
    characteristics.apply_attribute(db_session, mt115, "phase", "3ф", source="manual", status="confirmed")
    # Интерфейс ставило «правило»: ИИ предлагает перезаписать — это ждёт аналитика.
    filled = MeterMarketModification(type_id=meter_type.id, name="НЕВА МТ 115 2AR G4", phase="1ф", design="din")
    db_session.add(filled)
    db_session.flush()
    characteristics.apply_attribute(db_session, filled, "interface", "GSM", source="script", status="confirmed")

    def work(session):
        mod = session.get(MeterMarketModification, mt115.id)
        characteristics.apply_attribute(session, mod, "interface", "RS", source="ai", status="pending", reason="E4")
        characteristics.apply_attribute(session, mod, "phase", "1ф", source="ai", status="pending", force=True)
        other = session.get(MeterMarketModification, filled.id)
        characteristics.apply_attribute(session, other, "interface", "NB-IoT", source="ai", status="pending", reason="G4")
        return {}

    run = proposals.start_run(db_session, kind="nightly", label="ночь", user_id=None)
    stats = proposals.preview(db_session, run.id, [meter_type.id], work, auto_fill=True)
    db_session.refresh(mt115)
    db_session.refresh(filled)
    # Пустой интерфейс заполнен сразу; ручной тип ПУ не предложен вовсе; перезапись GSM ждёт решения.
    assert mt115.interface == "RS" and mt115.phase == "3ф"
    assert filled.interface == "GSM"
    left = _pending(db_session, run)
    assert [(p.field, p.old_value, p.new_value) for p in left] == [("interface", "GSM", "NB-IoT")]
    assert stats["auto_applied"] == 1 and stats["proposals"] == 1
    # Автозаполнение ночью — не решение человека: в журнал не пишется.
    assert db_session.scalars(select(MeterMarketEdit).where(MeterMarketEdit.modification_id == mt115.id)).first() is None


def test_remap_over_http_returns_preview(client, admin_token):
    from app.db.session import engine

    headers = {"Authorization": f"Bearer {admin_token}"}
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO meter_market_types (mit_number, notation, in_report, review_status) "
                              "VALUES ('99998-07', 'ПРЕДПРОСМОТР', true, 'included') RETURNING id")).scalar()
        mod = conn.execute(text("INSERT INTO meter_market_modifications (type_id, name, design) "
                                "VALUES (:t, 'ПРЕДПРОСМОТР 1', 'nd') RETURNING id"), {"t": t}).scalar()
        v = conn.execute(text("INSERT INTO meter_market_variants (type_id, raw, norm_key) "
                              "VALUES (:t, 'предпросмотр  1', 'пpeдпpocmotp1') RETURNING id"), {"t": t}).scalar()
    try:
        response = client.post("/meter-market/remap", json={}, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["run_id"] and body["proposals"] >= 1
        with engine.begin() as conn:
            assert conn.execute(text("SELECT modification_id FROM meter_market_variants WHERE id = :v"), {"v": v}).scalar() is None
        listing = client.get("/meter-market/proposals", params={"run_id": body["run_id"]}, headers=headers).json()
        item = next(i for ty in listing["types"] if ty["type_id"] == t for g in ty["groups"] for i in g["items"])
        assert item["change"] == "fill" and item["new"] == "ПРЕДПРОСМОТР 1"
        assert client.get("/meter-market/status", headers=headers).json()["proposals_pending"] >= 1
        decided = client.post("/meter-market/proposals/decide", json={"accept": [item["id"]]}, headers=headers)
        assert decided.status_code == 200 and decided.json()["accepted"] == 1
        with engine.begin() as conn:
            assert conn.execute(text("SELECT modification_id FROM meter_market_variants WHERE id = :v"), {"v": v}).scalar() == mod
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM meter_market_edits WHERE type_id = :t"), {"t": t})
            conn.execute(text("DELETE FROM meter_market_markup_runs WHERE id IN (SELECT run_id FROM meter_market_proposals WHERE type_id = :t)"), {"t": t})
            conn.execute(text("DELETE FROM meter_market_types WHERE id = :t"), {"t": t})


def test_user_data_never_offered_to_automation(db_session):
    """Раздел 165: автоматика трогает только то, чего пользователь не касался. Данные из Excel аналитика (без
    происхождения), принятое в предпросмотре и подтверждённое — не предлагаются; очищенное самим — снова можно."""

    meter_type, (mt115,) = _type(db_session, ["НЕBA MT 115 2AR E4"])
    excel = MeterMarketModification(type_id=meter_type.id, name="НЕВА МТ 115 из Excel", phase="1ф", design="din",
                                    interface="RS")  # импорт: происхождения у полей нет
    accepted = MeterMarketModification(type_id=meter_type.id, name="НЕВА МТ 115 принятое", design="nd")
    returned = MeterMarketModification(type_id=meter_type.id, name="НЕВА МТ 115 возвращённое", design="nd")
    db_session.add_all([excel, accepted, returned])
    db_session.flush()
    for mod in (accepted, returned):
        characteristics.apply_attribute(db_session, mod, "interface", "GSM", source="ai", status="pending")
    # «Принято» из предпросмотра — пометка осталась «ИИ», но решение человеческое (журнал).
    db_session.add(MeterMarketEdit(action="proposal_accept", type_id=meter_type.id, modification_id=accepted.id,
                                   changes={"interface": {"before": None, "after": "GSM", "source": "ai"}}))
    # Тот же интерфейс сначала подтверждён, потом пользователь сам его очистил — отдал автоматике.
    db_session.add(MeterMarketEdit(action="attribute_confirm", type_id=meter_type.id, modification_id=returned.id,
                                   changes={"interface:confirm": {"before": None, "after": "GSM"}}))
    db_session.add(MeterMarketEdit(action="modification", type_id=meter_type.id, modification_id=returned.id,
                                   changes={"interface": {"before": "GSM", "after": None}}))
    db_session.flush()

    def work(session):
        for mod_id in (excel.id, accepted.id, returned.id):
            mod = session.get(MeterMarketModification, mod_id)
            characteristics.apply_attribute(session, mod, "interface", "NB-IoT", source="ai", status="pending", force=True)
            characteristics.apply_attribute(session, mod, "phase", "3ф", source="ai", status="pending", force=True)
        return {}

    run = proposals.start_run(db_session, kind="markup", label="тест", user_id=None)
    proposals.preview(db_session, run.id, [meter_type.id], work)
    offered = {(p.target_id, p.field) for p in _pending(db_session, run)}
    assert (excel.id, "interface") not in offered and (excel.id, "phase") not in offered
    assert (accepted.id, "interface") not in offered
    assert (returned.id, "interface") in offered  # очистил сам — автоматике можно
    assert (accepted.id, "phase") in offered  # пустой тип ПУ никто не трогал — заполнение предлагается


def test_user_touched_after_run_is_superseded(db_session):
    """Пользователь подтвердил значение уже после запуска — принятие предложения его не перезапишет."""

    meter_type, (mt115,) = _type(db_session, ["НЕBA MT 115 2AR E4"])
    characteristics.apply_attribute(db_session, mt115, "interface", "RS", source="ai", status="pending")

    def work(session):
        mod = session.get(MeterMarketModification, mt115.id)
        characteristics.apply_attribute(session, mod, "interface", "GSM", source="ai", status="pending", force=True)
        return {}

    run = proposals.start_run(db_session, kind="markup", label="тест", user_id=None)
    proposals.preview(db_session, run.id, [meter_type.id], work)
    (proposal,) = _pending(db_session, run)
    db_session.add(MeterMarketEdit(action="attribute_confirm", type_id=meter_type.id, modification_id=mt115.id,
                                   changes={"interface:confirm": {"before": None, "after": "RS"}}))
    db_session.flush()
    result = proposals.decide(db_session, accept=[proposal.id], reject=[], user_id=None)
    assert result["superseded"] == 1
    db_session.refresh(mt115)
    assert mt115.interface == "RS"
