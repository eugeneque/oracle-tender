"""Перечень файлов закупки ЕИС без HTML-страниц zakupki.gov.ru (15.12.2026, раздел 195).

**Что случилось.** С 11.12.2026 ЕИС отвечает на любую HTML-страницу (поиск, карточка извещения,
вкладка «Документы» — и 44-ФЗ, и 223-ФЗ) не карточкой, а страницей «Проверка браузера»
(Anubis: JavaScript решает задачу на вычисление, и только после этого сайт пускает дальше).
HTTP-ответ при этом 200, поэтому раньше это выглядело как «карточка не та» или «закупка не
найдена в выдаче», а у закупки — «Документов нет» (32616702045, слепок с боевого сервера
15.12.2026: все 330 запросов к страницам ЕИС получили проверку).

**Почему не обходим.** Проверка — защита сайта от автоматических посетителей, и решать её
программой значит выдавать робота за браузер. Файловое хранилище ЕИС (`…/filestore/public/…`)
проверкой не закрыто — файлы по прямым ссылкам скачиваются, как и раньше. Не хватает только
перечня ссылок, а он есть в данных самой ЕИС, которые раздают сервисы с открытым API:

- **Госплан** (`gosplan.info`) — XML извещений ЕИС в JSON: у 44-ФЗ
  `/fz44/purchases/{номер}/notification` → `attachmentsInfo.attachmentInfo[]`, у 223-ФЗ
  `/fz223/purchases/{номер}` → `docs[].source.attachments.document[]`; в обоих — имя файла и
  ссылка на хранилище ЕИС. Работает и без ключа (бесплатный контур, 10 запросов в минуту).
- **Тендерплан** — если в «Настройки → Тендерплан» задан токен: поиск по номеру и полная модель
  тендера с файлами.

Сайт ЕИС не выброшен: если проверку снимут, страницы снова дадут перечень (`EisAdapter`).
"""

from __future__ import annotations

import re

from app.adapters.base import DocumentRef
from app.models.tender_document import DocumentClass

# Ссылки на файлы ЕИС в данных Госплана. Печатные формы и подписи — не документация.
_EIS_FILE_URL = re.compile(r"^https?://([a-z0-9.-]+\.)?zakupki\.gov\.ru/.*(filestore|download)", re.IGNORECASE)
_FILESTORE_44 = "https://zakupki.gov.ru/44fz/filestore/public/1.0/download/priz/file.html?uid={uid}"


class FileListSkipped(Exception):
    """Источник перечня не настроен (нет токена) — не ошибка, просто его нет."""


