"""Проверка документов одной закупки по шагам — только чтение (15.12.2026, раздел 194).

Зачем. У закупки 32616702045 (Тендерплан → ЕИС) вкладка «Документы» была пуста, хотя в ЕИС лежит
архив документации, а со стенда разработки ЕИС недоступна (с иностранных адресов zakupki.gov.ru
не отвечает). Где именно теряется документ — карточка ЕИС не та, вкладки нет, ссылки не узнаны,
файл не скачался, архив нечем распаковать, — видно только на сервере. Команда проходит ту же
цепочку, что и карточка закупки, и печатает каждый шаг; в базу ничего не пишет.

    cd backend && .venv/bin/python -m app.services.document_doctor 32616702045
"""

from __future__ import annotations

import shutil
import sys

from sqlalchemy import or_, select

from app.db.session import SessionLocal
from app.models.tender import Tender
from app.services import document_service, tender_twins
from app.services.document_extraction import extract_text, sniff_extension

MAX_FILES = 10


def _print(text: str = "") -> None:
    print(text, flush=True)


def _tools() -> None:
    found = {tool: shutil.which(tool) for tool in ("bsdtar", "7z", "7zz", "unrar", "unar", "tesseract")}
    _print("Программы разбора: " + ", ".join(f"{tool} — {'есть' if path else 'нет'}" for tool, path in found.items()))
    if not any(found[tool] for tool in ("bsdtar", "7z", "7zz", "unrar", "unar")):
        _print("  ! RAR-архивы не распакуются: sudo apt install libarchive-tools")


def _eis_steps(number: str, source_url: str | None) -> None:
    from app.adapters.eis import EisAdapter, documents_tab_url, normalize_number, parse_document_links
    from app.adapters.http_utils import fetch_with_retry

    from app.adapters.eis_file_list import FileListSkipped, mirror_sources

    adapter = EisAdapter()
    number = normalize_number(number)
    # Источники перечня по очереди, как в `EisAdapter.download_documents` (раздел 195).
    for name, fetch in mirror_sources():
        _print(f"{name}, номер {number}:")
        try:
            refs = fetch(number)
        except FileListSkipped as exc:
            _print(f"  пропущен: {exc}")
            continue
        except Exception as exc:  # noqa: BLE001 - печатаем и идём дальше
            _print(f"  ! {type(exc).__name__}: {exc}")
            continue
        if refs is None:
            _print("  закупки не знает")
            continue
        _print(f"  файлов: {len(refs)}")
        for ref in refs:
            _print(f"    {ref.file_name} — {ref.url}")
    _print(f"Сайт ЕИС, номер {number}:")
    try:
        with adapter._client() as client:  # noqa: SLF001 - диагностика той же цепочки
            card = adapter._open_notice(client, number, source_url)  # noqa: SLF001
            _print(f"  карточка: {card.url}")
            documents_url = documents_tab_url(card.text, str(card.url))
            _print(f"  вкладка «Документы»: {documents_url}")
            if documents_url is None:
                return
            page = fetch_with_retry(client, "GET", documents_url)
            _print(f"  страница документов: HTTP {page.status_code}, {len(page.text)} символов")
            refs = parse_document_links(page.text)
            _print(f"  файлов на странице: {len(refs)}")
            for ref in refs:
                _print(f"    {ref.file_name} — {ref.url}")
    except Exception as exc:  # noqa: BLE001 - печатаем и идём дальше
        _print(f"  ! {type(exc).__name__}: {exc}")


def diagnose(number: str) -> None:
    _tools()
    with SessionLocal() as db:
        tenders = list(
            db.scalars(
                select(Tender).where(or_(Tender.external_id == number, Tender.registry_number == number))
            )
        )
        if not tenders:
            _print(f"Закупки {number} в базе нет — проверяю только ЕИС.")
            _eis_steps(number, None)
            return

        for tender in tenders:
            _print(f"Запись: {tender.source.key if tender.source else '—'} / {tender.external_id} ({tender.id})")
        subject = tender_twins.subject(db, tenders[0])
        _print(f"Разбор хранится у: {subject.source.key if subject.source else '—'} / {subject.external_id}")
        _print(f"Адрес: {subject.source_url}")

        documents = document_service.list_tender_documents(db, subject.id)
        check = document_service.last_check(db, subject)
        _print(f"Сохранено документов: {len(documents)}"
               + (f"; последняя сверка {check.checked_at:%d.%m.%Y %H:%M}, {check.error or 'без ошибок'}" if check else ""))
        for doc in documents:
            _print(
                f"  {doc.file_name} [{doc.file_type}] {doc.parse_status}, текста {len(doc.extracted_text or '')}"
                + (f" — {doc.parse_error}" if doc.parse_error else "")
            )

        _print()
        if subject.source and subject.source.adapter_key:
            _print(f"Перечень файлов через адаптер «{subject.source.adapter_key}» (+ запасной путь через ЕИС):")
        try:
            refs = document_service.list_document_refs(subject)
            _print(f"  файлов: {len(refs)}")
        except Exception as exc:  # noqa: BLE001
            refs = []
            _print(f"  ! {document_service._failure_text(exc)}")  # noqa: SLF001

        from app.adapters.eis_documents import normalize_eis_number

        eis_number = normalize_eis_number(subject.external_id) or normalize_eis_number(subject.registry_number)
        if eis_number:
            _print()
            _eis_steps(eis_number, subject.source_url)

        for ref in refs[:MAX_FILES]:
            _print()
            _print(f"Файл «{ref.file_name}»: {ref.url}")
            try:
                content = document_service._download_bytes(ref.url, attempts=2)  # noqa: SLF001
            except Exception as exc:  # noqa: BLE001
                _print(f"  ! не скачан: {exc}")
                continue
            extension = document_service._guess_extension(ref.file_name, ref.url) or sniff_extension(content)  # noqa: SLF001
            _print(f"  скачано {len(content)} байт, тип {extension}, по содержимому {sniff_extension(content)}")
            if document_service.is_html_stub(content, extension):
                _print("  ! вместо файла пришла веб-страница")
                continue
            try:
                text = extract_text(extension, content)
                _print(f"  текста {len(text or '')} символов" + (f": {text[:200]!r}" if text else ""))
            except Exception as exc:  # noqa: BLE001
                _print(f"  ! текст не извлечён: {exc}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        _print("Использование: python -m app.services.document_doctor <номер закупки>")
        sys.exit(2)
    diagnose(sys.argv[1].strip())
