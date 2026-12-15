"""Перечень файлов ЕИС без страниц zakupki.gov.ru и разбор того, что площадки отдают вместо
файлов (15.12.2026, раздел 195).

Данные — со слепка боевого сервера 15.12.2026 (`document_capture`) и живых ответов Госплана:
с 11.12.2026 каждая HTML-страница ЕИС отвечает «Проверкой браузера» (Anubis), а перечень файлов
закупки 32616702045 («ТО АИИС КУЭ.rar») Госплан отдаёт со ссылкой на хранилище ЕИС.
"""

from __future__ import annotations

import io
import os
import socket
import ssl
import stat
import threading
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.adapters import eis_file_list, http_utils
from app.adapters.base import DocumentRef, SourceAdapter
from app.adapters.eis import EisAdapter, EisCardError

NUMBER = "32616702045"
RAR_URL = "https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/file.html?uid=DC371C692F924851BC2960262CE3BBD3"
EIS_TXT_URL = "https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/file.html?uid=TZ"

# Ответ `GET /fz223/purchases/32616702045` (v2test.gosplan.info, 15.12.2026), без реквизитов
# заказчика: один файл — объект, а не список (так Госплан переводит XML в JSON).
GOSPLAN_223 = {
    "purchase_number": NUMBER,
    "purchase_type": "purchaseNoticeKESMBO",
    "docs": [
        {
            "doc_type": "purchaseNoticeKESMBO",
            "published_at": "2026-12-11T20:03:28",
            "source": {
                "registrationNumber": NUMBER,
                "urlEIS": "https://lk.zakupki.gov.ru/223/purchase/private/purchase/notice-info/details.html?noticeInfoId=20648016",
                "version": "1",
                "attachments": {
                    "totalDocumentsCount": "1",
                    "document": {
                        "guid": "90b5f9ea-09fb-4274-b8be-56fc9f40d69b",
                        "fileName": "ТО АИИС КУЭ.rar",
                        "description": "ТО АИИС КУЭ.rar",
                        "url": RAR_URL,
                    },
                },
            },
        }
    ],
}

# Ответ `GET /fz44/purchases/0373200026426000234/notification`, два файла из семи.
GOSPLAN_44 = {
    "doc_type": "epNotificationEZK2020",
    "source": {
        "attachmentsInfo": {
            "attachmentInfo": [
                {
                    "publishedContentId": "01A08ADCB7A770BA9DF7BFAE70A5EBD3",
                    "fileName": "протокол.pdf",
                    "docDescription": "Протокол НМЦК(Д)",
                    "url": "https://zakupki.gov.ru/44fz/filestore/public/1.0/download/priz/file.html?uid=01A08ADCB7A770BA9DF7BFAE70A5EBD3",
                },
                {
                    "publishedContentId": "01A08ADCB9DF7D82A1C866D5518C7025",
                    "fileName": "Техническое задание.pdf",
                },
            ]
        }
    },
}

# Начало «Проверки браузера» ЕИС со слепка (7342 байта, HTTP 200).
ANUBIS_PAGE = (
    '<!doctype html><html lang="en"><head><title>Проверка браузера</title>'
    '<script id="anubis_version" type="application/json">"v1.27.1"</script>'
    '<script id="anubis_challenge" type="application/json">{"rules":{"algorithm":"fast","difficulty":5}}</script>'
    "</head><body><main><h1>Проверка браузера</h1></main></body></html>"
)


# --- разбор ответов Госплана и Тендерплана ---------------------------------------------------


def test_gosplan_223_single_file_object():
    refs = eis_file_list.gosplan_223_attachments(GOSPLAN_223)
    assert refs == [DocumentRef(file_name="ТО АИИС КУЭ.rar", url=RAR_URL)]


def test_gosplan_223_takes_latest_notice_edition_and_all_protocols():
    def notice(version: str, files: list[str]) -> dict:
        return {
            "doc_type": "purchaseNotice",
            "published_at": f"2026-12-1{version}T10:00:00",
            "source": {
                "version": version,
                "attachments": {"document": [
                    {"fileName": name, "url": f"https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/file.html?uid={name}"}
                    for name in files
                ]},
            },
        }

    purchase = {"docs": [
        notice("1", ["ТЗ.docx", "Договор.docx"]),
        notice("2", ["ТЗ (изм.).docx", "Договор.docx"]),
        {"doc_type": "purchaseProtocol", "source": {"lots": {"lot": {"attachments": {"document": {
            "fileName": "Протокол.pdf", "url": "https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/file.html?uid=P"}}}}}},
    ]}
    names = [ref.file_name for ref in eis_file_list.gosplan_223_attachments(purchase)]
    assert names == ["ТЗ (изм.).docx", "Договор.docx", "Протокол.pdf"]


