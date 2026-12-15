"""Скачивание и разбор документов тендера (раздел 5.2 ТЗ). Запускается лениво, по требованию
(при первом открытии карточки тендера в интерфейсе — `GET /tenders/{id}/documents`), а не при
каждом плановом опросе источника: скачивать документацию по всем тысячам собранных тендеров
сразу было бы затратно и бессмысленно, если их никто не открывает."""

from __future__ import annotations

import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from loguru import logger
from sqlalchemy import or_ as sa_or, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.base import DocumentRef
from app.adapters.eis_documents import EisUnavailableError, eis_number_of, fetch_eis_documents
from app.adapters.http_utils import DEFAULT_USER_AGENT, resolve_verify
from app.adapters.registry import get_adapter
from app.core.config import get_settings
from app.models.log import LogLevel
from app.models.tender import Tender
from app.models.tender_document import DocumentClass, ParseStatus, TenderDocument, TenderDocumentCheck
from app.services.audit import log_action
from app.services.document_extraction import EXTRACTION_VERSION, extract_text, sniff_extension

DOWNLOAD_TIMEOUT_SECONDS = 60.0
# Пауза между файлами одного комплекта. Площадки (заметнее всего файловый хост ЭТП ГПБ)
# рвут соединение, когда документы запрашиваются подряд без задержки: повторные попытки это
# вытягивают, но половина комплекта скачивалась только со второго-третьего раза, а часть
# терялась совсем. Секунда между файлами дешевле, чем потерянная документация.
DELAY_BETWEEN_DOCUMENTS_SECONDS = 1.0
# Попыток на файл больше, чем на обычный запрос к источнику: разрывы соединения на файловых
# хостах площадок случайны (один и тот же файл со второй-пятой попытки скачивается целиком),
# а цена отказа выше — без документа тендер остаётся без анализа требований.
DOWNLOAD_RETRY_ATTEMPTS = 5
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024  # 50 МБ — защитный предел на один файл
# Как часто комплект документов открытой закупки сверяется с площадкой (раздел 194): чаще —
# лишние запросы к ЕИС при каждом открытии карточки, реже — изменения заказчика видны с опозданием.
RECHECK_INTERVAL = timedelta(hours=6)
# Начало текста ошибки скачивания — по нему недокачанный файл отличается от неразобранного.
DOWNLOAD_ERROR_PREFIX = "Не удалось скачать"


class DocumentTooLargeError(ValueError):
    """Файл превышает предел размера — повторять скачивание бессмысленно."""


