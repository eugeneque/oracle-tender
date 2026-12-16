"""Задача «Справочник продукции» не держит транзакцию, пока ждёт ФГИС, сайты и модели ИИ
(16.12.2026, раздел 200 ARCHITECTURE.md).

На стенде проход обучения 36 минут висел «idle in transaction»: ФГИС отвечал таймаутами,
а сессия задачи так и не закрыла транзакцию, открытую первым чтением. Здесь сеть подменена
на уровне транспорта httpx — запросы проходят весь настоящий путь (`FgisAdapter` →
`fetch_with_retry` → гейт), и в момент каждого запроса проверяется, открыта ли транзакция."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from app.adapters import fgis, http_utils
from app.db import network_gate
from app.db.network_gate import before_network, released_during_network
from app.core.config import get_settings
from app.models.manufacturer import Manufacturer
from app.services import catalog_learning, characteristic_extraction, fgis_description_ingest
from tests.test_registry_learning import I100_CARD, W115, _product, _si_type, manufacturer  # noqa: F401


@pytest.fixture
def network(monkeypatch, db_session):
    """Подмена сети: `handler(request)` отвечает, а в `seen` пишется, была ли у сессии теста
    открытая транзакция в момент запроса."""

    seen: list[tuple[str, bool]] = []
    state: dict = {"handler": None}

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), db_session.in_transaction()))
        return state["handler"](request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    monkeypatch.setattr(http_utils.time, "sleep", lambda seconds: None)
    state["seen"] = seen
    return state


def _card_response(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"response": {"docs": [I100_CARD]}}, request=request)


# --- Гейт ------------------------------------------------------------------------------


class TestGate:
    def test_read_only_transaction_is_released_and_objects_stay_loaded(self, db_session, manufacturer):
        with released_during_network(db_session):
            item = db_session.scalar(select(Manufacturer).where(Manufacturer.id == manufacturer.id))
            assert db_session.in_transaction()
            before_network()
            assert not db_session.in_transaction()
            # Объект не устарел: значение читается без нового запроса (транзакция не открылась).
            assert item.legal_name == manufacturer.legal_name
            assert not db_session.in_transaction()

    def test_outside_the_job_nothing_is_released(self, db_session, manufacturer):
        db_session.scalar(select(Manufacturer).where(Manufacturer.id == manufacturer.id))
        before_network()
        assert db_session.in_transaction()

    @pytest.mark.parametrize("how", ["pending", "flushed", "for_update", "nested"])
    def test_transaction_that_holds_something_is_left_alone(self, db_session, manufacturer, how):
        """Записи и блокировки вызывающего кода гейт не фиксирует: тот мог рассчитывать
        откатить их целиком."""

        with released_during_network(db_session):
            item = db_session.get(Manufacturer, manufacturer.id)
            if how == "pending":
                item.website = "https://example.test/changed"
            elif how == "flushed":
                item.website = "https://example.test/changed"
                db_session.flush()
            elif how == "for_update":
                db_session.scalar(select(Manufacturer).where(Manufacturer.id == manufacturer.id).with_for_update())
            else:
                db_session.begin_nested()
            before_network()
            assert db_session.in_transaction()
            db_session.rollback()

    def test_queue_task_runs_with_the_gate(self, db_session, manufacturer, monkeypatch):
        from app.models.catalog_queue import CatalogQueueStatus
        from app.services import catalog_queue_service
        from app.services.catalog_queue_service import TaskOutcome

        seen: list = []

        def handler(db, task):
            seen.append(network_gate.active_session())
            return TaskOutcome(message="готово")

        catalog_learning.register()
        monkeypatch.setitem(catalog_queue_service._HANDLERS, catalog_learning.ADAPTER_KEY, handler)
        task = catalog_learning.enqueue(db_session, manufacturer, run_now=False)

        assert catalog_queue_service.run_task(db_session, task) == CatalogQueueStatus.SUCCESS
        assert seen == [db_session]
        assert network_gate.active_session() is None


# --- Шаги справочника ---------------------------------------------------------------------


def test_card_refresh_does_not_wait_for_fgis_in_a_transaction(db_session, manufacturer, network):
    """Перечитывание карточек ФГИС: правка одной карточки сохраняется до запроса следующей.
    Раньше весь проход (десятки карточек по 4,5 мин при таймаутах) шёл одной транзакцией."""

    first = _si_type(db_session, manufacturer, tested_modifications=None, mit_uuid="uuid-1")
    second = _si_type(db_session, manufacturer, tested_modifications=None, mit_uuid="uuid-2")
    network["handler"] = _card_response

    with released_during_network(db_session):
        refreshed = catalog_learning.refresh_cards(db_session, manufacturer, adapter=fgis.FgisAdapter())

    assert refreshed == 2
    assert len(network["seen"]) == 2
    assert [in_tx for _url, in_tx in network["seen"]] == [False, False]
    for si_type in (first, second):
        db_session.refresh(si_type)
        assert W115 in si_type.tested_modifications


def test_description_is_downloaded_and_read_without_open_transaction(
    db_session, manufacturer, network, monkeypatch
):
    """«Описание типа»: факты карточки сохраняются до скачивания, файл качается и модель
    читает его без открытой транзакции."""

    si_type = _si_type(db_session, manufacturer, description_type_url="https://fgis.example/doc.txt")
    product = _product(db_session, manufacturer, "НАРТИС-И100", si_type_id=si_type.id)
    network["handler"] = lambda request: httpx.Response(200, content="Текст описания типа".encode(), request=request)
    model_calls: list[bool] = []

    def fake_read(db, *, text, document_source):
        before_network()  # как клиент модели перед запросом
        model_calls.append(db.in_transaction())
        return characteristic_extraction.DocumentReading(characteristics=[], chunks_processed=1)

    monkeypatch.setattr(characteristic_extraction, "read_characteristics", fake_read)

    with released_during_network(db_session):
        outcome = fgis_description_ingest.ingest_description_types(
            db_session, manufacturer, adapter=fgis.FgisAdapter()
        )

    assert outcome.documents_fetched == 1 and outcome.documents_read == 1
    assert network["seen"] == [("https://fgis.example/doc.txt", False)]
    assert model_calls == [False]
    db_session.refresh(product)
    assert product.fgis_description_read_version == "2"


# --- ФГИС не отвечает ----------------------------------------------------------------------


def test_unanswered_fgis_is_not_asked_again_for_a_while(db_session, manufacturer, network):
    """Два сбоя подряд — реестр недоступен: остальные карточки прохода не ждут своих таймаутов,
    шаг сразу получает «ФГИС не отвечает»."""

    for index in range(4):
        _si_type(db_session, manufacturer, tested_modifications=None, mit_uuid=f"uuid-{index}")

    def timeout(request):
        raise httpx.ConnectTimeout("timed out", request=request)

    network["handler"] = timeout
    adapter = fgis.FgisAdapter()

    assert catalog_learning.refresh_cards(db_session, manufacturer, adapter=adapter) == 0

    attempts = get_settings().http_retry_attempts
    assert len(network["seen"]) == fgis.OUTAGE_AFTER_FAILURES * attempts  # дальше — ни одного запроса
    assert len(adapter.errors) == 4
    assert all("ФГИС не отвечает" in error for error in adapter.errors[fgis.OUTAGE_AFTER_FAILURES:])
    assert fgis.outage_reason() is not None


def test_fgis_answer_clears_the_outage(db_session, manufacturer, network):
    def timeout(request):
        raise httpx.ConnectTimeout("timed out", request=request)

    network["handler"] = timeout
    adapter = fgis.FgisAdapter()
    adapter.enrich_from_card(fgis.SiSearchResult(si_code="1-01", mit_uuid="a"))
    assert fgis.outage_reason() is None  # один сбой — ещё не «лежит»

    network["handler"] = _card_response
    result = adapter.enrich_from_card(fgis.SiSearchResult(si_code="1-02", mit_uuid="b", notation="НАРТИС-И100"))
    assert W115 in result.tested_modifications

    network["handler"] = timeout
    adapter.enrich_from_card(fgis.SiSearchResult(si_code="1-03", mit_uuid="c"))
    assert fgis.outage_reason() is None  # счёт сбоев начался заново


def test_description_goes_to_the_mirror_while_fgis_is_down(network):
    for _ in range(fgis.OUTAGE_AFTER_FAILURES):
        fgis._note_failure()
    network["handler"] = lambda request: httpx.Response(200, content=b"text from mirror", request=request)

    text = fgis.FgisAdapter().fetch_description_type_text(
        "https://fgis.gost.ru/file.txt", mirror_url="https://all-pribors.ru/docs/file.txt"
    )

    assert text == "text from mirror"
    assert [url for url, _ in network["seen"]] == ["https://all-pribors.ru/docs/file.txt"]



def test_document_check_asks_sites_without_open_transaction(db_session, network, monkeypatch):
    """Сверка документов по СИ: итог каждого документа сохраняется до запроса следующего.
    Раньше сотни адресов с паузами между ними шли одной транзакцией с правками строк."""

    from app.services import document_registry_service as registry
    from app.services.product_manual_ingest import RobotsGate
    from tests.test_document_registry import _documents, _manufacturer
    from tests.test_document_registry import _product as _linked_product

    monkeypatch.setattr(RobotsGate, "_load", lambda self, origin: None)
    monkeypatch.setattr(registry, "_throttle", lambda url, last, gate: None)
    maker = _manufacturer(db_session)
    _linked_product(
        db_session,
        maker,
        {
            "Ссылка на руководство": "https://example.test/manual.pdf",
            "Ссылка на сертификат": "https://example.test/cert.pdf",
        },
    )
    network["handler"] = lambda request: httpx.Response(
        200, headers={"ETag": '"v1"', "Content-Length": "10"}, request=request
    )

    with released_during_network(db_session):
        outcome = registry.run_check(db_session, manufacturer=maker, notify=False)

    assert outcome.checked == 2
    assert sorted(network["seen"]) == [
        ("https://example.test/cert.pdf", False),
        ("https://example.test/manual.pdf", False),
    ]
    assert {document.etag for document in _documents(db_session, maker)} == {'"v1"'}
