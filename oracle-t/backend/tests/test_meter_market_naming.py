"""Полные обозначения вместо модификаций (08.12.2026, раздел 172).

Живой случай — НАРТИС-И100 (86199-22): рядом с записями аналитика «НАРТИС-И100-W112-2», «-W113-2» оказались
«модификации» «НАРТИС-И100-W112-2-A1R1-230-5-100A-ST-RS485-RF2400/1-P1-HKLMOQ1V3-D» и т. п., и «Предпросмотр»
предлагал перевести на них 1,6 млн поверок — это выглядело переименованием."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.models.meter_market import MeterMarketModification, MeterMarketProposal, MeterMarketType, MeterMarketVariant
from app.services import meter_market_characteristics as characteristics
from app.services import meter_market_dictionary as dictionary
from app.services import meter_market_markup as markup
from app.services import meter_market_naming as naming
from app.services import meter_market_proposals as proposals
from app.services.meter_market_normalize import modification_key

W112_2_RAW = "НАРТИС-И100-W112-2-A1R1-230-5-100A-ST-RS485-RF2400/1-P1-HKLMOQ1V3-D"
W112_2_60A = "НАРТИС-И100-W112-2-A1R1-230-5-60A-ST-RS485-RF2400/1-P1-HKLMOQ1V3-D"


def test_raw_designation_is_current_or_voltage_with_current():
    assert naming.is_raw_designation(W112_2_RAW, "НАРТИС-И100")
    assert naming.is_raw_designation("НАРТИС-И100-W113-2-A1R1-230-5-80", "НАРТИС-И100")  # ток без «A»
    assert not naming.is_raw_designation("НАРТИС-И100-W112-2", "НАРТИС-И100")
    assert not naming.is_raw_designation("Меркурий 230 ART-03 CLN", "Меркурий 230")  # 230 — номер модели
    assert not naming.is_raw_designation("Меркурий 230 ART-03 CLN", None)  # за 230 не число — не напряжение
    assert naming.parameter_tokens(W112_2_RAW, "НАРТИС-И100") == ["230", "100A"]
    # Токены полного обозначения больше не «допустимы»: в чистых именах их нет.
    assert naming.parameter_tokens("НАРТИС-И100-SP1-230-5-100A", "НАРТИС-И100", ["НАРТИС-И100-SP1"]) == ["230", "100A"]


def _nartis(db, extra=()):
    code = f"9{uuid.uuid4().int % 10000:04d}-22"
    meter_type = MeterMarketType(mit_number=code, notation="НАРТИС-И100", in_report=True, mpi_years=16)
    db.add(meter_type)
    db.flush()
    mods = {}
    for name, design, interface in [
        ("НАРТИС-И100-W112", "cabinet", "RS, GSM"),
        ("НАРТИС-И100-W112-2", "cabinet", "RS, GSM"),
        ("НАРТИС-И100-W113-2", "din", "RS, RF"),
        ("НАРТИС-И100-SP1", "split", "RS, RF"),
        *extra,
    ]:
        mod = MeterMarketModification(type_id=meter_type.id, name=name, phase="1ф", design=design, interface=interface,
                                      mpi_years=16, in_rpp=True, score=110.0)
        db.add(mod)
        mods[name] = mod
    db.flush()
    return meter_type, mods


def _variant(db, type_id, raw, mod=None, count=10, mapped_by="auto"):
    variant = MeterMarketVariant(type_id=type_id, raw=raw, norm_key=modification_key(raw),
                                 modification_id=mod.id if mod else None, mapped_by=mapped_by if mod else None)
    db.add(variant)
    db.flush()
    db.execute(text("INSERT INTO meter_verification_monthly (variant_id, month, count) VALUES (:v, '2026-07-01', :c)"),
               {"v": variant.id, "c": count})
    return variant


def test_raw_ids_respect_type_convention_and_user_records(db_session):
    meter_type, mods = _nartis(db_session, [(W112_2_RAW, "cabinet", "RS, ZigBee")])
    raw = mods[W112_2_RAW]
    assert naming.raw_designation_ids(db_session, [meter_type.id]) == {raw.id}
    # Аналитик держит ток в имени у большинства записей (ФОБОС) — это его манера, не мусор.
    fobos = MeterMarketType(mit_number=f"9{uuid.uuid4().int % 10000:04d}-17", notation="ФОБОС 1")
    db_session.add(fobos)
    db_session.flush()
    for name in ("ФОБОС 1 230В 5(80)А IQOLM(1)-C", "ФОБОС 1 230В 5(100)А IQORLM(2)-C", "ФОБОС 1"):
        db_session.add(MeterMarketModification(type_id=fobos.id, name=name))
    db_session.flush()
    assert naming.raw_designation_ids(db_session, [fobos.id]) == set()
    # Запись, которую правил человек, — его: уборка её не трогает.
    characteristics.apply_attribute(db_session, raw, "interface", "RS, ZigBee", source="manual", status="confirmed")
    assert naming.raw_designation_ids(db_session, [meter_type.id]) == set()


def test_cleanup_goes_through_preview_and_drops_empty_record(db_session):
    """2256 → 24: написания уходят к «W112-2», интерфейс полного обозначения остаётся у написания, пустая
    запись удаляется после принятия; «Почему» — уборка, а не «совпало с шаблоном»."""

    meter_type, mods = _nartis(db_session, [(W112_2_RAW, "cabinet", "RS, ZigBee")])
    raw, parent = mods[W112_2_RAW], mods["НАРТИС-И100-W112-2"]
    a = _variant(db_session, meter_type.id, W112_2_RAW, raw, count=1425)
    b = _variant(db_session, meter_type.id, W112_2_60A, raw, count=1_630_591)
    manual = _variant(db_session, meter_type.id, W112_2_RAW + " ", raw, mapped_by="manual")

    plan = naming.merge_plan(db_session, [meter_type.id])
    assert [(p["name"], p["parent_name"], p["variants"]) for p in plan] == [(W112_2_RAW, "НАРТИС-И100-W112-2", 3)]

    run = proposals.start_run(db_session, kind="remap", label="тест", user_id=None)
    stats = proposals.preview(db_session, run.id, [meter_type.id], lambda s: naming.merge(s, [meter_type.id]))
    assert stats["merge_variants"] == 2
    db_session.refresh(a)
    assert a.modification_id == raw.id  # до принятия справочник не тронут
    listing = proposals.listing(db_session, run_id=run.id)
    items = [i for g in listing["types"][0]["groups"] for i in g["items"]]
    mapping = [i for i in items if i["kind"] == "mapping"]
    assert {i["new"] for i in mapping} == {"НАРТИС-И100-W112-2"}
    assert all(i["why_by"] == "cleanup" and "полное обозначение" in i["why"] for i in mapping)
    interface = [i for i in items if i["kind"] == "variant_field" and i["field"] == "interface"]
    assert {i["new"] for i in interface} == {"RS, ZigBee"}

    ids = [p.id for p in db_session.scalars(select(MeterMarketProposal).where(MeterMarketProposal.run_id == run.id))]
    result = proposals.decide(db_session, accept=ids, reject=[], user_id=None)
    assert result["accepted"] == len(ids), result
    db_session.refresh(manual)
    assert manual.modification_id == raw.id, (manual.modification_id, manual.mapped_by, manual.raw)
    for v in (a, b):
        db_session.refresh(v)
        assert v.modification_id == parent.id and v.interface == "RS, ZigBee"
    # Ручная привязка осталась — запись не пустая, не удаляется.
    assert result.get("dropped", 0) == 0 and db_session.get(MeterMarketModification, raw.id) is not None
    db_session.delete(manual)
    db_session.flush()
    assert naming.drop_empty(db_session, [meter_type.id]) == 1
    assert db_session.execute(text("SELECT count(*) FROM meter_market_modifications WHERE id = :i"), {"i": raw.id}).scalar() == 0


def test_cleanup_other_design_goes_to_short_sibling(db_session):
    """2257 «…-W113-2-…» шкафное при «W113-2» на DIN — не к W113-2, а в «НАРТИС-И100-W113-2 (шкафное)»."""

    raw_name = "НАРТИС-И100-W113-2-A1R1-230-5-100A-ST-RS485-RF868/1-P1-EHKLMOQ1V3-D"
    meter_type, mods = _nartis(db_session, [(raw_name, "cabinet", "RS, RF")])
    variant = _variant(db_session, meter_type.id, raw_name, mods[raw_name])
    naming.merge(db_session, [meter_type.id])
    db_session.refresh(variant)
    target = db_session.get(MeterMarketModification, variant.modification_id)
    assert target.name == "НАРТИС-И100-W113-2 (шкафное)" and target.design == "cabinet" and target.in_rpp


def test_remap_auto_and_ai_never_target_raw_designation(db_session, monkeypatch):
    meter_type, mods = _nartis(db_session, [(W112_2_RAW, "cabinet", "RS, ZigBee")])
    raw, parent = mods[W112_2_RAW], mods["НАРТИС-И100-W112-2"]
    # Шаблон: полное обозначение не шаблон, написание — к записи аналитика.
    loose = _variant(db_session, meter_type.id, W112_2_60A)
    dictionary.remap_auto(db_session, meter_type.id)
    db_session.refresh(loose)
    assert loose.modification_id != raw.id

    # ИИ указал полное обозначение по id — не применяем; назвал новое имя с током — не заводим.
    a = _variant(db_session, meter_type.id, "НАРТИС-И100-W112-2 особое", parent)
    b = _variant(db_session, meter_type.id, "НАРТИС-И100-SP1-A1R1-230-5-100A-SS-RF433/1-P1-EHKMOQ1V3-D")
    seen = {}

    def fake(db, *, system_prompt, user_text, response_model, **_):
        seen["text"] = user_text
        return response_model(items=[
            {"id": a.id, "modification_id": raw.id, "interface": "RS, ZigBee", "confidence": "high"},
            {"id": b.id, "name": "НАРТИС-И100-SP1-A1R1-230-5-100A-SS-RF433/1-P1-EHKMOQ1V3-D", "phase": "1ф",
             "design": "split", "interface": "RF", "confidence": "high"},
        ])

    monkeypatch.setattr(markup, "run_structured", fake)
    markup.markup_type(db_session, meter_type, recheck=True)
    db_session.refresh(a)
    db_session.refresh(b)
    assert a.modification_id == parent.id
    assert b.modification_id != raw.id
    names = set(db_session.scalars(select(MeterMarketModification.name).where(MeterMarketModification.type_id == meter_type.id)))
    assert not any("230" in n and n != W112_2_RAW for n in names)
    # Модель не видит полное обозначение образцом.
    assert W112_2_RAW not in seen["text"].split("Написания из поверок")[0]


def test_recheck_keeps_current_record_when_other_is_the_same_execution(db_session, monkeypatch):
    """Модель при перепроверке выбирала из двух подходящих записей более длинную: «W112» → «W112-2» с теми же
    фазой, исполнением и интерфейсом. Для отчёта это ничего не меняло, а в предпросмотре выглядело
    переименованием."""

    meter_type, mods = _nartis(db_session)
    variant = _variant(db_session, meter_type.id, "НАРТИС-И100-W112 G/2", mods["НАРТИС-И100-W112"])

    def fake(db, *, response_model, **_):
        return response_model(items=[{"id": variant.id, "modification_id": mods["НАРТИС-И100-W112-2"].id,
                                      "interface": "RS, GSM", "confidence": "high"}])

    monkeypatch.setattr(markup, "run_structured", fake)
    markup.markup_type(db_session, meter_type, recheck=True)
    db_session.refresh(variant)
    assert variant.modification_id == mods["НАРТИС-И100-W112"].id


def test_night_does_not_create_modifications_and_rename_before_accept(db_session):
    meter_type, mods = _nartis(db_session)
    variant = _variant(db_session, meter_type.id, "НАРТИС-И100-W121-2 G/2")

    def work(session):
        mod = MeterMarketModification(type_id=meter_type.id, name="НАРТИС-И100-W121-2", phase="1ф", design="cabinet")
        session.add(mod)
        session.flush()
        session.execute(text("UPDATE meter_market_variants SET modification_id = :m, mapped_by = 'ai' WHERE id = :v"),
                        {"m": mod.id, "v": variant.id})
        return {}

    run = proposals.start_run(db_session, kind="nightly", label="ночь", user_id=None)
    stats = proposals.preview(db_session, run.id, [meter_type.id], work, auto_fill=True)
    assert stats["auto_applied"] == 0
    db_session.refresh(variant)
    assert variant.modification_id is None
    pending = db_session.scalars(select(MeterMarketProposal).where(MeterMarketProposal.run_id == run.id)).all()
    new = next(p for p in pending if p.kind == "mod_new")
    mapping = next(p for p in pending if p.kind == "mapping")

    with pytest.raises(HTTPException) as error:
        proposals.decide(db_session, accept=[new.id, mapping.id], reject=[], user_id=None,
                         renames={new.id: "НАРТИС-И100-W121-2-A1R1-230-5-60A"})
    assert error.value.status_code == 422
    proposals.decide(db_session, accept=[new.id, mapping.id], reject=[], user_id=None,
                     renames={new.id: "НАРТИС-И100-W111-2"})
    db_session.refresh(variant)
    target = db_session.get(MeterMarketModification, variant.modification_id)
    assert target.name == "НАРТИС-И100-W111-2"


def test_fgis_sync_skips_full_designations_next_to_analyst_records(db_session):
    from types import SimpleNamespace

    from app.models.meter_market import MeterMarketManufacturer
    from app.services import meter_market_sync

    meter_type, mods = _nartis(db_session)
    maker = MeterMarketManufacturer(name=f"Завод НАРТИС {uuid.uuid4().hex[:6]}")
    db_session.add(maker)
    db_session.flush()
    meter_type.manufacturer_id = maker.id
    db_session.flush()
    result = SimpleNamespace(
        si_code=meter_type.mit_number, type_name="Счетчики электрической энергии однофазные", notation="НАРТИС-И100",
        valid_to=None, mpi_months=None, description_type_version=None, description_type_url=None,
        description_type_mirror_url=None, tested_modifications=[W112_2_RAW, "НАРТИС-И100-W131"],
    )
    adapter = SimpleNamespace(search_by_manufacturer=lambda *a, **k: [result])
    stats = meter_market_sync.sync_manufacturer(db_session, maker, adapter=adapter)
    names = set(db_session.scalars(select(MeterMarketModification.name).where(MeterMarketModification.type_id == meter_type.id)))
    assert W112_2_RAW not in names and "НАРТИС-И100-W131" in names
    assert stats.skipped_designations == 1


# ── 09.12.2026, раздел 173: записи ИИ ради другого канала связи ─────────────────────────────────────

SP31_RAW = "НАРТИС-И300-SP31-A1R1-230-5-100A-SN-RF2400/1-RF433/1-P1-EHKMOQ1V3-D"


def test_name_only_from_spelling_codes():
    assert naming.foreign_tokens("НАРТИС-И300 SP31 RF ZigBee", SP31_RAW, "НАРТИС-И300") == ["RF", "ZigBee"]
    assert naming.foreign_tokens("НАРТИС-И300 SP31", SP31_RAW, "НАРТИС-И300") == []
    assert naming.foreign_tokens("НЕВА МТ 114 AS E4PC", "НЕВА МТ 114 AS E4PC 5(60)A", "НЕВА МТ 1") == []
    assert naming.foreign_tokens("НЕВА СТ221 G3", "НЕВА СТ221.1 BCS-G3E", "НЕВА СТ2") == []
    # Канал, который поверитель написал отдельным кодом, допустим («i-prom.3 …-M-RF-…»).
    assert naming.foreign_tokens("i-prom.3 M-RF", "i-prom.3-1/2-M-RF-Y-Y", "i-prom.3") == []


def _i300(db):
    code = f"9{uuid.uuid4().int % 10000:04d}-22"
    meter_type = MeterMarketType(mit_number=code, notation="НАРТИС-И300", in_report=True, mpi_years=16)
    db.add(meter_type)
    db.flush()
    mods = {}
    for name, interface, comment in [
        ("НАРТИС-И300 SP31", "ZigBee", None),
        ("НАРТИС-И300 SP31 RF RS", "RS, RF", None),  # запись аналитика с каналами в имени — его манера
        ("НАРТИС-И300 SP31 RF", "RF", "Заведено ИИ по структуре условного обозначения (13.11.2026): SP31 — сплит; RF"),
        ("НАРТИС-И300 SP31 RF ZigBee", "RF, ZigBee", "Заведено ИИ по структуре условного обозначения (08.12.2026): RF"),
    ]:
        mod = MeterMarketModification(type_id=meter_type.id, name=name, phase="3ф", design="split", interface=interface,
                                      comment=comment, smart_890=True)
        db.add(mod)
        mods[name] = mod
    db.flush()
    return meter_type, mods


def test_interface_split_records_found_and_merged(db_session):
    meter_type, mods = _i300(db_session)
    parent = mods["НАРТИС-И300 SP31"]
    splits = naming.interface_split_ids(db_session, [meter_type.id])
    assert splits == {mods["НАРТИС-И300 SP31 RF"].id: parent.id, mods["НАРТИС-И300 SP31 RF ZigBee"].id: parent.id}
    assert mods["НАРТИС-И300 SP31 RF RS"].id not in naming.junk_ids(db_session, [meter_type.id])

    variant = _variant(db_session, meter_type.id, "НАРТИС-И300-SP31-A1R1-230-5-100A-SN-RF433/1-P1-EHKMOQ1V3-D",
                       mods["НАРТИС-И300 SP31 RF"], count=47_038)
    naming.merge(db_session, [meter_type.id])
    db_session.refresh(variant)
    assert variant.modification_id == parent.id and variant.interface == "RF"
    why = db_session.info["markup_why"][("variant", meter_type.id, variant.norm_key)]
    assert why["by"] == "cleanup" and "ради другого канала" in why["reason"]


def test_accepted_in_preview_is_analyst_decision(db_session):
    from app.models.meter_market import MeterMarketEdit
    from app.models.user import User

    meter_type, mods = _i300(db_session)
    user = User(username=f"mm_{uuid.uuid4().hex[:6]}", password_hash="x", full_name="Аналитик")
    db_session.add(user)
    db_session.flush()
    db_session.add(MeterMarketEdit(user_id=user.id, action="proposal_accept", type_id=meter_type.id,
                                   changes={"name": {"before": None, "after": "НАРТИС-И300 SP31 RF"}}))
    db_session.flush()
    assert mods["НАРТИС-И300 SP31 RF"].id not in naming.interface_split_ids(db_session, [meter_type.id])


def test_ai_does_not_create_record_for_another_channel(db_session):
    meter_type, mods = _i300(db_session)
    parent = mods["НАРТИС-И300 SP31"]
    a = _variant(db_session, meter_type.id, SP31_RAW)
    b = _variant(db_session, meter_type.id, "НАРТИС-И300-SP31-A1R1-230-5-100A-TN-RF433/1-P1-EHKMOQ1V3-D")
    spellings = [{"id": v.id, "raw": v.raw, "norm_key": v.norm_key, "current": None, "count": 10} for v in (a, b)]
    answer = markup.MarkupAnswer(items=[
        {"id": a.id, "name": "НАРТИС-И300 SP31 Bluetooth ZigBee", "phase": "3ф", "design": "split",
         "interface": "ZigBee", "confidence": "high"},
        {"id": b.id, "modification_id": parent.id, "interface": "RF", "confidence": "high", "reason": "RF433 — радио 433"},
    ])
    stats = markup.apply_answer(db_session, meter_type, spellings, answer)
    db_session.refresh(a)
    db_session.refresh(b)
    # Имя с каналами, которых нет в написании, не заводится; привязка к записи с другим интерфейсом — принимается,
    # а канал записывается написанию.
    assert a.modification_id is None and stats["created"] == 0
    assert b.modification_id == parent.id and b.interface == "RF" and b.interface_source == "ai"
    # Записи ИИ ради канала модель больше не видит образцом.
    text_ = markup._user_text(meter_type, [m for m in mods.values()
                                           if m.id not in naming.junk_ids(db_session, [meter_type.id])], spellings, None)
    assert "SP31 RF ZigBee" not in text_ and "SP31 RF RS" in text_


def test_listing_shows_what_changes_in_report(db_session):
    """Раздел 174: у переноса написания — тип правки и характеристики, которые сменятся вместе с записью; интерфейс,
    который у написания свой, от переноса не меняется и в разнице не показывается."""

    meter_type, mods = _i300(db_session)
    split = mods["НАРТИС-И300 SP31 RF"]
    split.smart_890 = False
    db_session.flush()
    variant = _variant(db_session, meter_type.id, "НАРТИС-И300-SP31-A1R1-230-5-100A-SN-RF433/1-P1-EHKMOQ1V3-D", split)
    run = proposals.start_run(db_session, kind="remap", label="тест", user_id=None)
    proposals.preview(db_session, run.id, [meter_type.id], lambda s: naming.merge(s, [meter_type.id]))
    items = [i for t in proposals.listing(db_session, run_id=run.id)["types"] for g in t["groups"] for i in g["items"]]
    mapping = next(i for i in items if i["kind"] == "mapping" and i["label"] == variant.raw)
    assert mapping["type_label"] == "Перенос написания" and mapping["old_junk"] is True
    assert mapping["diff"] == [{"field": "smart_890", "label": "ПП 890", "old": "не соответствует", "new": "соответствует"}]
    field = next(i for i in items if i["kind"] == "variant_field")
    assert field["type_label"] == "Заполнение у написания" and field["new"] == "RF"