def get_storage_root() -> Path:
    root = Path(get_settings().storage_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _guess_extension(file_name: str, url: str) -> str | None:
    # `.strip()`: как минимум ЕИС отдаёт имена файлов с посторонним пробелом на конце
    # (наблюдалось на реальных данных) — без него расширение получалось вида ".pdf " и не
    # совпадало ни с одним расширением в app/services/document_extraction.py.
    for candidate in (file_name.strip(), url.split("?", 1)[0]):
        suffix = Path(candidate).suffix.strip().lower()
        if suffix and len(suffix) <= 6:
            return suffix
    return None


def _download_bytes(url: str, attempts: int | None = None) -> bytes:
    """Скачивает файл с повторными попытками (раздел 5.9 ТЗ: «при ошибке загрузки — повторные
    попытки через настраиваемый интервал»).

    Повтор здесь не теоретический: файловый хост ЭТП ГПБ штатно рвёт соединение на втором
    файле подряд (`Server disconnected without sending a response`) — при последовательном
    скачивании комплекта документации без повтора терялась бы половина файлов.
    """

    settings = get_settings()
    attempts = attempts or max(settings.http_retry_attempts, DOWNLOAD_RETRY_ATTEMPTS)
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        try:
            with httpx.Client(
                headers={"User-Agent": DEFAULT_USER_AGENT},
                timeout=DOWNLOAD_TIMEOUT_SECONDS,
                verify=resolve_verify(url),
                follow_redirects=True,
            ) as client:
                with client.stream("GET", url) as response:
                    response.raise_for_status()
                    chunks = []
                    total = 0
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > MAX_DOCUMENT_BYTES:
                            # Превышение предела — не сетевой сбой: повторять бессмысленно.
                            raise DocumentTooLargeError(
                                f"Файл больше предела {MAX_DOCUMENT_BYTES // (1024 * 1024)} МБ"
                            )
                        chunks.append(chunk)
                    return b"".join(chunks)
        except DocumentTooLargeError:
            raise
        except httpx.HTTPError as exc:
            last_error = exc
            if attempt < attempts:
                delay = min(settings.http_retry_backoff_base * (2 ** (attempt - 1)), 15.0)
                logger.warning(
                    f"Скачивание {url} не удалось (попытка {attempt} из {attempts}): {exc}; "
                    f"повтор через {delay:.1f} с"
                )
                time.sleep(delay)

    raise last_error if last_error else RuntimeError("Файл не скачан")


_HTML_START = (b"<!doctype html", b"<html", b"<head")
_HTML_TAGS = (b"<html", b"<script", b"<body", b"<!doctype html", b"<meta ")

LOGIN_PAGE_ERROR = (
    "Вместо файла площадка вернула веб-страницу — обычно это требование войти в личный "
    "кабинет. Скачайте файл на площадке вручную и приложите кнопкой «Добавить файл»."
)


def is_html_stub(content: bytes, file_type: str | None) -> bool:
    """Скачалась веб-страница, а не документ (замечание 22.10.2026): Сбербанк-АСТ без входа
    отдаёт вместо файла страницу «Для скачивания файла требуется войти в систему», и она
    сохранялась под именем «Закупочная документация.rar» — «битый архив» в карточке."""

    if (file_type or "").lower() in {".html", ".htm"}:
        return False
    head = content[:512].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith(_HTML_START):
        return True
    # Страница без пролога: «Подождите, идёт формирование архива…» Росэлторга начинается с
    # `<script>` после пробелов (слепок 15.12.2026) и лежала как «битый ZIP». Признак — разметка
    # в начале файла, формат которого по содержимому не узнан (у настоящего документа есть
    # сигнатура).
    if sniff_extension(content) is None:
        return any(tag in content[:2048].lower() for tag in _HTML_TAGS)
    return False


def _process_document(doc: TenderDocument, tender_dir: Path, attempts: int | None = None) -> None:
    try:
        content = _download_bytes(doc.source_url, attempts) if attempts else _download_bytes(doc.source_url)
    except Exception as exc:  # noqa: BLE001 - ошибка одного документа не должна прервать остальные
        doc.parse_status = ParseStatus.ERROR.value
        doc.parse_error = f"{DOWNLOAD_ERROR_PREFIX}: {exc}"
        return
    doc.parse_error = None
    if is_html_stub(content, doc.file_type or _guess_extension(doc.file_name, doc.source_url)):
        doc.parse_status = ParseStatus.ERROR.value
        doc.parse_error = LOGIN_PAGE_ERROR
        return

    # Тип определяем по имени/ссылке, а если там ничего не сказано — по содержимому файла:
    # часть площадок отдаёт документ по ссылке вида `/file/get/id/12345`, без расширения,
    # и такой документ раньше сохранялся безымянным и оставался без текста.
    doc.file_type = (
        doc.file_type
        or _guess_extension(doc.file_name, doc.source_url)
        or sniff_extension(content)
    )
    file_path = tender_dir / f"{doc.id}{doc.file_type or ''}"
    file_path.write_bytes(content)
    doc.storage_path = str(file_path.relative_to(get_storage_root()))
    doc.downloaded_at = datetime.now(timezone.utc)

    try:
        doc.extracted_text = extract_text(doc.file_type, content)
        doc.parse_status = ParseStatus.SUCCESS.value
        doc.extraction_version = EXTRACTION_VERSION
    except Exception as exc:  # noqa: BLE001 - файл уже скачан и сохранён, ошибка — только в разборе текста
        doc.parse_status = ParseStatus.ERROR.value
        doc.parse_error = f"Файл скачан, но текст не извлечён: {exc}"


def reextract_stale_documents(db: Session, tender: Tender) -> int:
    """Переразбирает документы, разобранные устаревшими правилами (см. `EXTRACTION_VERSION`).

    Файл берётся из хранилища, заново по сети не скачивается: правила поменялись, а сам файл
    тот же. Без этого изменение разбора действовало бы только на будущие тендеры, а у всех
    ранее собранных текст навсегда остался бы неполным — например, без технического задания,
    лежащего внутри вложенного архива.

    Возвращает число переразобранных документов.
    """

    documents = list(
        db.scalars(
            select(TenderDocument).where(
                TenderDocument.tender_id == tender.id,
                TenderDocument.storage_path.is_not(None),
                sa_or(
                    TenderDocument.extraction_version.is_(None),
                    TenderDocument.extraction_version < EXTRACTION_VERSION,
                ),
            )
        )
    )

    updated = 0
    for doc in documents:
        file_path = get_storage_root() / (doc.storage_path or "")
        if not file_path.is_file():
            continue  # файл удалён из хранилища — оставляем текст, который уже есть
        content = file_path.read_bytes()
        if is_html_stub(content, doc.file_type):
            # Сохранённая до 15.12.2026 веб-страница под именем файла (раздел 195): теперь она
            # узнаётся и без пролога `<html>` — и тогда за файлом идут в ЕИС.
            doc.parse_status = ParseStatus.ERROR.value
            doc.parse_error = LOGIN_PAGE_ERROR
            doc.extracted_text = None
            doc.extraction_version = EXTRACTION_VERSION
            updated += 1
            continue
        try:
            text = extract_text(doc.file_type, content)
        except Exception as exc:  # noqa: BLE001 - один документ не должен ронять анализ тендера
            logger.warning(f"Переразбор документа «{doc.file_name}» не удался: {exc}")
            if not doc.extracted_text:
                # «Успешно, но пусто» прятало причину — например, RAR без распаковщика (раздел 194).
                doc.parse_status = ParseStatus.ERROR.value
                doc.parse_error = f"Файл скачан, но текст не извлечён: {exc}"
                updated += 1
            continue

        doc.extraction_version = EXTRACTION_VERSION
        if text:
            doc.extracted_text = text
            doc.parse_status = ParseStatus.SUCCESS.value
            doc.parse_error = None
        updated += 1

    if updated:
        db.commit()
    return updated


# Автоклассификация документа по имени файла (раздел 5.6 ТЗ, вкладка «Документы»).
# Детерминированно, а не моделью: имя файла на площадках говорящее («ТЗ.docx»,
# «Проект контракта.pdf», «Смета.xlsx»), и тратить на это обращение к модели по каждому
# файлу — платить за то, что решается перечнем подстрок. Что не опознано — `other`, и
# человек поправит класс вручную.
_CLASS_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        DocumentClass.TZ_DESCRIPTION.value,
        ("тех", "тз", "техническое задание", "описание объекта", "оод", "спецификац"),
    ),
    (DocumentClass.SSR.value, ("смет", "сср", "расчет цены", "расчёт цены", "нмцк", "кс-2")),
    (DocumentClass.CONTRACT.value, ("контракт", "договор", "соглашен")),
    (DocumentClass.PROTOCOL.value, ("протокол",)),
    (DocumentClass.NOTICE.value, ("извещ", "объявлен")),
)


