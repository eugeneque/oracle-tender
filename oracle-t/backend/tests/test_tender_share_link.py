"""Ссылка на закупку (16.12.2026, раздел 202 ARCHITECTURE.md).

Кнопка «Скопировать ссылку» в карточке даёт адрес `/tenders/<id>`; получатель открывает по нему
карточку закупки через `GET /tenders/{id}`. Его фильтры, профили отбора, решения модели и отметки
к этому запросу отношения иметь не должны: коллега прислал закупку — значит, её надо показать,
даже если в его собственном списке она отсеяна. Тест держит это обещание: закупка, которую список
прячет по всем слоям отбора сразу, по ссылке открывается и у администратора, и у менеджера.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models.source import Source
from app.models.tender import Tender
from app.models.user import User


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _hidden_everywhere() -> tuple[uuid.UUID, str]:
    """Закупка, которую список не покажет: не прошла профили, модель сказала «нет», человек
    отметил «Неактуальна», срок подачи прошёл."""

    marker = f"ссылкатест{uuid.uuid4().hex[:8]}"
    with SessionLocal() as session:
        source = Source(
            key=f"sharetest_{uuid.uuid4().hex[:8]}",
            name="Площадка для ссылки",
            url="https://example.test",
            type="etp_federal_commercial",
        )
        session.add(source)
        session.flush()
        tender = Tender(
            source_id=source.id,
            external_id=f"SHARE-{marker}",
            title=f"Ремонт кровли {marker}",
            status="collecting_bids",
            currency="RUB",
            source_url="https://example.test/tender/share",
            application_end=datetime.now(timezone.utc) - timedelta(days=3),
            passed_relevance_filter=False,
            ai_relevant=False,
            relevance_status="rejected",
        )
        session.add(tender)
        session.commit()
        return tender.id, marker


def _manager_token() -> str:
    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.username == "mgr_share"))
        if user is None:
            user = User(username="mgr_share", password_hash="x", full_name="Менеджер Ссылка", role="manager")
            session.add(user)
            session.commit()
        return create_access_token(str(user.id))


def test_shared_link_opens_tender_hidden_by_recipient_filters(client, admin_token):
    tender_id, marker = _hidden_everywhere()

    hidden = client.get(
        f"/tenders?search={marker}&only_profile_relevant=true&hide_expired=true"
        "&relevance_profile_default=true",
        headers=_headers(admin_token),
    )
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["items"] == []  # в списке получателя её нет…

    for token in (admin_token, _manager_token()):
        opened = client.get(f"/tenders/{tender_id}", headers=_headers(token))
        assert opened.status_code == 200, opened.text  # …а по ссылке — открывается
        assert opened.json()["id"] == str(tender_id)
        assert marker in opened.json()["title"]


def test_shared_link_needs_login(client):
    tender_id, _ = _hidden_everywhere()
    assert client.get(f"/tenders/{tender_id}").status_code == 401


def test_link_to_missing_tender_says_so(client, admin_token):
    missing = client.get(f"/tenders/{uuid.uuid4()}", headers=_headers(admin_token))
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Тендер не найден"
