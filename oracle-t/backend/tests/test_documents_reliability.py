"""Документы закупки — получены полностью и именно те (15.12.2026, раздел 194).

Повод — закупка 32616702045 из Тендерплана (223-ФЗ, ГУП «Водоканал Санкт-Петербурга»): в ЕИС у
неё лежит «ТО АИИС КУЭ.rar», а вкладка «Документы» была пуста и предлагала «приложить файл».
Все площадки, у которых нет своего перечня файлов, берут его из ЕИС одной цепочкой, — тесты
проверяют её звенья на вёрстке ЕИС и на поведении сервиса документов.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.adapters import eis as eis_module
from app.adapters.base import DocumentRef, SourceAdapter
from app.adapters.eis import EisAdapter, documents_tab_url, is_notice_of, parse_document_links

NUMBER = "32616702045"

CARD_223 = f"""
<html><body>
  <div class="cardMainInfo"><span class="cardMainInfo__purchaseLink">№ {NUMBER}</span></div>
  <div class="tabsNav">
    <a class="tabsNav__item" href="/epz/order/notice/notice223/common-info.html?noticeInfoId=19870001">Общая информация</a>
    <a class="tabsNav__item" href="/epz/order/notice/notice223/documents.html?noticeInfoId=19870001">Документы</a>
  </div>
</body></html>
"""

DOCUMENTS_223 = """
<html><body>
  <div class="blockFilesTabDocs">
    <a href="/epz/order/notice/printForm/view.html?noticeInfoId=19870001">Печатная форма</a>
    <span class="section__value">
      <a href="https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/signview.html?uid=AA11">Подпись</a>
      <a href="https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/file.html?uid=AA11"
         data-tooltip="&lt;span&gt;ТО АИИС КУЭ.rar&lt;/span&gt;"><img src="rar.png"></a>
      <a href="https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/file.html?uid=AA11">ТО АИИС КУЭ.rar</a>
    </span>
    <a href="/223/purchase/public/download/download.html?id=4455">Проект договора.docx</a>
  </div>