# Файл с изменениями в техническое задание: «ДоЗ_34001_ИЗМ_внесение изменений в ТТ.zip»,
# «Изменения в ТЗ.docx». По одному слову «изменени» нельзя — «Уведомление об изменении №1»
# не ТЗ, — поэтому нужно ещё и слово о требованиях (раздел 118, закупка 32616535832).
_TZ_CHANGE_RE = re.compile(
    r"(изменен|\bизм\b|\bизм_|редакци)\w*.*(\bтт\b|\bтз\b|техническ|требован)"
    r"|(\bтт\b|\bтз\b|техническ|требован).*(изменен|\bизм\b|\bизм_|редакци)",
    re.IGNORECASE,
)


def classify_document(file_name: str) -> str:
    """Класс документа по имени файла. Порядок перечня — от более специфичного к общему:
    «протокол рассмотрения заявок по проекту контракта» должен стать протоколом, а не
    контрактом."""

    name = (file_name or "").lower()
    if _TZ_CHANGE_RE.search(name):
        return DocumentClass.TZ_DESCRIPTION.value
    for document_class, markers in _CLASS_MARKERS:
        if any(marker in name for marker in markers):
            return document_class
    return DocumentClass.OTHER.value


def list_tender_documents(db: Session, tender_id: uuid.UUID) -> list[TenderDocument]:
    return list(
        db.scalars(
            select(TenderDocument)
            .where(TenderDocument.tender_id == tender_id)
            .order_by(TenderDocument.created_at)
        )
    )


