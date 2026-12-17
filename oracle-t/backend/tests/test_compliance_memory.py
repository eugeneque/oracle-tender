"""Память ответов модели матрицы (17.12.2026, раздел 225 ARCHITECTURE.md).

Повторный разбор с тем же входом не спрашивает модель заново; изменение карточки,
формулировки требования или новое исправление специалиста — спрашивает.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import app.services.compliance_service as compliance_module
from app.models.compliance_review import ComplianceVerdictReview, ReviewKind, ReviewReason
from app.models.compliance_verdict_cache import ComplianceVerdictCache
from app.services import compliance_verdict_cache
from app.services.compliance_service import evaluate_tender
from tests.test_compliance_lot_positions import (
    SINGLE,
    _add_product,
    _add_requirement,
    _make_manufacturer,
    _make_tender,
    _matrix,
    _naive_model,
)


def _spy(monkeypatch, brand: str) -> list[str]:
    asked: list[str] = []

    def model(db, *, user_text, **kwargs):
        if f"КАРТОЧКА ПРОИЗВОДИТЕЛЯ «{brand}»" in user_text:
            listing = user_text.split("ТРЕБОВАНИЯ ЗАКУПКИ:", 1)[1].split("\n\n", 1)[0]
            asked.extend(line.split(".", 1)[1].strip() for line in listing.strip().splitlines())
        return _naive_model(db, user_text=user_text, **kwargs)

    monkeypatch.setattr(compliance_module, "run_structured", model)
    return asked


def test_repeat_review_takes_answers_from_memory(db_session, client, admin_user, monkeypatch):
    tender = _make_tender(db_session)
    _add_requirement(db_session, tender, "Тип прибора: однофазный прямого включения")
    _add_requirement(db_session, tender, "Наличие журнала событий")
    maker = _make_manufacturer(db_session, "Память", [("ОФ-1", SINGLE)])
    asked = _spy(monkeypatch, maker.brand_name)

    first = evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert len(asked) == 2
    before = {text: (entry.status, entry.explanation) for text, entry in _matrix(db_session, tender, maker).items()}

    # Тот же вход — модель не спрашивается, матрица та же.
    asked.clear()
    second = evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert asked == []
    assert second.from_memory >= first.from_memory + 2
    after = {text: (entry.status, entry.explanation) for text, entry in _matrix(db_session, tender, maker).items()}
    assert after == before

    # Новое требование — спрашивается только оно.
    _add_requirement(db_session, tender, "Наличие оптического порта")
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert asked == ["Наличие оптического порта"]

    # Каталог изменился — карточка другая, модель спрашивается обо всём.
    asked.clear()
    _add_product(db_session, maker, "ОФ-2", {**SINGLE, "Максимальный ток": "80 А"})
    db_session.commit()
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert len(asked) == 3


def test_new_specialist_correction_invalidates_memory(db_session, client, admin_user, monkeypatch):
    tender = _make_tender(db_session)
    _add_requirement(db_session, tender, "Наличие журнала событий")
    maker = _make_manufacturer(db_session, "Прецедент", [("ОФ-1", SINGLE)])
    asked = _spy(monkeypatch, maker.brand_name)
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert len(asked) == 1
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert len(asked) == 1  # из памяти

    db_session.add(
        ComplianceVerdictReview(
            tender_id=tender.id,
            manufacturer_id=maker.id,
            user_id=admin_user.id,
            kind=ReviewKind.DISAGREE.value,
            corrected_status="not_meets",
            reason=ReviewReason.REQUIREMENT.value,
            comment="журнал нужен на 1000 событий",
            requirement_text="Наличие журнала событий на 1000 записей",
            requirement_key="наличие журнала событий на 1000 записей | x",
            model_status="meets",
            is_current=True,
        )
    )
    db_session.commit()
    asked.clear()
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert asked == ["Наличие журнала событий"]


def test_memory_expires_and_is_purged(db_session, client, admin_user, monkeypatch):
    tender = _make_tender(db_session)
    _add_requirement(db_session, tender, "Наличие журнала событий")
    maker = _make_manufacturer(db_session, "Срок", [("ОФ-1", SINGLE)])
    asked = _spy(monkeypatch, maker.brand_name)
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert len(asked) == 1  # второй раз — из памяти

    old = datetime.now(timezone.utc) - compliance_verdict_cache.TTL - timedelta(hours=1)
    db_session.query(ComplianceVerdictCache).filter(ComplianceVerdictCache.manufacturer_id == maker.id).update(
        {"created_at": old}
    )
    db_session.commit()
    asked.clear()
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert asked == ["Наличие журнала событий"]  # устаревшая запись не читается

    db_session.query(ComplianceVerdictCache).filter(ComplianceVerdictCache.manufacturer_id == maker.id).update(
        {"created_at": old}
    )
    db_session.commit()
    assert compliance_verdict_cache.purge(db_session) >= 1
    assert (
        db_session.query(ComplianceVerdictCache).filter(ComplianceVerdictCache.manufacturer_id == maker.id).count()
        == 0
    )
