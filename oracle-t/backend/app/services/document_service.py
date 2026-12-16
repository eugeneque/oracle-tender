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
from sqlalchemy.dialects.postgresql import insert as pg_insert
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
# Файл «скачивается» дольше этого — тот, кто его скачивал, не закончил (перезапуск сервера,
# упавший процесс): сверка комплекта скачивает его заново (16.12.2026, раздел 198).
PENDING_STALE = timedelta(minutes=15)
# Повторная сверка с `force` (наблюдение за изменениями) не раньше: две одновременные сверки
# одной закупки качали бы одни и те же новые файлы.
FORCED_REFRESH_LEASE = timedelta(minutes=2)
# Сколько разбор ждёт файлы, которые скачивает другой запрос (открытая карточка).
PENDING_WAIT_SECONDS = 300.0
PENDING_POLL_SECONDS = 2.0
# Перечень файлов запрашивает один запрос: Госплан с двумя паузами по 48 с после 429 — около
# двух минут. Отметка старше — запрос не дожил до конца, перечень можно запросить снова.
LIST_LEASE = timedelta(minutes=3)
# Сколько другое открытие карточки ждёт чужой перечень файлов (соединение между проверками
# отдаётся в пул). Не дождались — «перечень ещё запрашивается», а не «документов нет».
LIST_WAIT_SECONDS = 150.0
LIST_POLL_SECONDS = 1.0
LIST_IN_PROGRESS = "перечень файлов ещё запрашивается у площадки — откройте вкладку через минуту"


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


def _release(db: Session) -> None:
    """Завершает транзакцию и возвращает соединение в пул, не сбрасывая загруженные объекты.

    Скачивание файлов и запросы к площадкам идут минутами (повторы, 429 Госплана, медленный
    zakupki.gov.ru). Раньше всё это шло внутри открытой транзакции, где уже была вставлена
    строка документа: соседний запрос за той же закупкой ждал блокировку уникального ключа,
    каждый такой запрос держал соединение, пул (5 + 10) кончался — и вставал весь API, вплоть
    до `/health` (16.12.2026, раздел 198). Теперь перед сетью транзакция закрывается.
    `expire_on_commit` выключается на этот коммит, чтобы чтение уже загруженных полей не
    открывало новую транзакцию посреди скачивания."""

    previous = db.expire_on_commit
    db.expire_on_commit = False
    try:
        db.commit()
    finally:
        db.expire_on_commit = previous


def _fetch_document(
    url: str,
    file_name: str,
    file_type: str | None,
    target: Path,
    attempts: int | None = None,
) -> dict:
    """Скачивает файл, сохраняет на диск и извлекает текст — без базы данных. Возвращает
    значения полей документа; записывает их `_apply` в короткой транзакции.

    `target` — путь без расширения (`<папка закупки>/<id документа>`)."""

    try:
        content = _download_bytes(url, attempts) if attempts else _download_bytes(url)
    except Exception as exc:  # noqa: BLE001 - ошибка одного документа не должна прервать остальные
        return {"parse_status": ParseStatus.ERROR.value, "parse_error": f"{DOWNLOAD_ERROR_PREFIX}: {exc}"}
    if is_html_stub(content, file_type or _guess_extension(file_name, url)):
        return {"parse_status": ParseStatus.ERROR.value, "parse_error": LOGIN_PAGE_ERROR}

    # Тип определяем по имени/ссылке, а если там ничего не сказано — по содержимому файла:
    # часть площадок отдаёт документ по ссылке вида `/file/get/id/12345`, без расширения,
    # и такой документ раньше сохранялся безымянным и оставался без текста.
    file_type = file_type or _guess_extension(file_name, url) or sniff_extension(content)
    file_path = target.with_name(f"{target.name}{file_type or ''}")
    file_path.write_bytes(content)
    fields: dict = {
        "parse_error": None,
        "file_type": file_type,
        "storage_path": str(file_path.relative_to(get_storage_root())),
        "downloaded_at": datetime.now(timezone.utc),
    }
    try:
        fields["extracted_text"] = extract_text(file_type, content)
        fields["parse_status"] = ParseStatus.SUCCESS.value
        fields["extraction_version"] = EXTRACTION_VERSION
    except Exception as exc:  # noqa: BLE001 - файл уже скачан и сохранён, ошибка — только в разборе текста
        fields["parse_status"] = ParseStatus.ERROR.value
        fields["parse_error"] = f"Файл скачан, но текст не извлечён: {exc}"
    return fields