</body></html>
"""


def _mock_client(handler):
    def factory(self):
        return httpx.Client(
            base_url=eis_module.BASE_URL,
            transport=httpx.MockTransport(handler),
            follow_redirects=True,
        )

    return factory


class TestEisDocumentPage:
    def test_file_links_names_and_duplicates(self):
        refs = parse_document_links(DOCUMENTS_223)

        assert [ref.file_name for ref in refs] == ["ТО АИИС КУЭ.rar", "Проект договора.docx"]
        assert refs[0].url.endswith("file.html?uid=AA11")
        # Печатная форма и подпись — не файлы документации.
        assert all("printForm" not in ref.url and "signview" not in ref.url for ref in refs)
        assert refs[1].url == "https://zakupki.gov.ru/223/purchase/public/download/download.html?id=4455"

    def test_documents_tab_from_card_or_by_address(self):
        card_url = f"https://zakupki.gov.ru/epz/order/notice/notice223/common-info.html?regNumber={NUMBER}"
        assert documents_tab_url(CARD_223, card_url).endswith("documents.html?noticeInfoId=19870001")
        # Вкладок в вёрстке нет — тот же адрес со страницей документов.
        assert documents_tab_url("<html></html>", card_url) == card_url.replace("common-info", "documents")

    def test_notice_is_recognised_by_visible_number(self):
        assert is_notice_of(CARD_223, NUMBER)
        # Страница ошибки ЕИС повторяет запрошенный адрес в разметке, но не в тексте.
        error_page = f'<html><body><a href="/x?regNumber={NUMBER}">Назад</a> Страница не найдена</body></html>'
        assert not is_notice_of(error_page, NUMBER)


class TestEisDownloadDocuments:
    def test_223_opens_card_by_number_without_search(self, monkeypatch):
        requested: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requested.append(str(request.url))
            if "extendedsearch" in request.url.path:
                raise AssertionError("у 223-ФЗ карточка открывается по номеру, поиск не нужен")
            if request.url.path.endswith("common-info.html"):
                return httpx.Response(200, text=CARD_223)
            if request.url.path.endswith("documents.html"):
                return httpx.Response(200, text=DOCUMENTS_223)
            return httpx.Response(404)

        monkeypatch.setattr(EisAdapter, "_client", _mock_client(handler))
        refs = EisAdapter().download_documents(NUMBER)

        assert [ref.file_name for ref in refs] == ["ТО АИИС КУЭ.rar", "Проект договора.docx"]
        assert f"regNumber={NUMBER}" in requested[0]

    def test_foreign_card_is_not_taken(self, monkeypatch):
        """Карточка по номеру открылась чужая, поиск первым находит чужую закупку с этим номером
        в тексте — документы берутся только у карточки с тем же номером."""

        other = "32616700000"
        search_page = f"""
        <div class="search-registry-entry-block">
          <div class="registry-entry__header-mid__number"><a href="/epz/order/notice/notice223/common-info.html?noticeInfoId=1">№ {other}</a></div>
        </div>
        <div class="search-registry-entry-block">
          <div class="registry-entry__header-mid__number"><a href="/epz/order/notice/notice223/common-info.html?noticeInfoId=2">№ {NUMBER}</a></div>
        </div>
        """

        def handler(request: httpx.Request) -> httpx.Response:
            if "extendedsearch" in request.url.path:
                return httpx.Response(200, text=search_page)
            if request.url.params.get("regNumber"):
                return httpx.Response(200, text="<html><body>Сервис временно недоступен</body></html>")
            if request.url.params.get("noticeInfoId") == "2":
                if request.url.path.endswith("documents.html"):
                    return httpx.Response(200, text=DOCUMENTS_223)
                return httpx.Response(200, text=CARD_223.replace("19870001", "2"))
            return httpx.Response(200, text=f"<html><body>№ {other}</body></html>")

        monkeypatch.setattr(EisAdapter, "_client", _mock_client(handler))
        refs = EisAdapter().download_documents(NUMBER)
        assert [ref.file_name for ref in refs][0] == "ТО АИИС КУЭ.rar"

        details = EisAdapter().get_tender_details(NUMBER)
        assert details.external_id == NUMBER

    def test_card_without_documents_is_an_error_not_empty_list(self, monkeypatch):
        def handler(request: httpx.Request) -> httpx.Response:
            if "extendedsearch" in request.url.path:
                return httpx.Response(200, text="<html></html>")
            return httpx.Response(200, text="<html><body>Технические работы</body></html>")

        monkeypatch.setattr(EisAdapter, "_client", _mock_client(handler))
        with pytest.raises(Exception) as excinfo:
            EisAdapter().download_documents(NUMBER)
        assert NUMBER in str(excinfo.value)

        # Запасной путь площадок: «не получены» — не «нет документов».
        from app.adapters import eis_documents

        with pytest.raises(eis_documents.EisUnavailableError):
            eis_documents.fetch_eis_documents(NUMBER)


# --- сервис документов ----------------------------------------------------------------------


class _FailingPlatform(SourceAdapter):
    source_key = "stub_platform"

    def list_new_tenders(self, since):
        raise NotImplementedError

    def get_tender_details(self, external_id):
        raise NotImplementedError

    def download_documents(self, external_id, source_url=None):
        raise RuntimeError("карточка площадки не открылась")


def _tender(db, *, external_id: str, registry_number: str | None, status: str | None = None):
    from app.models.source import Source
    from app.models.tender import Tender

    source = Source(
        key=f"docrel_{uuid.uuid4().hex[:8]}",
        name="Площадка",
        url="https://example.test",
        type="etp_federal_commercial",
        adapter_key="stub_platform",
        adapter_status="implemented",
    )
    db.add(source)
    db.flush()
    tender = Tender(
        source_id=source.id,
        external_id=external_id,
        registry_number=registry_number,
        title="Техническое обслуживание АИИС КУЭ",
        currency="RUB",
        source_url="https://example.test/procedure/1",
        status=status,
    )
    db.add(tender)
    db.flush()
    return tender


def test_platform_failure_falls_back_to_eis_by_registry_number(db_session, monkeypatch):
    """Карточка площадки не открылась, идентификатор у площадки свой — документы всё равно
    берутся из ЕИС по реестровому номеру записи."""

    from app.services import document_service

    tender = _tender(db_session, external_id="RAD260047485", registry_number=NUMBER)
    asked: list[str] = []

    def from_eis(number):
        asked.append(number)
        return [DocumentRef(file_name="ТО АИИС КУЭ.rar", url="https://zakupki.gov.ru/f?uid=1")]

    monkeypatch.setattr(document_service, "get_adapter", lambda key: _FailingPlatform())
    monkeypatch.setattr(document_service, "fetch_eis_documents", from_eis)

    refs = document_service.list_document_refs(tender)
    assert asked == [NUMBER]
    assert [ref.file_name for ref in refs] == ["ТО АИИС КУЭ.rar"]


def test_platform_failure_without_number_keeps_the_reason(db_session, monkeypatch):
    from app.services import document_service

    tender = _tender(db_session, external_id="tp-abc", registry_number=None)
    monkeypatch.setattr(document_service, "get_adapter", lambda key: _FailingPlatform())

    with pytest.raises(RuntimeError, match="карточка площадки"):
        document_service.list_document_refs(tender)


def test_documents_endpoint_says_why_instead_of_empty_list(client, admin_token, monkeypatch):
    from app.db.session import SessionLocal
    from app.services import document_service

    monkeypatch.setattr(document_service, "get_adapter", lambda key: _FailingPlatform())
    db = SessionLocal()
    try:
        tender = _tender(db, external_id="tp-xyz", registry_number=None)
        db.commit()
        tender_id = tender.id
    finally:
        db.close()

    response = client.get(f"/tenders/{tender_id}/documents", headers={"Authorization": f"Bearer {admin_token}"})
    assert response.status_code == 502
    assert "не получены" in response.json()["detail"]
    assert "карточка площадки не открылась" in response.json()["detail"]


def test_recheck_downloads_failed_and_new_files(db_session, monkeypatch, tmp_path):
    """Файл, не скачавшийся в прошлый раз, докачивается, новый документ заказчика дописывается,
    а сверка не повторяется раньше `RECHECK_INTERVAL`."""

    from app.models.tender_document import ParseStatus, TenderDocument
    from app.services import document_service

    tender = _tender(db_session, external_id="tp-recheck", registry_number=None, status="collecting_bids")
    failed = TenderDocument(
        tender_id=tender.id,
        file_name="ТЗ.txt",
        file_type=".txt",
        source_url="https://example.test/tz.txt",
        parse_status=ParseStatus.ERROR.value,
        parse_error="Не удалось скачать: Server disconnected without sending a response.",
    )
    db_session.add(failed)
    db_session.flush()

    class _Platform(_FailingPlatform):
        def download_documents(self, external_id, source_url=None):
            return [
                DocumentRef(file_name="ТЗ.txt", url="https://example.test/tz.txt"),
                DocumentRef(file_name="Изменения в ТЗ.txt", url="https://example.test/tz-2.txt"),
            ]

    monkeypatch.setattr(document_service, "get_adapter", lambda key: _Platform())
    monkeypatch.setattr(document_service, "get_storage_root", lambda: tmp_path)
    monkeypatch.setattr(document_service, "DELAY_BETWEEN_DOCUMENTS_SECONDS", 0)
    monkeypatch.setattr(document_service, "_download_bytes", lambda url, attempts=None: f"текст {url}".encode())

    documents = document_service.list_tender_documents(db_session, tender.id)
    assert document_service.needs_recheck(db_session, tender, documents)
    assert document_service.refresh_tender_documents(db_session, tender) is None

    documents = {doc.file_name: doc for doc in document_service.list_tender_documents(db_session, tender.id)}
    assert set(documents) == {"ТЗ.txt", "Изменения в ТЗ.txt"}
    assert documents["ТЗ.txt"].parse_status == ParseStatus.SUCCESS.value
    assert documents["ТЗ.txt"].parse_error is None
    assert "tz.txt" in documents["ТЗ.txt"].extracted_text
    assert not document_service.needs_recheck(db_session, tender, list(documents.values()))

    check = document_service.last_check(db_session, tender)
    check.checked_at = datetime.now(timezone.utc) - document_service.RECHECK_INTERVAL - timedelta(minutes=1)
    assert document_service.needs_recheck(db_session, tender, list(documents.values()))
    tender.status = "completed"
    assert not document_service.needs_recheck(db_session, tender, list(documents.values()))


# --- разбор файлов --------------------------------------------------------------------------


def _odt(paragraphs: list[str], rows: list[list[str]]) -> bytes:
    body = "".join(f"<text:p>{p}</text:p>" for p in paragraphs)
    table = "".join(
        "<table:table-row>" + "".join(f"<table:table-cell><text:p>{c}</text:p></table:table-cell>" for c in row) + "</table:table-row>"
        for row in rows
    )
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0">'
        f"<office:body><office:text>{body}<table:table>{table}</table:table></office:text></office:body>"
        "</office:document-content>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        archive.writestr("content.xml", content)
    return buffer.getvalue()


def test_odt_text_and_table_rows():
    from app.services.document_extraction import extract_text, sniff_extension

    content = _odt(["Приложение № 11", "Форма данных"], [["Класс точности", "1,0"]])
    assert sniff_extension(content) == ".odt"
    text = extract_text(".odt", content)
    assert "Приложение № 11" in text
    assert "Класс точности | 1,0" in text


def test_rar_without_unpacker_is_an_error_with_advice(monkeypatch):
    import shutil

    from app.services import document_extraction

    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="libarchive-tools"):
        document_extraction.extract_rar_text(b"Rar!\x1a\x07\x00broken")


def test_docx_table_that_python_docx_cannot_read_is_read_from_xml(monkeypatch):
    from docx import Document

    from app.services import document_extraction

    document = Document()
    document.add_paragraph("Техническое задание")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Количество"
    table.cell(0, 1).text = "120 шт."
    buffer = io.BytesIO()
    document.save(buffer)

    def broken(table):
        raise ValueError("no `tc` element at grid_offset=0")

    monkeypatch.setattr(document_extraction, "_docx_table_lines", broken)
    text = document_extraction.extract_docx_text(buffer.getvalue())
    assert "Техническое задание" in text
    assert "Количество | 120 шт." in text


def _rar4(name: str, data: bytes) -> bytes:
    """Настоящий RAR 4 без сжатия, собранный по спецификации: создать RAR нечем (формат
    закрытый), а проверять распаковку имеет смысл только на архиве, который открывается."""

    import struct
    import zlib

    def block(head_type: int, flags: int, body: bytes) -> bytes:
        head = struct.pack("<BHH", head_type, flags, 7 + len(body)) + body
        return struct.pack("<H", zlib.crc32(head) & 0xFFFF) + head

    file_name = name.encode("utf-8")
    file_header = struct.pack(
        "<IIBIIBBHI", len(data), len(data), 2, zlib.crc32(data), 0x5A000000, 20, 0x30, len(file_name), 0x20
    ) + file_name
    return (
        b"Rar!\x1a\x07\x00"
        + block(0x73, 0, b"\x00" * 6)
        + block(0x74, 0x8000, file_header)
        + data
        + bytes.fromhex("c43d7b00400700")
    )


def test_rar_is_unpacked_by_available_tool():
    import shutil

    from app.services.document_extraction import _RAR_TOOLS, extract_text, sniff_extension

    if not any(shutil.which(tool) for tool, _ in _RAR_TOOLS):
        pytest.skip("в системе нет распаковщика RAR")
    content = _rar4("ТЗ.txt", "Техническое задание: счётчик, 120 шт.".encode())
    assert sniff_extension(content) == ".rar"
    assert "счётчик, 120 шт." in extract_text(".rar", content)


def test_unreachable_eis_is_not_retried_at_every_address(monkeypatch):
    """ЕИС не отвечает вовсе — следующий адрес той же карточки не пробуется: ожидание у
    открытой карточки не должно умножаться на число адресов."""

    from app.adapters import http_utils

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        raise httpx.ConnectTimeout("timed out", request=request)

    monkeypatch.setattr(EisAdapter, "_client", _mock_client(handler))
    monkeypatch.setattr(http_utils.time, "sleep", lambda seconds: None)
    with pytest.raises(eis_module.EisCardError, match="сайт ЕИС: timed out"):
        EisAdapter().download_documents(NUMBER)
    assert calls and all(f"regNumber={NUMBER}" in url for url in calls)


def test_capture_records_bodies_redirects_and_hides_secrets(tmp_path):
    """Слепок для разбора на стенде (`document_capture`): тело ответа и перенаправления
    записываются, токен и cookie — нет."""

    from app.services.document_capture import _Recorder, _recording

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(302, headers={"location": "/new"})
        return httpx.Response(200, text="<html>№ 32616702045</html>", headers={"set-cookie": "s=1"})

    recorder = _Recorder(tmp_path, [10_000])
    with _recording(recorder):
        with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
            client.get("https://zakupki.gov.ru/old", headers={"Authorization": "Bearer secret-token"})

    entry = recorder.index[0]
    assert entry["status"] == 200 and entry["final_url"].endswith("/new")
    assert entry["redirects"][0]["status"] == 302
    assert "authorization" not in {k.lower() for k in entry["request_headers"]}
    assert "set-cookie" not in {k.lower() for k in entry["headers"]}
    assert "32616702045" in (tmp_path / entry["body_file"]).read_text()
    # После выхода из записи httpx работает как обычно.
    assert httpx.Client.send.__name__ == "send" and recorder.counter == [1]
