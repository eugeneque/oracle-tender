"""Документы закупки при одновременных запросах (16.12.2026, раздел 198 ARCHITECTURE.md).

На стенде весь API вставал на минуты: открытие карточки скачивало файлы внутри транзакции,
где уже была вставлена строка документа. Второй запрос за той же закупкой ждал блокировку
уникального ключа, каждый такой запрос держал соединение, и пул (5 + 10) кончался. Здесь —
два настоящих сеанса в двух потоках: второй обязан ответить сразу, а скачивание не должно
идти внутри транзакции."""

import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete

from app.adapters.base import DocumentRef, SourceAdapter
from app.db.session import SessionLocal
from app.models.source import Source
from app.models.tender import Tender
from app.models.tender_document import ParseStatus, TenderDocument, TenderDocumentCheck
from app.services import document_service

URL = "https://example.test/slow/tz.txt"


class _OneFileAdapter(SourceAdapter):
    source_key = "stub_slow_docs"

    def list_new_tenders(self, since):
        raise NotImplementedError

    def get_tender_details(self, external_id):
        raise NotImplementedError

    def download_documents(self, external_id, source_url=None):
        return [DocumentRef(file_name="ТЗ.txt", url=URL)]


@pytest.fixture
def slow_tender(monkeypatch, tmp_path):
    monkeypatch.setattr(document_service, "get_adapter", lambda key: _OneFileAdapter())
    monkeypatch.setattr(document_service, "get_storage_root", lambda: tmp_path)
    monkeypatch.setattr(document_service, "DELAY_BETWEEN_DOCUMENTS_SECONDS", 0)
    with SessionLocal() as db:
        source = Source(
            key=f"slowdocs_{uuid.uuid4().hex[:8]}",
            name="Медленная площадка",
            url="https://example.test",
            type="etp_federal_commercial",
            adapter_key="stub_slow_docs",
            adapter_status="implemented",
        )
        db.add(source)
        db.flush()
        tender = Tender(
            source_id=source.id,
            external_id=f"SLOW-{uuid.uuid4().hex[:6]}",
            title="Закупка с медленными файлами",
            currency="RUB",
            source_url="https://example.test/tender/slow",
        )
        db.add(tender)
        db.commit()
        tender_id, source_id = tender.id, source.id
    yield tender_id
    with SessionLocal() as db:
        db.execute(delete(TenderDocument).where(TenderDocument.tender_id == tender_id))
        db.execute(delete(TenderDocumentCheck).where(TenderDocumentCheck.tender_id == tender_id))
        db.execute(delete(Tender).where(Tender.id == tender_id))
        db.execute(delete(Source).where(Source.id == source_id))
        db.commit()


def test_second_request_does_not_wait_for_download(slow_tender, monkeypatch):
    started, release = threading.Event(), threading.Event()
    in_transaction: list[bool] = []
    first: dict = {}

    def slow_download(url, attempts=None):
        in_transaction.append(first["db"].in_transaction())
        started.set()
        release.wait(10)
        return "Техническое задание: счётчики".encode()

    monkeypatch.setattr(document_service, "_download_bytes", slow_download)

    def open_card():
        with SessionLocal() as db:
            first["db"] = db
            tender = db.get(Tender, slow_tender)
            first["result"] = document_service.sync_tender_documents_with_status(db, tender)

    worker = threading.Thread(target=open_card)
    worker.start()
    try:
        assert started.wait(10), "скачивание не началось"
        # Второй человек открывает ту же закупку, пока файл качается.
        began = time.monotonic()
        with SessionLocal() as db:
            documents, error = document_service.sync_tender_documents_with_status(
                db, db.get(Tender, slow_tender)
            )
            statuses = [doc.parse_status for doc in documents]
        elapsed = time.monotonic() - began
    finally:
        release.set()
        worker.join(15)

    assert elapsed < 2, f"второй запрос ждал скачивания {elapsed:.1f} с"
    assert error is None and statuses == [ParseStatus.PENDING.value]
    # Скачивание шло без открытой транзакции — соединение было в пуле.
    assert in_transaction == [False]
    documents, _ = first["result"]
    assert [doc.parse_status for doc in documents] == [ParseStatus.SUCCESS.value]
    assert "счётчики" in (documents[0].extracted_text or "")


def test_analysis_waits_for_files_another_request_downloads(slow_tender, monkeypatch):
    """Разбор (`wait=True`) не идёт по комплекту, у которого файл ещё «скачивается»."""

    started = threading.Event()

    def slow_download(url, attempts=None):
        started.set()
        time.sleep(1.5)
        return "Техническое задание: счётчики".encode()

    monkeypatch.setattr(document_service, "_download_bytes", slow_download)
    monkeypatch.setattr(document_service, "PENDING_POLL_SECONDS", 0.2)

    def open_card():
        with SessionLocal() as db:
            document_service.sync_tender_documents_with_status(db, db.get(Tender, slow_tender))

    worker = threading.Thread(target=open_card)
    worker.start()
    try:
        assert started.wait(10)
        with SessionLocal() as db:
            documents, _ = document_service.sync_tender_documents_with_status(
                db, db.get(Tender, slow_tender), wait=True
            )
            statuses = [doc.parse_status for doc in documents]
    finally:
        worker.join(15)
    assert statuses == [ParseStatus.SUCCESS.value]