def _drop_login_stubs(db: Session, documents: list[TenderDocument]) -> list[TenderDocument]:
    """Убирает документы, скачанные до 22.10.2026 со ссылок Сбербанк-АСТ «только после входа»:
    в них лежит веб-страница, а не файл. Если в комплекте не осталось ничего, документы
    запрашиваются заново — теперь из ЕИС (`SberbankAstAdapter.download_documents`)."""

    from app.adapters.sberbank_ast import LOGIN_ONLY_FILE

    stubs = [
        doc
        for doc in documents
        if doc.parse_status == ParseStatus.ERROR.value
        and not doc.extracted_text
        # Уже распознанная заглушка — не перекачивать при каждом открытии карточки.
        and doc.parse_error != LOGIN_PAGE_ERROR
        and LOGIN_ONLY_FILE.search(doc.source_url or "")
    ]
    if not stubs or len(stubs) < len(documents):
        return documents
    for doc in stubs:
        if doc.storage_path:
            (get_storage_root() / doc.storage_path).unlink(missing_ok=True)
        db.delete(doc)
    db.flush()
    return []


def sync_tender_documents(db: Session, tender: Tender) -> list[TenderDocument]:
    """Скачивает документы тендера при первом обращении; при повторном — просто возвращает уже
    сохранённые записи (не перекачивает заново). Источник без реализованного адаптера — не
    ошибка, просто пустой список (у площадки могло не быть перечня документов вовсе)."""

    documents, _ = sync_tender_documents_with_status(db, tender)
    return documents


def sync_tender_documents_with_status(
    db: Session, tender: Tender
) -> tuple[list[TenderDocument], str | None]:
    """То же, что `sync_tender_documents`, но вторым значением — почему перечня документов
    нет, если его не удалось получить с площадки (или из ЕИС как запасного источника).

    Пустой список без причины и пустой список из-за сброшенного соединения выглядят
    одинаково, а означают разное: в первом случае документов у закупки нет, во втором они
    есть, но zakupki.gov.ru не ответил (так бывает с иностранных адресов, из-под VPN).
    Анализ документов обязан различать эти случаи в отчёте — иначе человек читает
    «требований не найдено» и идёт искать в закупке ТЗ, которого система не видела."""

    existing = list_tender_documents(db, tender.id)
    existing = _drop_login_stubs(db, existing)
    if existing:
        return existing, None

    try:
        doc_refs = list_document_refs(tender)
    except Exception as exc:  # noqa: BLE001 - изоляция сбоя одного тендера от остальных (раздел 5.1, 5.9 ТЗ)
        reason = _failure_text(exc)
        logger.warning(f"Не удалось получить список документов тендера {tender.id}: {reason}")
        log_action(
            db,
            component="documents",
            action=f"sync_documents:{tender.external_id}",
            result="error",
            level=LogLevel.WARNING,
            details=reason,
        )
        _mark_checked(db, tender, reason)
        db.commit()
        return [], reason

    results, errors = _store_new_documents(db, tender, doc_refs, set())
    results += _eis_instead_of_gated(db, tender, results)
    _mark_checked(db, tender, None)
    log_action(
        db,
        component="documents",
        action=f"sync_documents:{tender.external_id}",
        result="success" if not errors else "partial_error",
        level=LogLevel.INFO if not errors else LogLevel.WARNING,
        details=f"Скачано {len(results)}, ошибок {errors}",
    )
    db.commit()
    for doc in results:
        db.refresh(doc)
    return results, None


# Адаптеры, у которых перечень файлов и так берётся из ЕИС по номеру: второй заход в ЕИС за
# тем же номером ничего не добавит.
_EIS_BACKED_ADAPTERS = frozenset({"eis", "gosplan", "tenderplan", "lot_online", "etprf"})


def list_document_refs(tender: Tender) -> list[DocumentRef]:
    """Перечень файлов закупки: с площадки, а если площадка ничего не дала — из ЕИС.

    Запасной путь через ЕИС раньше был у каждого адаптера свой, и не у всех: ЭТП ГПБ без
    страницы процедуры отдавала пустой список, Фабрикант, ZakazRF и ТЭК-Торг при сбое своей
    карточки до ЕИС не доходили вовсе. Теперь он общий (15.12.2026, раздел 194) — и берёт номер
    ЕИС не только из идентификатора площадки, но и из реестрового номера записи (у Lot-online
    идентификатор свой, `RAD…`). Пустой список — только если документов нет нигде; не удалось
    получить ни там, ни там — исключение, его текст увидит человек.
    """

    adapter = get_adapter(tender.source.adapter_key) if tender.source else None
    refs: list[DocumentRef] = []
    error: Exception | None = None
    if adapter is not None:
        try:
            refs = adapter.download_documents(tender.external_id, tender.source_url)
        except Exception as exc:  # noqa: BLE001 - дальше запасной путь через ЕИС
            error = exc
    if refs:
        return refs

    number = eis_number_of(tender.external_id, tender.registry_number, tender.source_url)
    eis_backed = adapter is not None and adapter.source_key in _EIS_BACKED_ADAPTERS
    if number and not eis_backed and not isinstance(error, EisUnavailableError):
        try:
            refs = fetch_eis_documents(number)
        except EisUnavailableError as exc:
            error = error or exc
        if refs:
            return refs
    if error is not None:
        raise error
    return refs


