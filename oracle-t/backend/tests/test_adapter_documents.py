"""Тесты получения документов тендера с площадок (раздел 5.2, 5.1 ТЗ).

До этой правки документы по-настоящему скачивались только с ЕИС, а остальные восемь адаптеров
подставляли вместо файлов ссылку на карточку тендера. Внешне всё выглядело исправно: документ
в карточке есть, статус «успех» — только текста нет, и ИИ-анализ по таким тендерам не работал
вовсе (а это 3400 закупок одного лишь ЭТП ГПБ).

Разметка здесь — сокращённые фрагменты реальных страниц: именно на них ловятся ошибки выбора
ячейки с именем файла и путаница между служебными ссылками площадки и документами закупки.
Сеть в тестах не дёргается — проверяются разборщики.
"""

from __future__ import annotations

import json

import pytest

from app.adapters.eis_documents import normalize_eis_number
from app.adapters.etpgpb import _parse_document_items
from app.adapters.fabrikant import _find_documentation_url, _parse_documentation_page
from app.adapters.tektorg import _parse_next_data_documents
from app.adapters.zakazrf import _parse_document_links


def test_etpgpb_documents_take_name_from_block_not_url():
    """В ссылке ЭТП ГПБ вместо имени файла — хеш (`.../name/6a9581bf517144.92966613`).
    Если брать имя оттуда, в карточке будут неразличимые строки, а формат для разбора текста
    не определится."""

    html = """
    <div class="procedureCardSection">
      <h2 class="vTitle">Документация</h2>
      <div class="procedureCardDocList">
        <div class="procedureDocItem vTxt">
          <a href="https://etp.gpb.ru/file/get/t/LotDocuments/id/6985867/name/6a9581bf517144.92966613"
             class="procedureDocItem__iconWrapper"><svg></svg></a>
          <div class="procedureDocItem__info">
            <a href="https://etp.gpb.ru/file/get/t/LotDocuments/id/6985867/name/6a9581bf517144.92966613">
              Документация_38_АЭ_26_для_МСП.doc</a>
            <div>31.08.2026, 13:29</div><div>ЭЦП</div>
          </div>
        </div>
      </div>
    </div>
    """

    documents = _parse_document_items(html)

    assert len(documents) == 1, "повторяющиеся ссылки одного документа должны схлопываться"
    assert documents[0].file_name == "Документация_38_АЭ_26_для_МСП.doc"
    assert documents[0].url.startswith("https://etp.gpb.ru/file/get/")


def test_etpgpb_page_without_documents_returns_empty():
    assert _parse_document_items("<div>Документация отсутствует</div>") == []


def test_zakazrf_takes_only_files_not_signatures():
    """На карточке ЕЭТП рядом с каждым файлом висит ссылка на его электронную подпись
    (`/File/Signature/...`). Подпись — не документ закупки: скачав её вместо файла, система
    получит бессмысленный бинарник вместо текста требований."""

    html = """
    <table><tr>
      <td><a href="https://zakupki.gov.ru/44fz/filestore/public/1.0/download/priz/file.html?uid=01A0">
        n851337_Описание_объекта_закупки.doc</a></td>
      <td><a href="/File/Signature/Guid/20bdcb6e?SKey=6518">ЭП</a></td>
    </tr>
    <tr>
      <td><a href="https://zakupki.gov.ru/44fz/filestore/public/1.0/download/priz/file.html?uid=01A1">
        n851337_Приложение_4_НМЦК.xls</a></td>
      <td><a href="/File/Signature/Guid/9b877cc4?SKey=353E">ЭП</a></td>
    </tr>
    <tr><td><a href="/Home/About">О площадке</a></td></tr>
    </table>
    """

    documents = _parse_document_links(html)

    assert [document.file_name for document in documents] == [
        "n851337_Описание_объекта_закупки.doc",
        "n851337_Приложение_4_НМЦК.xls",
    ]