def _apply(doc: TenderDocument, fields: dict) -> None:
    for name, value in fields.items():
        setattr(doc, name, value)


def _process_document(doc: TenderDocument, tender_dir: Path, attempts: int | None = None) -> None:
    """Скачать и разобрать один документ «на месте» — для вызовов, которым не нужна
    короткая транзакция (документ ещё не виден другим запросам)."""

    _apply(doc, _fetch_document(doc.source_url, doc.file_name, doc.file_type, tender_dir / str(doc.id), attempts))


def _download_claimed(
    db: Session, tender_dir: Path, claimed: list[tuple], attempts: int | None = None
) -> int:
    """Скачивает документы, строки которых уже сохранены и закоммичены (`claimed`: id, ссылка,
    имя, тип). Сеть и разбор — вне транзакции, запись итога — короткой транзакцией на каждый
    файл: открытая карточка видит готовые файлы по мере скачивания. Возвращает число ошибок."""

    errors = 0
    for index, (doc_id, url, file_name, file_type) in enumerate(claimed):
        if index:
            time.sleep(DELAY_BETWEEN_DOCUMENTS_SECONDS)
        fields = _fetch_document(url, file_name, file_type, tender_dir / str(doc_id), attempts)
        doc = db.get(TenderDocument, doc_id)
        if doc is None:
            continue  # документ удалили, пока он скачивался
        _apply(doc, fields)
        _release(db)
        if fields["parse_status"] == ParseStatus.ERROR.value:
            errors += 1
    return errors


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


def _pending(doc: TenderDocument) -> bool:
    """Файл сейчас скачивает другой запрос (строка есть, итога ещё нет)."""

    return doc.parse_status == ParseStatus.PENDING.value and not doc.storage_path and not _stale(doc)


def _stale(doc: TenderDocument) -> bool:
    created = doc.created_at
    return created is not None and datetime.now(timezone.utc) - created > PENDING_STALE


def wait_for_downloads(
    db: Session, tender_id: uuid.UUID, timeout: float = PENDING_WAIT_SECONDS
) -> list[TenderDocument]:
    """Ждёт файлы, которые скачивает другой запрос (раздел 198): разбор не должен идти по
    комплекту, у которого половина файлов ещё «скачивается». Между проверками соединение
    отдаётся в пул. Не дождались — возвращает как есть."""

    deadline = time.monotonic() + timeout
    while True:
        documents = list(
            db.scalars(
                select(TenderDocument)
                .where(TenderDocument.tender_id == tender_id)
                .order_by(TenderDocument.created_at)
                .execution_options(populate_existing=True)
            )
        )
        _release(db)
        if not any(_pending(doc) for doc in documents) or time.monotonic() >= deadline:
            return documents
        time.sleep(PENDING_POLL_SECONDS)