def _gated(doc: TenderDocument) -> bool:
    """Файл площадки закрыт входом: вместо файла — страница «войдите» или ответ 401/403."""

    if doc.parse_status != ParseStatus.ERROR.value or doc.extracted_text:
        return False
    error = doc.parse_error or ""
    return error == LOGIN_PAGE_ERROR or (
        error.startswith(DOWNLOAD_ERROR_PREFIX) and bool(re.search(r"\b40[13]\b", error))
    )


def _eis_instead_of_gated(
    db: Session, tender: Tender, documents: list[TenderDocument]
) -> list[TenderDocument]:
    """Все файлы площадки закрыты входом, а у закупки есть номер ЕИС — тот же комплект из ЕИС
    (15.12.2026, раздел 195). Корпоративные секции Росэлторга отдают вместо файлов «У вашей
    организации нет доступа к данной процедуре» и «Просмотр доступен только авторизованным»
    (32616503162, 32616674240), ТЭК-Торг — 403: раньше закупка так и оставалась с одними
    ошибками, хотя по закону та же документация лежит в ЕИС.

    Файлы площадки не удаляются: человек видит, что на площадке они закрыты, и может скачать
    их там под своей учёткой."""

    if not documents or not all(_gated(doc) for doc in documents):
        return []
    if any("zakupki.gov.ru" in (doc.source_url or "") for doc in documents):
        return []
    number = eis_number_of(tender.external_id, tender.registry_number, tender.source_url)
    if number is None:
        return []
    try:
        refs = fetch_eis_documents(number)
    except Exception as exc:  # noqa: BLE001 - остаются файлы площадки с их причиной
        logger.warning(f"Файлы закупки {number} закрыты на площадке, а из ЕИС не получены: {exc}")
        return []
    added, _ = _store_new_documents(db, tender, refs, {doc.source_url for doc in documents})
    return added


def _failure_text(exc: Exception) -> str:
    """Причина для человека: «ЕИС не ответил: …», а не голое имя исключения."""

    text = str(exc).strip()
    if isinstance(exc, httpx.TimeoutException):
        return f"площадка не ответила вовремя ({text or type(exc).__name__})"
    if isinstance(exc, httpx.HTTPError):
        return f"площадка не ответила: {text or type(exc).__name__}"
    return text or type(exc).__name__


def _store_new_documents(
    db: Session, tender: Tender, doc_refs: list[DocumentRef], known_urls: set[str]
) -> tuple[list[TenderDocument], int]:
    """Сохраняет и скачивает файлы, которых у закупки ещё нет. Возвращает новые документы и
    число тех из них, что не скачались или не разобрались."""

    tender_dir = get_storage_root() / str(tender.id)
    tender_dir.mkdir(parents=True, exist_ok=True)

    results: list[TenderDocument] = []
    errors = 0
    seen_urls = set(known_urls)
    for ref in doc_refs:
        if ref.url in seen_urls:
            continue  # уже есть или адаптер отдал дубль ссылки в одном вызове
        seen_urls.add(ref.url)

        doc = TenderDocument(
            tender_id=tender.id,
            file_name=ref.file_name,
            file_type=_guess_extension(ref.file_name, ref.url),
            source_url=ref.url,
            document_class=classify_document(ref.file_name),
        )
        try:
            # Savepoint, а не обычный flush: конкурентный запрос за той же карточкой тендера
            # (двойной вызов эффекта в React StrictMode при разработке, два пользователя открыли
            # одну карточку одновременно и т.п.) мог успеть создать документ с этим же URL первым
            # — без savepoint конфликт уникального ограничения испортил бы всю транзакцию целиком,
            # а не только эту одну вставку.
            with db.begin_nested():
                db.add(doc)
                db.flush()
        except IntegrityError:
            existing_doc = db.scalar(
                select(TenderDocument).where(
                    TenderDocument.tender_id == tender.id, TenderDocument.source_url == ref.url
                )
            )
            if existing_doc and ref.url not in known_urls:
                results.append(existing_doc)
            continue

        if results:
            time.sleep(DELAY_BETWEEN_DOCUMENTS_SECONDS)

        _process_document(doc, tender_dir)
        if doc.parse_status == ParseStatus.ERROR.value:
            errors += 1
        results.append(doc)
    return results, errors