def test_fabrikant_finds_documentation_page_then_files():
    """У Фабриканта файлов на карточке нет — там только ссылка на страницу документации,
    и её адрес содержит внутренний идентификатор процедуры, не совпадающий с её номером."""

    card = """
    <a href="/trades/atom/PriceMonitoring/?action=view&id=1011973">Процедура</a>
    <a href="/trades/atom/PriceMonitoring/?action=file_documentations_view&procedure_id=1011973">
      Документация по мониторингу</a>
    """

    documentation_url = _find_documentation_url(card)
    assert documentation_url is not None
    assert "file_documentations_view" in documentation_url
    assert documentation_url.startswith("https://www.fabrikant.ru")

    listing = """
    <a href="/trades/atom/PriceMonitoring/?action=file_documentations_get_file&document_id=2668313">
      Скачать файлзапрос ЭТКП.docx</a>
    <a href="/trades/atom/PriceMonitoring/?action=file_documentations_get_file&document_id=2668316">
      Скачать файлПриложение № 1  ТЗ.pdf</a>
    <a href="/help">Помощь</a>
    """

    documents = _parse_documentation_page(listing)

    # Имя приклеено к тексту кнопки — префикс «Скачать файл» не должен попадать в название
    # документа, иначе все файлы в карточке начинаются одинаково.
    assert [document.file_name for document in documents] == [
        "запрос ЭТКП.docx",
        "Приложение № 1  ТЗ.pdf",
    ]


def test_fabrikant_card_without_documentation_link():
    assert _find_documentation_url("<a href='/trades/atom/View/?id=1'>Процедура</a>") is None


def test_tektorg_reads_documents_and_protocols_from_next_data():
    """ТЭК-Торг отдаёт данные страницы в `__NEXT_DATA__`; документы лежат и у самой процедуры,
    и у протоколов — в протоколах публикуются разъяснения, полезные для анализа."""

    payload = {
        "props": {
            "pageProps": {
                "procedureItem": {
                    "documents": [
                        {
                            "filename": "Техническое_задание_АО_ПЭС.docx",
                            "httpLink": "https://api.tektorg.ru/open-api/documents/procedure/19706873",
                        },
                        {
                            "filename": "Документация.doc",
                            "httpLink": "https://api.tektorg.ru/open-api/documents/procedure/19706874",
                        },
                    ],
                    "protocols": [
                        {
                            "documents": [
                                {
                                    "filename": "Протокол_подведения_итогов.docx",
                                    "httpLink": "https://api.tektorg.ru/open-api/documents/protocol/2234541",
                                }
                            ]
                        }
                    ],
                }
            }
        }
    }
    html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'

    documents = _parse_next_data_documents(html)

    assert [document.file_name for document in documents] == [
        "Техническое_задание_АО_ПЭС.docx",
        "Документация.doc",
        "Протокол_подведения_итогов.docx",
    ]


def test_tektorg_page_without_next_data_is_not_an_error():
    assert _parse_next_data_documents("<html><body>Ничего</body></html>") == []


_SBER_XML = (
    "<Purchase><PurchaseDocumentationInfo><PurchaseDocumentationDocsInfo><DocFiles>"
    "<document><filename>Закупочная документация.rar</filename>"
    "<url>https://utp.sberbank-ast.ru/Trade/File/DownloadFile?fid=2ec218ec</url></document>"
    "<document><filename>Извещение ЗК МСП.doc</filename>"
    "<url>https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/file.html?uid=BC6C</url></document>"
    "</DocFiles></PurchaseDocumentationDocsInfo></PurchaseDocumentationInfo>"
    "<PurchaseInfoTotal><MainCustomerInfo><maincustomername>ОАО \"КОММУНЭНЕРГО\"</maincustomername>"
    "<maincustomerinn>4346011123</maincustomerinn></MainCustomerInfo>"
    "<ApplSubmissionInfo><ApplSubmissionStopDate>06.08.2026 10:00</ApplSubmissionStopDate></ApplSubmissionInfo>"
    "<PurchaseInfo><PurchaseCode>SBR003-260026413800036</PurchaseCode>"
    "<PurchaseIntegratorCode>32616247862</PurchaseIntegratorCode></PurchaseInfo></PurchaseInfoTotal>"
    "<Events><Event><EventDate>21.10.2026 09:41</EventDate>"
    "<EventDescription>Подача запроса на разъяснение документации</EventDescription></Event>"
    "<Event><EventDate>21.10.2026 10:10</EventDate>"
    "<EventDescription>Ответ на запрос разъяснений документации № 271739</EventDescription></Event></Events>"
    "</Purchase>"
)