def _as_list(value) -> list:
    """XML → JSON у Госплана: один элемент — объект, несколько — список."""

    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _clean_name(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _add(
    refs: list[DocumentRef], seen: set[str], name: str, url: str, document_class: str | None = None
) -> None:
    if not url or url in seen:
        return
    seen.add(url)
    refs.append(DocumentRef(file_name=name or "Документ", url=url, document_class=document_class))


def gosplan_44_attachments(notification: dict) -> list[DocumentRef]:
    """Файлы извещения 44-ФЗ из ответа `/fz44/purchases/{номер}/notification`.

    Ссылка — поле `url`; если его нет, она строится из `publishedContentId` так же, как её
    строит сама ЕИС (проверено на 0373200026426000234: обе дают один и тот же адрес)."""

    source = (notification or {}).get("source") or {}
    infos = _as_list(((source.get("attachmentsInfo") or {}).get("attachmentInfo")))
    refs: list[DocumentRef] = []
    seen: set[str] = set()
    for info in infos:
        if not isinstance(info, dict):
            continue
        url = str(info.get("url") or "").strip()
        if not url and info.get("publishedContentId"):
            url = _FILESTORE_44.format(uid=info["publishedContentId"])
        name = _clean_name(info.get("fileName") or info.get("docDescription"))
        _add(refs, seen, name, url)
    return refs


def _files_in(node, refs: list[DocumentRef], seen: set[str], document_class: str | None = None) -> None:
    """Все файлы ЕИС внутри документа 223-ФЗ: у извещения, у лотов, у протоколов — вложенность
    у видов документов разная, общий признак — `fileName` рядом со ссылкой на хранилище."""

    if isinstance(node, dict):
        url = str(node.get("url") or "").strip()
        name = _clean_name(node.get("fileName"))
        if name and _EIS_FILE_URL.match(url):
            _add(refs, seen, name, url, document_class)
        for value in node.values():
            if isinstance(value, (dict, list)):
                _files_in(value, refs, seen, document_class)
    elif isinstance(node, list):
        for value in node:
            _files_in(value, refs, seen, document_class)


def is_protocol_223(doc: dict) -> bool:
    return str(doc.get("doc_type") or "").startswith("purchaseProtocol")


def protocol_files_223(doc: dict) -> list[DocumentRef]:
    """Файлы одного протокола 223-ФЗ (`docs[]` ответа о закупке) — с классом «Протокол»: имя файла
    протокола бывает любым («0089-КР-26-1_32616122042_общие ч.doc», «0200-ИА-26-3 -
    итоговый.docx» — 32616122042, 32616208058), и по имени он протоколом не опознаётся, а разбор
    итогов (`protocol_results_service`) читает только протоколы (раздел 199)."""

    refs: list[DocumentRef] = []
    _files_in(doc.get("source"), refs, set(), DocumentClass.PROTOCOL.value)
    return refs


def is_protocol_44(doc: dict) -> bool:
    return "protocol" in str(doc.get("doc_type") or "").lower()


def protocol_files_44(doc: dict, name: str) -> list[DocumentRef]:
    """Файлы одного протокола 44-ФЗ (`ep…Protocol…` в `docs[]` ответа о закупке, раздел 199):
    печатная форма протокола (`extPrintFormInfo` — файл в хранилище ЕИС, обычно docx, его
    размещает площадка) и приложения (`attachmentsInfo`). Имени у печатной формы в данных нет —
    оно составляется из названия протокола, как в карточке (`name`): «Протокол подведения итогов
    определения поставщика (подрядчика, исполнителя) №ИЭОК1.docx».

    Печатная форма, которую строит сама ЕИС (`printFormInfo`, страница `printForm/view.html`), —
    не файл, а страница сайта, закрытая проверкой браузера (раздел 195): её не берём."""

    source = doc.get("source") or {}
    refs: list[DocumentRef] = []
    seen: set[str] = set()
    printed = source.get("extPrintFormInfo") or {}
    url = str(printed.get("url") or "").strip() if isinstance(printed, dict) else ""
    if _EIS_FILE_URL.match(url):
        kind = re.sub(r"[^0-9a-z]", "", str(printed.get("fileType") or "").lower())[:8]
        _add(refs, seen, f"{name}.{kind}" if kind else name, url, DocumentClass.PROTOCOL.value)
    for info in _as_list((source.get("attachmentsInfo") or {}).get("attachmentInfo")):
        if not isinstance(info, dict):
            continue
        link = str(info.get("url") or "").strip()
        if not link and info.get("publishedContentId"):
            link = _FILESTORE_44.format(uid=info["publishedContentId"])
        file_name = _clean_name(info.get("fileName") or info.get("docDescription"))
        _add(refs, seen, file_name, link, DocumentClass.PROTOCOL.value)
    return refs


def gosplan_44_protocols(purchase: dict | None) -> list[DocumentRef]:
    """Файлы всех протоколов закупки 44-ФЗ из ответа `/fz44/purchases/{номер}` (поле `docs`), в
    порядке размещения, все редакции — как на вкладке «Документы» ЕИС."""

    from app.adapters.eis_open_data import protocol_name_44

    docs = [doc for doc in _as_list((purchase or {}).get("docs")) if isinstance(doc, dict) and is_protocol_44(doc)]
    refs: list[DocumentRef] = []
    seen: set[str] = set()
    for doc in sorted(docs, key=lambda d: str(d.get("published_at") or "")):
        for ref in protocol_files_44(doc, protocol_name_44(doc)):
            _add(refs, seen, ref.file_name, ref.url, ref.document_class)
    return refs


def _version_key(doc: dict) -> tuple:
    source = doc.get("source") or {}
    try:
        version = int(str(source.get("version") or 0))
    except ValueError:
        version = 0
    published = str(doc.get("published_at") or source.get("publicationDateTime") or "")
    return version, published


def gosplan_223_attachments(purchase: dict) -> list[DocumentRef]:
    """Файлы закупки 223-ФЗ из ответа `/fz223/purchases/{номер}` (поле `docs`).

    Каждая редакция извещения перечисляет весь комплект документации своей редакции, поэтому
    из извещений берётся последняя — иначе в разбор попали бы и старое ТЗ, и новое. Остальные
    документы (разъяснения, протоколы) — все. Если у последней редакции файлов нет, берутся
    файлы всех редакций: пустой комплект недостоверен, а лишняя старая редакция — видна по
    имени файла.
    """

    docs = [doc for doc in _as_list((purchase or {}).get("docs")) if isinstance(doc, dict)]
    notices = [doc for doc in docs if str(doc.get("doc_type") or "").startswith("purchaseNotice")]
    others = [doc for doc in docs if doc not in notices]

    refs: list[DocumentRef] = []
    seen: set[str] = set()
    if notices:
        latest = max(notices, key=_version_key)
        _files_in(latest.get("source"), refs, seen)
        if not refs:
            for doc in sorted(notices, key=_version_key, reverse=True):
                _files_in(doc.get("source"), refs, seen)
    for doc in others:
        # Файлы протокола — с классом «Протокол» (раздел 199), остальные — по имени файла.
        _files_in(doc.get("source"), refs, seen, DocumentClass.PROTOCOL.value if is_protocol_223(doc) else None)
    return refs


def tenderplan_attachments(model: dict) -> list[DocumentRef]:
    """Файлы из полной модели тендера Тендерплана (`/api/tenders/get`)."""

    refs: list[DocumentRef] = []
    seen: set[str] = set()
    for attachment in _as_list((model or {}).get("attachments")):
        if not isinstance(attachment, dict):
            continue
        url = str(attachment.get("href") or "").strip()
        name = _clean_name(attachment.get("realName") or attachment.get("displayName"))
        if url and name:
            _add(refs, seen, name, url)
    return refs


def tenderplan_ids_for_number(payload, number: str) -> list[str]:
    """ИД Тендерплана записей с этим номером из ответа `/api/search/tender`.

    Схема ответа в OpenAPI Тендерплана не описана (поле `responses` пустое), поэтому ищем по
    смыслу: объект с `_id` и `number`, номер которого — этот реестровый номер. Чужие записи
    (номер упомянут в тексте) не берутся."""

    from app.adapters.eis_documents import normalize_eis_number

    found: list[str] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            tp_id = str(node.get("_id") or "").strip()
            if tp_id and normalize_eis_number(str(node.get("number") or "")) == number and tp_id not in found:
                found.append(tp_id)
            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(payload)
    return found


def gosplan_refs(number: str) -> list[DocumentRef] | None:
    """Перечень из Госплана. `None` — Госплан такой закупки не знает (ещё не выкачал)."""

    from app.adapters.gosplan import GosplanAdapter

    return GosplanAdapter.with_stored_key().document_refs(number)


def tenderplan_refs(number: str) -> list[DocumentRef] | None:
    """Перечень из Тендерплана. `FileListSkipped` — токен не задан."""

    from app.adapters.tenderplan import TenderplanAdapter, TenderplanNoTokenError

    try:
        return TenderplanAdapter().eis_document_refs(number)
    except TenderplanNoTokenError as exc:
        raise FileListSkipped(str(exc)) from exc


def mirror_sources() -> list[tuple[str, object]]:
    """Источники перечня по порядку опроса: (название для человека, функция номер → перечень).

    Отдельной функцией — тесты, которым сеть не нужна, подменяют её пустым списком."""

    return [("Госплан", gosplan_refs), ("Тендерплан", tenderplan_refs)]