def test_list_of_files_is_requested_without_transaction(slow_tender, monkeypatch):
    """Перечень файлов (запросы к площадке и ЕИС, с повторами — до минуты) — тоже без
    открытой транзакции."""

    seen: list[bool] = []
    holder: dict = {}

    def refs(tender):
        seen.append(holder["db"].in_transaction())
        return [DocumentRef(file_name="ТЗ.txt", url=URL)]

    monkeypatch.setattr(document_service, "list_document_refs", refs)
    monkeypatch.setattr(document_service, "_download_bytes", lambda url, attempts=None: b"text")
    with SessionLocal() as db:
        holder["db"] = db
        documents, error = document_service.sync_tender_documents_with_status(db, db.get(Tender, slow_tender))
    assert seen == [False]
    assert error is None and len(documents) == 1


def test_refresh_is_claimed_once(slow_tender, db_session):
    # Порядок фикстур: сессия теста откатывается раньше, чем удаляется закупка.
    tender = db_session.get(Tender, slow_tender)
    assert document_service._claim_refresh(db_session, tender, force=False)
    # Сразу же — уже занято: открытая вторая вкладка не начинает вторую сверку.
    assert not document_service._claim_refresh(db_session, tender, force=False)
    assert not document_service._claim_refresh(db_session, tender, force=True)


def test_stale_pending_file_is_downloaded_again():
    """Строка «скачивается», оставшаяся от упавшего процесса, не висит вечно: сверка берёт её
    как недокачанную, а свежая — нет (её качает другой запрос)."""

    now = datetime.now(timezone.utc)
    fresh = TenderDocument(parse_status=ParseStatus.PENDING.value, created_at=now)
    stale = TenderDocument(
        parse_status=ParseStatus.PENDING.value,
        created_at=now - document_service.PENDING_STALE - timedelta(minutes=1),
    )
    assert not document_service._download_failed(fresh)
    assert document_service._pending(fresh)
    assert document_service._download_failed(stale)
    assert not document_service._pending(stale)


def test_card_gets_pending_rows_and_files_come_after_response(slow_tender, monkeypatch):
    """Карточка не ждёт скачивания: строки «скачивается» — в ответе, файлы — после него."""

    monkeypatch.setattr(document_service, "_download_bytes", lambda url, attempts=None: b"TZ text")
    deferred: list = []
    with SessionLocal() as db:
        documents, error = document_service.sync_tender_documents_with_status(
            db, db.get(Tender, slow_tender), defer=lambda fn, *args: deferred.append((fn, args))
        )
        assert error is None
        assert [doc.parse_status for doc in documents] == [ParseStatus.PENDING.value]
    assert len(deferred) == 1
    fn, args = deferred[0]
    fn(*args)
    with SessionLocal() as db:
        documents = document_service.list_tender_documents(db, slow_tender)
        assert [doc.parse_status for doc in documents] == [ParseStatus.SUCCESS.value]
        check = db.get(TenderDocumentCheck, slow_tender)
        assert check is not None and check.listing_since is None and check.error is None


def test_parallel_first_opens_ask_platform_once(slow_tender, monkeypatch):
    """Несколько первых открытий подряд: перечень файлов запрашивает один, остальные ждут его
    итога (Госплан отвечает 429 на частые запросы) и не падают на отметке сверки."""

    calls: list[int] = []

    def slow_refs(tender):
        calls.append(1)
        time.sleep(1.0)
        return [DocumentRef(file_name="ТЗ.txt", url=URL)]

    monkeypatch.setattr(document_service, "list_document_refs", slow_refs)
    monkeypatch.setattr(document_service, "_download_bytes", lambda url, attempts=None: b"TZ text")
    monkeypatch.setattr(document_service, "LIST_POLL_SECONDS", 0.1)
    results: list = []

    def open_card():
        with SessionLocal() as db:
            documents, error = document_service.sync_tender_documents_with_status(
                db, db.get(Tender, slow_tender), defer=lambda *a: None
            )
            results.append((len(documents), error))

    workers = [threading.Thread(target=open_card) for _ in range(4)]
    for worker in workers:
        worker.start()
        time.sleep(0.05)
    for worker in workers:
        worker.join(15)
    assert len(calls) == 1
    assert results == [(1, None)] * 4


def test_listing_failure_is_shown_to_waiters(slow_tender, monkeypatch):
    """Перечень не получен — ждавший чужой запрос видит ту же причину, а не «документов нет»."""

    def failing_refs(tender):
        time.sleep(0.5)
        raise RuntimeError("площадка не ответила")

    monkeypatch.setattr(document_service, "list_document_refs", failing_refs)
    monkeypatch.setattr(document_service, "LIST_POLL_SECONDS", 0.1)
    results: list = []

    def open_card():
        with SessionLocal() as db:
            results.append(document_service.sync_tender_documents_with_status(db, db.get(Tender, slow_tender)))

    workers = [threading.Thread(target=open_card) for _ in range(2)]
    for worker in workers:
        worker.start()
        time.sleep(0.1)
    for worker in workers:
        worker.join(10)
    assert [error for _, error in results] == ["площадка не ответила"] * 2