def _sber_card_html() -> str:
    from html import escape

    return f'<html><form><input type="hidden" id="xmlData" value="{escape(_SBER_XML)}" /></form></html>'


def test_sberbank_ast_card_reads_events_documents_and_eis_number():
    """Замечание 22.10.2026: журнал событий площадки (запросы разъяснений) не показывался,
    а файлы брались со страницы браузером. Всё это есть в XML карточки."""

    from app.adapters.sberbank_ast import card_from_xml, documents_from_xml, eis_number, purchase_xml

    root = purchase_xml(_sber_card_html())
    card = card_from_xml(root, "https://utp.sberbank-ast.ru/Trade/NBT/PurchaseView/22/0/0/1")

    assert card.tables["events"].rows == [
        ["21.10.2026 09:41", "Подача запроса на разъяснение документации"],
        ["21.10.2026 10:10", "Ответ на запрос разъяснений документации № 271739"],
    ]
    customer = next(section for section in card.sections if section.title == "Заказчик")
    assert ("Наименование организации", 'ОАО "КОММУНЭНЕРГО"') in customer.fields
    assert [doc.file_name for doc in documents_from_xml(root)] == ["Закупочная документация.rar", "Извещение ЗК МСП.doc"]
    assert eis_number(root) == "32616247862"


def test_sberbank_ast_login_only_files_are_taken_from_eis(monkeypatch):
    """Файлы площадки без входа не отдаются — у процедуры с номером ЕИС они берутся оттуда."""

    from app.adapters import sberbank_ast
    from app.adapters.base import DocumentRef

    monkeypatch.setattr(sberbank_ast, "fetch_purchase_xml", lambda url: sberbank_ast.purchase_xml(_sber_card_html()))
    eis_doc = DocumentRef(file_name="Документация.docx", url="https://zakupki.gov.ru/223/filestore/x")
    monkeypatch.setattr(sberbank_ast, "fetch_eis_documents", lambda number: [eis_doc] if number == "32616247862" else [])

    documents = sberbank_ast.SberbankAstAdapter().download_documents(
        "SBR003-260026413800036.1", "https://utp.sberbank-ast.ru/Trade/NBT/PurchaseView/22/0/0/1"
    )

    assert [doc.file_name for doc in documents] == ["Извещение ЗК МСП.doc", "Документация.docx"]


# Карточка нового вида (замечание 16.12.2026, SBR003-260598307100001): поля `xmlData` нет,
# данные приходят скриптом в `formData` — те же группы, строчными буквами.
_SBER_FORM_DATA = {
    "purchase": {
        "purchaseinfopanel": {
            "purchaseinfo": {
                "purchasecode": "SBR003-260598307100001",
                "purchasename": "Поставка приборов учёта",
                "purchaseeishref": "https://zakupki.gov.ru/223/purchase/public/purchase/info/common-info.html?regNumber=32616000001",
                "purchaseeishrefshow": True,
            },
            "applsubmissioninfo": {"applsubmissionstopdate": "24.12.2026 10:00"},
        },
        "organizatorinfopanel": {
            "maincustomerinfo": {"maincustomername": "АО «Тест»", "maincustomerinn": "7700000000"},
        },
        "documentinfopanel": {"purchasedocumentationinfo": {"purchasedocumentationdocsinfo": {"docfiles": {
            "document": [
                {"guid": "1", "filename": "Документация.docx", "url": "/Trade/File/DownloadFile?fid=aa", "urlactive": "Сохранить"},
                {"guid": "2", "filename": "Техзадание.pdf", "url": "/{TSCode}/File/DownloadFile?fid=bb", "description": None},
                {"guid": "3", "filename": "", "url": ""},
            ],
        }}}},
        # Одна запись — объектом, не списком: так площадка отдаёт единственную строку таблицы.
        "eventsinfopanel": {"events": {"event": {"eventdate": "16.12.2026 10:00", "eventdescription": "Публикация извещения"}}},
    },
}