def test_gosplan_44_builds_missing_link_from_content_id():
    refs = eis_file_list.gosplan_44_attachments(GOSPLAN_44)
    assert [ref.file_name for ref in refs] == ["протокол.pdf", "Техническое задание.pdf"]
    assert refs[1].url.endswith("uid=01A08ADCB9DF7D82A1C866D5518C7025")
    assert "/44fz/filestore/public/" in refs[1].url


def test_gosplan_adapter_asks_the_right_endpoint_and_knows_unknown(monkeypatch):
    from app.adapters.gosplan import GosplanAdapter

    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if request.url.path == f"/fz223/purchases/{NUMBER}":
            return httpx.Response(200, json=GOSPLAN_223)
        if request.url.path.endswith("/notification"):
            return httpx.Response(200, json=GOSPLAN_44)
        return httpx.Response(404, json={"detail": "Not Found"})

    monkeypatch.setattr(
        GosplanAdapter, "_client",
        lambda self: httpx.Client(base_url="https://v2test.gosplan.info", transport=httpx.MockTransport(handler)),
    )
    adapter = GosplanAdapter(sleep=lambda seconds: None)
    assert [r.file_name for r in adapter.document_refs(NUMBER)] == ["ТО АИИС КУЭ.rar"]
    assert len(adapter.document_refs("0373200026426000234")) == 2
    assert adapter.document_refs("32699999999") is None
    assert asked == [
        f"/fz223/purchases/{NUMBER}",
        # С 15.12.2026 (раздел 196) извещение 44-ФЗ сначала ищется в ответе о закупке — его же
        # берёт карточка; нет его там — раздел `/notification`.
        "/fz44/purchases/0373200026426000234",
        "/fz44/purchases/0373200026426000234/notification",
        "/fz223/purchases/32699999999",
    ]


@pytest.mark.parametrize(
    "payload",
    [
        [{"_id": "6b1f", "number": NUMBER}],
        {"tenders": [{"_id": "6b1f", "number": f" {NUMBER} "}, {"_id": "other", "number": "32616702046"}]},
        {"data": {"items": [{"_id": "6b1f", "number": NUMBER, "title": f"См. {NUMBER}"}]}},
    ],
)
def test_tenderplan_search_answer_of_any_shape(payload):
    assert eis_file_list.tenderplan_ids_for_number(payload, NUMBER) == ["6b1f"]


def test_tenderplan_commercial_drops_archive_page_and_refreshes_expired_tektorg_links(monkeypatch):
    """«Все документы одним архивом» Росэлторга — страница «идёт формирование архива», а не
    файл; ссылки ТЭК-Торга с истёкшим токеном меняются на свежие с карточки площадки."""

    from app.adapters import tektorg, tenderplan

    model = {"number": "РН61202373", "attachments": [
        {"realName": "ТЗ.docx", "href": "https://rushydro.roseltorg.ru/file/get/t/LotDocuments/id/1/name/x"},
        {"realName": "procedure_documents_89622.zip", "href": "https://rushydro.roseltorg.ru/api/openPartArchive.php?id=89622"},
    ]}
    monkeypatch.setattr(tenderplan.TenderplanAdapter, "_full_model", lambda self, tp_id: model)
    refs = tenderplan.TenderplanAdapter(api_key="t").download_documents("tp-6b1f7373")
    assert [ref.file_name for ref in refs] == ["ТЗ.docx"]

    expired = (
        "https://www.tektorg.ru/files-storage/TG90/download?token="
        "MTc5NjcxNDAwNjoyYjFiOTk0NWY0ZTA4Yjc4ZDBjODJiZjdjZTUzNzc2MzIxNTQ5YTk1OTA4MGFhNGRmYmI4MTU5MjIzMmJhM2Vm"
    )
    assert tenderplan.expired_tektorg_link(expired)
    assert not tenderplan.expired_tektorg_link(expired, now=1796714006 - 3600)
    model = {"number": "РН61202373", "attachments": [{"realName": "1._ТЗ.docx", "href": expired}]}
    monkeypatch.setattr(tektorg.TektorgAdapter, "find_card_url", lambda self, number: "https://www.tektorg.ru/223-fz/procedures/1")
    monkeypatch.setattr(
        tektorg.TektorgAdapter, "download_documents",
        lambda self, number, url=None: [DocumentRef("1._ТЗ.docx", "https://api.tektorg.ru/open-api/documents/procedure/7")],
    )
    refs = tenderplan.TenderplanAdapter(api_key="t").download_documents("tp-6b17a00a")
    assert [ref.url for ref in refs] == ["https://api.tektorg.ru/open-api/documents/procedure/7"]