def sync_tender_documents_with_status(
    db: Session, tender: Tender, *, wait: bool = False, defer=None
) -> tuple[list[TenderDocument], str | None]:
    """То же, что `sync_tender_documents`, но вторым значением — почему перечня документов
    нет, если его не удалось получить с площадки (или из ЕИС как запасного источника).

    Пустой список без причины и пустой список из-за сброшенного соединения выглядят
    одинаково, а означают разное: в первом случае документов у закупки нет, во втором они
    есть, но zakupki.gov.ru не ответил (так бывает с иностранных адресов, из-под VPN).
    Анализ документов обязан различать эти случаи в отчёте — иначе человек читает
    «требований не найдено» и идёт искать в закупке ТЗ, которого система не видела.

    `defer` (эндпоинт карточки — `BackgroundTasks.add_task`): файлы скачиваются после ответа, а
    карточка сразу получает строки «скачивается» (раздел 198)."""

    existing = list_tender_documents(db, tender.id)
    existing = _drop_login_stubs(db, existing)
    if existing:
        # `wait` — разбор и выгрузки: им нужен готовый комплект. Карточка не ждёт: файлы
        # «скачиваются» и показываются, когда готовы (раздел 198).
        if wait and any(_pending(doc) for doc in existing):
            return wait_for_downloads(db, tender.id), None
        return existing, None

    # Перечень файлов — запросы к площадке и ЕИС, до минуты с повторами: его запрашивает один
    # запрос, без открытой транзакции (раздел 198). Связь с площадкой загружается до коммита.
    _ = tender.source
    if not _claim_listing(db, tender):
        return _wait_for_listing(db, tender.id, wait=wait)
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

    claimed, taken = _claim_documents(db, tender, doc_refs, set())
    if defer is not None and claimed:
        # Карточка не ждёт скачивания (раньше человек смотрел на заглушку до десяти минут, если
        # ссылка площадки не отвечала): строки «скачивается» — сразу, файлы — после ответа.
        defer(finish_download_in_background, tender.id, claimed, taken)
        return [doc for doc_id in _ids(claimed, taken) if (doc := db.get(TenderDocument, doc_id))], None
    results, _ = _finish_download(db, tender, claimed, taken)
    return results, None


def _ids(claimed: list[tuple], taken: list[uuid.UUID]) -> list[uuid.UUID]:
    return [item[0] for item in claimed] + list(taken)


def _finish_download(
    db: Session, tender: Tender, claimed: list[tuple], taken: list[uuid.UUID]
) -> tuple[list[TenderDocument], int]:
    """Скачивает занятые первым открытием файлы, при закрытых входом — берёт комплект из ЕИС,
    отмечает сверку и пишет журнал."""

    tender_dir = get_storage_root() / str(tender.id)
    tender_dir.mkdir(parents=True, exist_ok=True)
    errors = _download_claimed(db, tender_dir, claimed)
    results = [doc for doc_id in _ids(claimed, taken) if (doc := db.get(TenderDocument, doc_id))]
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
    return results, errors


def finish_download_in_background(
    tender_id: uuid.UUID, claimed: list[tuple], taken: list[uuid.UUID]
) -> None:
    """Скачивание после ответа на открытие карточки (раздел 198): карточка уже показала файлы
    «скачивается» и перечитывает список, пока они не будут готовы."""

    from app.db.session import SessionLocal

    with SessionLocal() as db:
        tender = db.get(Tender, tender_id)
        if tender is None:
            return
        try:
            _finish_download(db, tender, claimed, taken)
        except Exception as exc:  # noqa: BLE001 - фоновое скачивание не должно шуметь
            db.rollback()
            # Строки останутся «скачивается»; через `PENDING_STALE` их докачает сверка.
            logger.warning(f"Скачивание документов закупки {tender_id} не удалось: {exc}")


def _claim_listing(db: Session, tender: Tender) -> bool:
    """Занимает запрос перечня файлов закупки (раздел 198) одним условным запросом: можно, если
    никто не запрашивает или отметка устарела (`LIST_LEASE`)."""

    now = datetime.now(timezone.utc)
    statement = (
        pg_insert(TenderDocumentCheck)
        .values(tender_id=tender.id, checked_at=now, listing_since=now)
        .on_conflict_do_update(
            index_elements=[TenderDocumentCheck.tender_id],
            # `checked_at` — тоже: сверка (раздел 194) не должна тут же запросить перечень второй раз.
            set_={"listing_since": now, "checked_at": now},
            where=sa_or(
                TenderDocumentCheck.listing_since.is_(None),
                TenderDocumentCheck.listing_since < now - LIST_LEASE,
            ),
        )
        .returning(TenderDocumentCheck.tender_id)
    )
    claimed = db.execute(statement).first() is not None
    _release(db)
    return claimed


