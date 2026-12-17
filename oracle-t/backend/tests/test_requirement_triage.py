"""Вкладка «Требования» — очередь нераспознанного и решения специалиста (17.12.2026, раздел 228).

Решение обязано: в своей закупке сразу менять матрицу (ячейки, проценты, вид требования) и
переживать повторный анализ; в чужой — применяться к почти той же формулировке при извлечении.
"""

from __future__ import annotations

import pytest

import app.services.compliance_service as compliance_module
from app.models.analysis import ComplianceMatrixEntry, ComplianceStatus, Requirement, RequirementKind
from app.models.user import User
from app.services import requirement_triage_service
from app.services.compliance_service import ComplianceResult, evaluate_tender
from app.services.requirement_triage_service import Learned, TriageError
from app.services.tender_analysis import AnalysisOutcome, ExtractedRequirement, _replace_requirements

from tests.test_compliance_service import _add_requirement, _make_manufacturer, _make_tender, _verdict

pytestmark = pytest.mark.usefixtures("client")

SEAL = "Пломбирование крышки клеммной колодки пломбой энергоснабжающей организации"


def _model_says_no_data(monkeypatch):
    monkeypatch.setattr(
        compliance_module,
        "run_structured",
        lambda db, **kwargs: ComplianceResult(verdicts=[_verdict(1, ComplianceStatus.NO_DATA.value, source="none")]),
    )


def _statuses(db_session, requirement) -> set[str]:
    return {
        entry.status
        for entry in db_session.query(ComplianceMatrixEntry).filter(ComplianceMatrixEntry.requirement_id == requirement.id)
    }


def _extracted(text: str, kind: str = RequirementKind.PRODUCT.value) -> ExtractedRequirement:
    return ExtractedRequirement(
        text=text, normalized_text=text, kind=kind, criticality="important", group_name="",
        parameter_no=0, vendor="", vendor_exclusive=False, position="",
    )


def test_meets_all_corrects_every_cell(db_session, admin_user: User, monkeypatch):
    tender = _make_tender(db_session)
    requirement = _add_requirement(db_session, tender, text=SEAL)
    _make_manufacturer(db_session, with_catalog=True)
    _model_says_no_data(monkeypatch)
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert _statuses(db_session, requirement) == {ComplianceStatus.NO_DATA.value}

    with pytest.raises(TriageError):
        requirement_triage_service.decide(
            db_session, tender, requirement.id, decision="meets_all", parameter_no=None, kind=None,
            comment="", actor=admin_user,
        )
    requirement_triage_service.decide(
        db_session, tender, requirement.id, decision="meets_all", parameter_no=None, kind=None,
        comment="Пломбируется любой счётчик — у всех крышка клеммника под пломбу", actor=admin_user,
    )
    assert _statuses(db_session, requirement) == {ComplianceStatus.MEETS.value}
    db_session.refresh(requirement)
    assert requirement.verified_by_user
    # Пересчёт матрицы решение не теряет — это исправления ячеек.
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)
    assert _statuses(db_session, requirement) == {ComplianceStatus.MEETS.value}


def test_not_product_leaves_matrix_and_teaches_other_tenders(db_session, admin_user: User, monkeypatch):
    tender = _make_tender(db_session)
    requirement = _add_requirement(db_session, tender, text="Доставка товара до склада Заказчика силами Поставщика")
    _make_manufacturer(db_session, with_catalog=True)
    _model_says_no_data(monkeypatch)
    evaluate_tender(db_session, tender, actor=admin_user, use_manual_fallback=False)

    requirement_triage_service.decide(
        db_session, tender, requirement.id, decision="not_product", parameter_no=None, kind="supply",
        comment=None, actor=admin_user,
    )
    db_session.refresh(requirement)
    assert requirement.kind == RequirementKind.SUPPLY.value

    # Другая закупка: та же формулировка, модель снова назвала её требованием к товару.
    other = _make_tender(db_session)
    outcome = AnalysisOutcome()
    _replace_requirements(
        db_session, other,
        [_extracted("Доставка товара до склада заказчика силами поставщика."), _extracted("Класс точности 1")],
        None, outcome,
    )
    db_session.commit()
    kinds = {r.text: r.kind for r in db_session.query(Requirement).filter(Requirement.tender_id == other.id)}
    assert kinds["Доставка товара до склада заказчика силами поставщика."] == RequirementKind.SUPPLY.value
    assert kinds["Класс точности 1"] == RequirementKind.PRODUCT.value


def test_parameter_decision_is_learned_for_same_wording(db_session, admin_user: User, monkeypatch):
    tender = _make_tender(db_session)
    text = "Наличие встроенного датчика вскрытия корпуса и клеммной крышки с фиксацией в журнале событий"
    requirement = _add_requirement(db_session, tender, text=text)
    requirement_triage_service.decide(
        db_session, tender, requirement.id, decision="parameter", parameter_no=20, kind=None,
        comment=None, actor=admin_user,
    )
    db_session.refresh(requirement)
    assert requirement.parameter_no == 20

    taught = Learned(db_session).match(text.replace("Наличие", "Обязательно наличие"))
    assert taught is not None and taught.parameter_no == 20
    # Другое требование с общими словами решения не получает.
    assert Learned(db_session).match("Наличие журнала событий") is None

    with pytest.raises(TriageError):
        requirement_triage_service.decide(
            db_session, tender, requirement.id, decision="parameter", parameter_no=99, kind=None,
            comment=None, actor=admin_user,
        )


def test_triage_endpoint_returns_matrix_with_decision(client, admin_token):
    # Отдельная сессия с фиксацией: `db_session` теста серверу не виден.
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        tender = _make_tender(db)
        requirement = _add_requirement(db, tender, text=SEAL)
        tender_id, requirement_id = tender.id, requirement.id
    headers = {"Authorization": f"Bearer {admin_token}"}
    response = client.post(
        f"/tenders/{tender_id}/requirements/{requirement_id}/triage",
        json={"decision": "parameter", "parameter_no": 20},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["parameter_no"] for item in body["triage"]] == [20]
    assert body["triage"][0]["user_name"]
    bad = client.post(
        f"/tenders/{tender_id}/requirements/{requirement_id}/triage",
        json={"decision": "not_product", "kind": "product"},
        headers=headers,
    )
    assert bad.status_code == 422
    assert "работы, участник или поставка" in bad.json()["detail"]
    parameters = client.get("/catalog/meter-parameters", headers=headers).json()
    assert parameters[0] == {"no": 1, "name": "Наименование, тип прибора"}