# --- порядок источников и «Проверка браузера» ------------------------------------------------


def _anubis_client(asked: list[str]):
    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, text=ANUBIS_PAGE, headers={"content-type": "text/html; charset=utf-8"})

    return lambda self: httpx.Client(base_url="https://zakupki.gov.ru", transport=httpx.MockTransport(handler))


def test_browser_check_is_recognised_and_not_retried(monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(http_utils.time, "sleep", lambda seconds: None)
    with _anubis_client(asked)(None) as client:
        with pytest.raises(http_utils.BrowserCheckError, match="проверкой браузера"):
            http_utils.fetch_with_retry(client, "GET", "/epz/order/extendedsearch/results.html")
    assert len(asked) == 1


def test_gosplan_first_site_is_not_asked(monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(EisAdapter, "_client", _anubis_client(asked))
    monkeypatch.setattr(eis_file_list, "mirror_sources", lambda: [
        ("Госплан", lambda number: eis_file_list.gosplan_223_attachments(GOSPLAN_223)),
    ])
    refs = EisAdapter().download_documents(NUMBER)
    assert [ref.url for ref in refs] == [RAR_URL]
    assert asked == []


def test_all_sources_failed_names_each_reason(monkeypatch):
    """Госплан закупку ещё не выкачал, сайт закрыт проверкой, токена Тендерплана нет — это не
    «документов нет», а причина по каждому источнику, и в ЕИС сайт спрошен один раз."""

    asked: list[str] = []

    def no_token(number):
        raise eis_file_list.FileListSkipped("нет токена")

    def gosplan_limit(number):
        raise httpx.HTTPStatusError("HTTP 429", request=httpx.Request("GET", "https://v2test.gosplan.info"),
                                    response=httpx.Response(429))

    monkeypatch.setattr(EisAdapter, "_client", _anubis_client(asked))
    monkeypatch.setattr(eis_file_list, "mirror_sources", lambda: [("Госплан", gosplan_limit), ("Тендерплан", no_token)])
    with pytest.raises(EisCardError) as error:
        EisAdapter().download_documents(NUMBER)
    text = str(error.value)
    assert "Госплан: HTTP 429" in text and "сайт ЕИС: zakupki.gov.ru закрыл страницу проверкой браузера" in text
    assert "Тендерплан" not in text
    assert len(asked) == 1


def test_source_that_knows_the_purchase_may_say_no_files(monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(EisAdapter, "_client", _anubis_client(asked))
    monkeypatch.setattr(eis_file_list, "mirror_sources", lambda: [("Госплан", lambda number: [])])
    assert EisAdapter().download_documents(NUMBER) == []


# --- что площадки отдают вместо файлов --------------------------------------------------------


def test_archive_page_without_prologue_is_a_stub():
    from app.services.document_service import is_html_stub

    page = '   <script type="text/javascript" src="/js/bootstrap.min.js"></script>\n<p>Подождите, идет формирование архива...</p>'.encode()
    assert is_html_stub(page, ".zip")
    assert not is_html_stub(b"PK\x03\x04" + page, ".zip")
    assert not is_html_stub("Обычный текст без разметки".encode(), ".txt")


def test_file_type_is_taken_from_content_when_name_lies():
    from app.services.document_extraction import extract_text, real_extension

    rtf = rb"{\rtf1\ansi\deff0 {\fonttbl{\f0 Arial;}}\f0 Technical task\par}"
    assert real_extension(".doc", rtf) == ".rtf"
    assert "Technical task" in extract_text(".doc", rtf)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("ТЗ.txt", "Счётчик электроэнергии трёхфазный")
    assert real_extension(".rar", buffer.getvalue()) == ".zip"
    assert "трёхфазный" in extract_text(".rar", buffer.getvalue())
    # docx — тоже ZIP: имени верим, если содержимое не говорит другое.
    assert real_extension(".docx", buffer.getvalue()) == ".docx"


def test_partly_unpacked_rar_keeps_what_was_unpacked(monkeypatch, tmp_path):
    """bsdtar на RAR5 распаковал часть файлов и вышел с ошибкой — текст распакованного
    остаётся, а жалоба дописана в конец."""

    from app.services import document_extraction

    tool = tmp_path / "fake-bsdtar"
    tool.write_text(
        "#!/bin/sh\n"
        'echo "Счётчик электроэнергии" > "$4/ТЗ.txt"\n'
        'echo "Приложение 4.pdf: Too small block encountered" >&2\n'
        "exit 1\n"
    )
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setattr(document_extraction, "_RAR_TOOLS", (("fake-bsdtar", ("-xf", "{archive}", "-C", "{target}")),))

    text = document_extraction.extract_rar_text(b"Rar!\x1a\x07\x01\x00")
    assert "Счётчик электроэнергии" in text
    assert "распакован не полностью" in text and "Too small block" in text


# --- закрытые файлы площадки → ЕИС ------------------------------------------------------------


class _GatedPlatform(SourceAdapter):
    source_key = "stub_platform"

    def list_new_tenders(self, since):
        raise NotImplementedError

    def get_tender_details(self, external_id):
        raise NotImplementedError

    def download_documents(self, external_id, source_url=None):
        return [DocumentRef(file_name="Документация.zip", url="https://rosseti.roseltorg.ru/file/get/t/LotDocuments/id/515444")]


def _tender(db, *, external_id: str, registry_number: str | None, source_url: str):
    from app.models.source import Source
    from app.models.tender import Tender

    source = Source(
        key=f"eisfl_{uuid.uuid4().hex[:8]}", name="Площадка", url="https://example.test",
        type="etp_federal_commercial", adapter_key="stub_platform", adapter_status="implemented",
    )
    db.add(source)
    db.flush()
    tender = Tender(
        source_id=source.id, external_id=external_id, registry_number=registry_number,
        title="Счётчики", currency="RUB", source_url=source_url, status="collecting_bids",
    )
    db.add(tender)
    db.flush()
    return tender


def test_files_closed_by_platform_login_are_taken_from_eis(db_session, monkeypatch, tmp_path):
    """Корпоративная секция Росэлторга вместо файла отдаёт «У вашей организации нет доступа к
    данной процедуре» (32616503162) — комплект берётся из ЕИС, файл площадки остаётся."""

    from app.models.tender_document import ParseStatus
    from app.services import document_service

    stub = (
        b"<!DOCTYPE html><html><head><title>\xd0\xa0\xd0\xbe\xd1\x81\xd1\x81\xd0\xb5\xd1\x82\xd0\xb8</title></head>"
        b"<body><h1>An error occurred</h1></body></html>"
    )
    downloads = {
        "https://rosseti.roseltorg.ru/file/get/t/LotDocuments/id/515444": stub,
        EIS_TXT_URL: "ТЗ на поставку счётчиков".encode(),
    }
    eis_refs = [DocumentRef(file_name="ТЗ.txt", url=EIS_TXT_URL)]

    monkeypatch.setattr(document_service, "get_adapter", lambda key: _GatedPlatform())
    monkeypatch.setattr(document_service, "get_storage_root", lambda: tmp_path)
    monkeypatch.setattr(document_service, "DELAY_BETWEEN_DOCUMENTS_SECONDS", 0)
    monkeypatch.setattr(document_service, "_download_bytes", lambda url, attempts=None: downloads[url])
    monkeypatch.setattr(document_service, "fetch_eis_documents", lambda number: eis_refs if number == "32616503162" else [])

    tender = _tender(db_session, external_id="32616503162", registry_number=None,
                     source_url="https://rosseti.roseltorg.ru/procedure/1")
    documents, error = document_service.sync_tender_documents_with_status(db_session, tender)
    assert error is None
    by_name = {doc.file_name: doc for doc in documents}
    assert by_name["Документация.zip"].parse_error == document_service.LOGIN_PAGE_ERROR
    assert by_name["ТЗ.txt"].parse_status == ParseStatus.SUCCESS.value
    assert "счётчиков" in by_name["ТЗ.txt"].extracted_text


def test_eis_number_is_read_from_platform_link():
    """Фабрикант ведёт закупку 44-ФЗ ссылкой на поиск ЕИС, идентификатор у записи свой."""

    from app.adapters.eis_documents import eis_number_of

    url = "https://zakupki.gov.ru/epz/order/extendedsearch/results.html?searchString=0361200015026005841&fz44=on"
    assert eis_number_of("339027-1", None, url) == "0361200015026005841"
    assert eis_number_of("339027-1", None, "https://www.fabrikant.ru/trades/1") is None
    assert eis_number_of("RAD1", NUMBER, url) == NUMBER


def test_fabrikant_card_on_eis_goes_straight_to_eis(monkeypatch):
    from app.adapters import fabrikant

    asked: list[str] = []
    monkeypatch.setattr(fabrikant, "fetch_eis_documents", lambda number: asked.append(number) or [])
    url = "https://zakupki.gov.ru/epz/order/extendedsearch/results.html?searchString=0361200015026005841&fz44=on"
    assert fabrikant.FabrikantAdapter().download_documents("339027-1", url) == []
    assert asked == ["0361200015026005841"]


# --- недостающий промежуточный сертификат ---------------------------------------------------


def _certificate_chain(tmp_path):
    """Корень → промежуточный → сертификат localhost; в сертификате сервера — ссылка «CA
    Issuers» на промежуточный, как у сайтов, которые его не досылают."""

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import AuthorityInformationAccessOID, NameOID

    def name(text):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    now = datetime.now(timezone.utc)

    def certificate(subject, issuer, key, issuer_key, *, ca, extensions=()):
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject).issuer_name(issuer).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        )
        for extension in extensions:
            builder = builder.add_extension(extension, critical=False)
        return builder.sign(issuer_key, hashes.SHA256())

    root_key, mid_key, leaf_key = (ec.generate_private_key(ec.SECP256R1()) for _ in range(3))
    root = certificate(name("Test Root"), name("Test Root"), root_key, root_key, ca=True)
    mid = certificate(name("Test Mid"), name("Test Root"), mid_key, root_key, ca=True)
    leaf = certificate(name("localhost"), name("Test Mid"), leaf_key, mid_key, ca=False, extensions=[
        x509.SubjectAlternativeName([x509.DNSName("localhost")]),
        x509.AuthorityInformationAccess([x509.AccessDescription(
            AuthorityInformationAccessOID.CA_ISSUERS, x509.UniformResourceIdentifier("http://ca.test/mid.crt"))]),
    ])
    pem = serialization.Encoding.PEM
    (tmp_path / "leaf.pem").write_bytes(leaf.public_bytes(pem))
    (tmp_path / "leaf.key").write_bytes(leaf_key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return root.public_bytes(pem).decode(), mid.public_bytes(serialization.Encoding.DER)


def test_missing_intermediate_is_fetched_by_aia(monkeypatch, tmp_path):
    root_pem, mid_der = _certificate_chain(tmp_path)
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(tmp_path / "leaf.pem", tmp_path / "leaf.key")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    port = listener.getsockname()[1]

    def serve():
        for _ in range(2):
            try:
                connection, _ = listener.accept()
                with server_context.wrap_socket(connection, server_side=True) as tls:
                    tls.recv(1)
            except (OSError, ssl.SSLError):
                pass

    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: httpx.Response(
        200, content=mid_der, request=httpx.Request("GET", url)) if url == "http://ca.test/mid.crt" else None)

    context = http_utils._context_with_issuers("localhost", port)  # noqa: SLF001
    context.load_verify_locations(cadata=root_pem)  # корень тестовый — в системном списке его нет
    with socket.create_connection(("127.0.0.1", port)) as sock:
        with context.wrap_socket(sock, server_hostname="localhost") as tls:
            assert tls.version()
    listener.close()