def _sber_new_card_html() -> str:
    return '<html><body><div id="app"><a-sub-object v-model="formData.purchase"></a-sub-object></div></body></html>'


def test_sberbank_ast_new_card_reads_form_data(monkeypatch):
    """Карточка нового вида: прежние пути (поле `xmlData`, таблица `PurchaseDocumentationInfo`)
    давали 0 файлов. Данные берутся из `formData` приложения карточки."""

    import httpx

    from app.adapters import sberbank_ast

    card_url = "https://utp.sberbank-ast.ru/Trade/NBT/PurchaseView/20/0/0/4306274"
    real_client = httpx.Client
    monkeypatch.setattr(
        sberbank_ast.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=_sber_new_card_html())), **kwargs),
    )
    opened: list[str] = []
    monkeypatch.setattr(sberbank_ast, "fetch_form_data", lambda url: opened.append(url) or sberbank_ast.form_data_xml(_SBER_FORM_DATA))

    root = sberbank_ast.fetch_purchase_xml(card_url)

    assert opened == [card_url], "без поля xmlData карточку открывает браузер"
    assert [(doc.file_name, doc.url) for doc in sberbank_ast.documents_from_xml(root)] == [
        ("Документация.docx", "https://utp.sberbank-ast.ru/Trade/File/DownloadFile?fid=aa"),
        ("Техзадание.pdf", "https://utp.sberbank-ast.ru/Trade/File/DownloadFile?fid=bb"),
    ]
    assert sberbank_ast.eis_number(root) == "32616000001"
    card = sberbank_ast.card_from_xml(root, card_url)
    assert card.tables["events"].rows == [["16.12.2026 10:00", "Публикация извещения"]]
    customer = next(section for section in card.sections if section.title == "Заказчик")
    assert ("ИНН", "7700000000") in customer.fields
    deadline = next(section for section in card.sections if section.title == "Подача заявок")
    assert deadline.fields == [("Дата и время окончания срока подачи заявок (МСК)", "24.12.2026 10:00")]


def test_sberbank_ast_gateway_response_is_read_whatever_its_shape():
    """Данные карточки нового вида приходят ответом шлюза площадки (`POST /api/Processing/main`,
    сервер 16.12.2026); его устройство не описано — XML процедуры ищется в любом месте ответа."""

    import json

    from app.adapters.sberbank_ast import documents_from_xml, eis_number, purchase_from_response

    xml = _SBER_XML
    for body in (
        xml,
        json.dumps({"result": {"data": xml}}),
        json.dumps({"data": json.dumps({"xml": xml})}),
        json.dumps({"formData": _SBER_FORM_DATA}),
    ):
        root = purchase_from_response(body)
        assert root is not None, body[:60]
        assert documents_from_xml(root), body[:60]
    assert eis_number(purchase_from_response(json.dumps({"d": xml}))) == "32616247862"

    skeleton = {"purchase": {"purchaseinfopanel": {"purchaseinfo": {"purchasecode": ""}}}}
    assert purchase_from_response(json.dumps(skeleton)) is None, "пустой каркас формы — не данные"
    assert purchase_from_response(json.dumps({"datetime": "16.12.2026 17:33"})) is None
    assert purchase_from_response("не JSON и не XML") is None


def test_sberbank_ast_old_card_does_not_open_browser(monkeypatch):
    """Карточка прежнего вида читается обычным запросом — браузер не нужен."""

    import httpx

    from app.adapters import sberbank_ast

    real_client = httpx.Client
    monkeypatch.setattr(
        sberbank_ast.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=_sber_card_html())), **kwargs),
    )
    monkeypatch.setattr(sberbank_ast, "fetch_form_data", lambda url: pytest.fail("браузер для карточки с xmlData"))

    root = sberbank_ast.fetch_purchase_xml("https://utp.sberbank-ast.ru/Trade/NBT/PurchaseView/22/0/0/1")

    assert sberbank_ast.eis_number(root) == "32616247862"