def _wait_for_listing(
    db: Session, tender_id: uuid.UUID, *, wait: bool, timeout: float | None = None
) -> tuple[list[TenderDocument], str | None]:
    """Перечень файлов этой закупки запрашивает другой запрос — ждём его итога, не обращаясь к
    площадке сами. Соединение между проверками отдаётся в пул."""

    deadline = time.monotonic() + (LIST_WAIT_SECONDS if timeout is None else timeout)
    while True:
        documents = list(
            db.scalars(
                select(TenderDocument)
                .where(TenderDocument.tender_id == tender_id)
                .order_by(TenderDocument.created_at)
                .execution_options(populate_existing=True)
            )
        )
        check = db.scalar(
            select(TenderDocumentCheck)
            .where(TenderDocumentCheck.tender_id == tender_id)
            .execution_options(populate_existing=True)
        )
        _release(db)
        if documents:
            return (wait_for_downloads(db, tender_id) if wait else documents), None
        if check is None or check.listing_since is None:
            return [], check.error if check is not None else None
        if time.monotonic() >= deadline:
            return [], LIST_IN_PROGRESS
        time.sleep(LIST_POLL_SECONDS)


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
    known = {doc.source_url for doc in documents}
    _release(db)
    try:
        refs = fetch_eis_documents(number)
    except Exception as exc:  # noqa: BLE001 - остаются файлы площадки с их причиной
        logger.warning(f"Файлы закупки {number} закрыты на площадке, а из ЕИС не получены: {exc}")
        return []
    added, _ = _store_new_documents(db, tender, refs, known)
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
    число тех из них, что не скачались или не разобрались.

    Сначала строки документов «скачивается» вставляются и коммитятся — короткой транзакцией,
    потом файлы качаются без транзакции (раздел 198). Другой запрос за той же закупкой (вторая
    вкладка, второй человек, разбор) видит эти строки сразу и не ждёт блокировку; файл качает
    только тот, кто вставил его строку."""

    claimed, taken = _claim_documents(db, tender, doc_refs, known_urls)
    tender_dir = get_storage_root() / str(tender.id)
    tender_dir.mkdir(parents=True, exist_ok=True)
    errors = _download_claimed(db, tender_dir, claimed)
    return [doc for doc_id in _ids(claimed, taken) if (doc := db.get(TenderDocument, doc_id))], errors


def _claim_documents(
    db: Session, tender: Tender, doc_refs: list[DocumentRef], known_urls: set[str]
) -> tuple[list[tuple], list[uuid.UUID]]:
    """Вставляет строки «скачивается» для новых файлов и коммитит их. Возвращает занятые этим
    запросом (id, ссылка, имя, тип) и id строк, которые успел вставить соседний запрос."""

    claimed: list[tuple] = []
    taken: list[uuid.UUID] = []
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
            # Класс от источника (файл протокола в открытых данных ЕИС, раздел 199) точнее имени.
            document_class=ref.document_class or classify_document(ref.file_name),
            parse_status=ParseStatus.PENDING.value,
        )
        try:
            # Savepoint: строку с этой ссылкой мог успеть вставить соседний запрос — конфликт
            # уникального ключа портит только эту вставку, а не всю транзакцию.
            with db.begin_nested():
                db.add(doc)
                db.flush()
        except IntegrityError:
            existing_id = db.scalar(
                select(TenderDocument.id).where(
                    TenderDocument.tender_id == tender.id, TenderDocument.source_url == ref.url
                )
            )
            if existing_id and ref.url not in known_urls:
                taken.append(existing_id)
            continue
        claimed.append((doc.id, ref.url, ref.file_name, doc.file_type))
    _release(db)
    return claimed, taken


def _claim_refresh(db: Session, tender: Tender, *, force: bool) -> bool:
    """Занимает сверку комплекта закупки (раздел 198): отметка времени сверки ставится до
    обращения к площадке, одним условным запросом. Открытия карточки подряд, фоновая сверка и
    разбор больше не сверяют одну закупку одновременно — второй видит отметку и выходит."""

    now = datetime.now(timezone.utc)
    window = FORCED_REFRESH_LEASE if force else RECHECK_INTERVAL
    statement = (
        pg_insert(TenderDocumentCheck)
        .values(tender_id=tender.id, checked_at=now)
        .on_conflict_do_update(
            index_elements=[TenderDocumentCheck.tender_id],
            set_={"checked_at": now},
            where=TenderDocumentCheck.checked_at < now - window,
        )
        .returning(TenderDocumentCheck.tender_id)
    )
    claimed = db.execute(statement).first() is not None
    _release(db)
    return claimed


def _mark_checked(db: Session, tender: Tender, error: str | None) -> None:
    """Итог сверки. Upsert, а не «прочитать и вставить»: два первых открытия одной закупки
    вставляли строку одновременно, и второе падало на первичном ключе (раздел 198). Снимает
    отметку «перечень запрашивается»."""

    now = datetime.now(timezone.utc)
    error = error[:2000] if error else None
    db.execute(
        pg_insert(TenderDocumentCheck)
        .values(tender_id=tender.id, checked_at=now, error=error, listing_since=None)
        .on_conflict_do_update(
            index_elements=[TenderDocumentCheck.tender_id],
            set_={"checked_at": now, "error": error, "listing_since": None},
        )
    )
    check = db.get(TenderDocumentCheck, tender.id)
    if check is not None:
        db.refresh(check)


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
    if doc.storage_path:
        return False
    if doc.parse_status == ParseStatus.PENDING.value:
        # «Скачивается» дольше `PENDING_STALE` — скачивание оборвалось вместе с процессом.
        return _stale(doc)
    return doc.parse_status == ParseStatus.ERROR.value and (doc.parse_error or "").startswith(
        DOWNLOAD_ERROR_PREFIX
    )


def _adopt_source_classes(documents: list[TenderDocument], refs: list[DocumentRef]) -> int:
    """Класс уже сохранённых файлов — по источнику, если тот его знает (16.12.2026, раздел 199).

    Файлы протоколов 223-ФЗ с именами вроде «0089-КР-26-3_32616122042_итоговый.docx» раньше
    сохранялись как «Прочее» (класс — по имени файла), и разбор итогов (`protocol_results_service`)
    их не читал; «Протокол рассмотрения заявок по проекту контракта» становился договором. Открытые
    данные ЕИС знают, что это файл протокола. Отслеживание смену класса событием не считает: оно
    сравнивает состав файлов по ссылкам. Коммит — у вызывающего (`_store_new_documents`)."""

    hinted = {ref.url: ref.document_class for ref in refs if ref.document_class}
    changed = 0
    for doc in documents:
        klass = hinted.get(doc.source_url)
        if klass and doc.document_class != klass:
            doc.document_class = klass
            changed += 1
    return changed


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
    failed = [(doc.id, doc.source_url, doc.file_name, doc.file_type) for doc in existing if _download_failed(doc)]
    known_urls = {doc.source_url for doc in existing}
    _ = tender.source
    if not _claim_refresh(db, tender, force=force):
        return None  # закупку уже сверяет другой запрос

    tender_dir = get_storage_root() / str(tender.id)
    tender_dir.mkdir(parents=True, exist_ok=True)
    # Одна-две попытки, а не пять: файл уже не скачался однажды, и сверка не должна висеть
    # минутами на одном мёртвом адресе.
    _download_claimed(db, tender_dir, failed, attempts=2)
    retried = len(failed)

    error: str | None = None
    added: list[TenderDocument] = []
    try:
        refs = list_document_refs(tender)
    except Exception as exc:  # noqa: BLE001 - сверка не должна ронять карточку
        error = _failure_text(exc)
        refs = []
    if refs:
        _adopt_source_classes(existing, refs)
        added, _ = _store_new_documents(db, tender, refs, known_urls)
    existing = list_tender_documents(db, tender.id)
    added += _eis_instead_of_gated(db, tender, existing)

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