def _mark_checked(db: Session, tender: Tender, error: str | None) -> None:
    check = db.get(TenderDocumentCheck, tender.id)
    if check is None:
        check = TenderDocumentCheck(tender_id=tender.id, checked_at=datetime.now(timezone.utc))
        db.add(check)
    check.checked_at = datetime.now(timezone.utc)
    check.error = error[:2000] if error else None
    db.flush()


def last_check(db: Session, tender: Tender) -> TenderDocumentCheck | None:
    return db.get(TenderDocumentCheck, tender.id)


_CLOSED_STATUSES = frozenset({"completed", "cancelled"})


def needs_recheck(db: Session, tender: Tender, documents: list[TenderDocument]) -> bool:
    """Пора ли сверить комплект с площадкой: есть недокачанные файлы, либо закупка ещё идёт и
    с прошлой сверки прошло больше `RECHECK_INTERVAL`."""

    check = last_check(db, tender)
    if check is not None and datetime.now(timezone.utc) - check.checked_at < RECHECK_INTERVAL:
        return False
    if any(_download_failed(doc) for doc in documents):
        return True
    return (tender.status or "") not in _CLOSED_STATUSES


def _download_failed(doc: TenderDocument) -> bool:
    return (
        doc.parse_status == ParseStatus.ERROR.value
        and not doc.storage_path
        and (doc.parse_error or "").startswith(DOWNLOAD_ERROR_PREFIX)
    )


def refresh_tender_documents(db: Session, tender: Tender, *, force: bool = False) -> str | None:
    """Сверяет сохранённый комплект документов с площадкой (раздел 194): докачивает файлы,
    которые в прошлый раз не скачались, и дописывает новые. Уже скачанные не трогает.

    Возвращает причину, если перечень файлов получить не удалось. Без `force` ничего не
    делает, если сверка была недавно (`needs_recheck`)."""

    existing = list_tender_documents(db, tender.id)
    if not existing:
        _, error = sync_tender_documents_with_status(db, tender)
        return error
    if not force and not needs_recheck(db, tender, existing):
        return None

    tender_dir = get_storage_root() / str(tender.id)
    tender_dir.mkdir(parents=True, exist_ok=True)
    retried = 0
    for doc in existing:
        if _download_failed(doc):
            # Одна-две попытки, а не пять: файл уже не скачался однажды, и сверка не должна
            # висеть минутами на одном мёртвом адресе.
            _process_document(doc, tender_dir, attempts=2)
            retried += 1

    error: str | None = None
    added: list[TenderDocument] = []
    try:
        refs = list_document_refs(tender)
    except Exception as exc:  # noqa: BLE001 - сверка не должна ронять карточку
        error = _failure_text(exc)
        refs = []
    if refs:
        added, _ = _store_new_documents(db, tender, refs, {doc.source_url for doc in existing})
    added += _eis_instead_of_gated(db, tender, existing + added)

    _mark_checked(db, tender, error)
    if added or retried:
        log_action(
            db,
            component="documents",
            action=f"refresh_documents:{tender.external_id}",
            result="success" if not error else "partial_error",
            level=LogLevel.INFO,
            details=f"Новых файлов {len(added)}, повторно скачано {retried}" + (f"; {error}" if error else ""),
        )
    db.commit()
    return error


def refresh_in_background(tender_id: uuid.UUID) -> None:
    """Сверка комплекта после ответа на открытие карточки: человек видит сохранённые файлы
    сразу, а новые и докачанные — при следующем открытии."""

    from app.db.session import SessionLocal

    with SessionLocal() as db:
        tender = db.get(Tender, tender_id)
        if tender is None:
            return
        try:
            refresh_tender_documents(db, tender)
        except Exception as exc:  # noqa: BLE001 - фоновая сверка не должна шуметь в ответе
            db.rollback()
            logger.warning(f"Сверка документов закупки {tender_id} не удалась: {exc}")