def test_sberbank_ast_new_card_login_only_files_are_taken_from_eis(monkeypatch):
    """Файлы карточки нового вида — тоже на площадке (только после входа): у процедуры со
    ссылкой на ЕИС они берутся оттуда, номер — из ссылки."""

    from app.adapters import sberbank_ast
    from app.adapters.base import DocumentRef

    monkeypatch.setattr(sberbank_ast, "fetch_purchase_xml", lambda url: sberbank_ast.form_data_xml(_SBER_FORM_DATA))
    eis_doc = DocumentRef(file_name="Извещение.pdf", url="https://zakupki.gov.ru/223/filestore/y")
    monkeypatch.setattr(sberbank_ast, "fetch_eis_documents", lambda number: [eis_doc] if number == "32616000001" else [])

    documents = sberbank_ast.SberbankAstAdapter().download_documents(
        "SBR003-260598307100001.1", "https://utp.sberbank-ast.ru/Trade/NBT/PurchaseView/20/0/0/4306274"
    )

    assert [doc.file_name for doc in documents] == ["Извещение.pdf"]


def test_login_page_is_not_saved_as_document():
    from app.services.document_service import is_html_stub

    page = b"\r\n<html><head><title>Object moved</title></head><body>AccessDenied</body></html>"
    assert is_html_stub(page, ".rar")
    assert not is_html_stub(b"Rar!\x1a\x07\x00", ".rar")
    assert not is_html_stub(page, ".html")


class TestEisFallbackNumbers:
    """Запасной путь через ЕИС применим только к закупкам с реестровым номером.

    Ошибка в обе стороны стоит дорого: пропустив номер, система оставит тендер без
    документов; приняв за номер идентификатор площадки (`ПИ602053`), будет ходить в ЕИС
    впустую на каждой карточке."""

    def test_44fz_number(self):
        assert normalize_eis_number("0711200022926000024") == "0711200022926000024"

    def test_223fz_number(self):
        assert normalize_eis_number("32616326147") == "32616326147"

    def test_lot_suffix_is_stripped(self):
        # Lot-online нумерует лоты внутри закупки, в ЕИС закупка числится без суффикса.
        assert normalize_eis_number("32110674684.lot1") == "32110674684"

    def test_platform_identifiers_are_rejected(self):
        for value in ("ПИ602053", "SBR003-260002867000007.1", "АП123145", "3490451", ""):
            assert normalize_eis_number(value) is None, value

    def test_none_is_safe(self):
        assert normalize_eis_number(None) is None


class TestEisFallbackFailures:
    """Сброшенное соединение и «в ЕИС нет такой закупки» — разные исходы, и путать их нельзя.

    С иностранных адресов (из-под VPN) zakupki.gov.ru обрывает TLS-рукопожатие. Пока оба
    случая возвращали пустой список, анализ документов отчитывался «требований сохранено: 0»
    без единого намёка, что документов он не видел, — и человек шёл искать в закупке ТЗ,
    которого система не получала."""

    def test_network_failure_is_raised_not_swallowed(self, monkeypatch):
        import httpx

        from app.adapters import eis_documents
        from app.adapters.eis import EisAdapter

        def reset(self, number):
            raise httpx.ConnectError("[Errno 54] Connection reset by peer")

        monkeypatch.setattr(EisAdapter, "download_documents", reset)

        with pytest.raises(eis_documents.EisUnavailableError) as excinfo:
            eis_documents.fetch_eis_documents("0711200022926000024")
        assert "Connection reset by peer" in str(excinfo.value)

    def test_missing_tender_is_just_no_documents(self, monkeypatch):
        from app.adapters import eis_documents
        from app.adapters.eis import EisAdapter

        def not_found(self, number):
            raise ValueError(f"Тендер {number} не найден в выдаче ЕИС")

        monkeypatch.setattr(EisAdapter, "download_documents", not_found)

        assert eis_documents.fetch_eis_documents("0711200022926000024") == []
