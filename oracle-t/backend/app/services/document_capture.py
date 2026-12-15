"""Слепок того, что видит получение документов, — для разбора на стенде (15.12.2026, раздел 194).

Зачем. ЕИС и часть площадок со стенда разработки недоступны (иностранный адрес), а вёрстку карточек и
поведение сайтов нужно видеть как есть, чтобы чинить получение документов по настоящим страницам и
делать из них тесты. Команда запускается на сервере, проходит по выборке закупок всех площадок той же
цепочкой, что и карточка (`document_service.list_document_refs`, ЕИС напрямую, скачивание и разбор
файлов), и записывает каждый HTTP-ответ, который видит код. В базу ничего не пишет.

    cd backend && .venv/bin/python -m app.services.document_capture
    cd backend && .venv/bin/python -m app.services.document_capture 32616702045 0373100078826000188

Без номеров берётся выборка: по каждой площадке закупки с документами, без документов и с ошибками.
Итог — один архив `document_capture_<дата>.tar.gz` в текущем каталоге. Заголовки `Authorization` и
`Cookie` не записываются: токен Тендерплана и сессии площадок в архив не попадают.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tarfile
import tempfile
import time
import traceback
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import text

from app.db.session import SessionLocal
from app.models.tender import Tender

# Пределы: архив должен уйти в мессенджер, а не занять полдиска.
MAX_BODY_BYTES = 3 * 1024 * 1024
MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_FILES_PER_TENDER = 4
MAX_TOTAL_BYTES = 250 * 1024 * 1024
SECRET_HEADERS = {"authorization", "cookie", "set-cookie", "x-api-key"}

# Площадки, документы которых берутся по сети (каталоги производителей и реестры — не закупки).
TENDER_ADAPTERS = (
    "eis", "gosplan", "tenderplan", "roseltorg", "roseltorg_rosseti", "roseltorg_rushydro", "roseltorg_rt",
    "roseltorg_interrao", "sberbank_ast", "lot_online", "etprf", "etpgpb", "fabrikant", "tektorg", "zakazrf",
)


class _Recorder:
    """Записывает каждый ответ `httpx.Client.send` — со всеми перенаправлениями."""

    def __init__(self, directory: Path, budget: list[int], counter: list[int] | None = None) -> None:
        self.directory = directory
        self.budget = budget
        # Счётчик общий у всех шагов одной закупки: свой у каждого шага начинал с 001 и
        # затирал тела ответов прошлых шагов (слепок 15.12.2026 — у «roseltorg» в 001.body
        # оказалась страница ЕИС из следующего шага).
        self.counter = counter if counter is not None else [0]
        self.index: list[dict] = []

    def _headers(self, headers: httpx.Headers) -> dict[str, str]:
        return {k: v for k, v in headers.items() if k.lower() not in SECRET_HEADERS}

    def record(self, request: httpx.Request, response: httpx.Response | None, error: Exception | None,
               elapsed: float, streamed: bool) -> None:
        self.counter[0] += 1
        name = f"{self.counter[0]:03d}"
        entry: dict = {
            "n": name,
            "method": request.method,
            "url": str(request.url),
            "request_headers": self._headers(request.headers),
            "elapsed_s": round(elapsed, 2),
        }
        if error is not None:
            entry["error"] = f"{type(error).__name__}: {error}"
        if response is not None:
            entry["status"] = response.status_code
            entry["final_url"] = str(response.url)
            entry["headers"] = self._headers(response.headers)
            entry["redirects"] = [
                {"url": str(hop.url), "status": hop.status_code, "location": hop.headers.get("location")}
                for hop in response.history
            ]
            if streamed:
                entry["body"] = "поток — тело записано отдельно, если файл скачивался"
            else:
                body = response.content
                entry["body_bytes"] = len(body)
                if body and self.budget[0] > 0:
                    kept = body[:MAX_BODY_BYTES]
                    (self.directory / f"{name}.body").write_bytes(kept)
                    self.budget[0] -= len(kept)
                    entry["body_file"] = f"{name}.body"
                    entry["body_truncated"] = len(body) > MAX_BODY_BYTES
        self.index.append(entry)


@contextmanager
def _recording(recorder: _Recorder):
    original = httpx.Client.send

    def send(self, request, *args, **kwargs):  # type: ignore[no-untyped-def]
        started = time.monotonic()
        streamed = bool(kwargs.get("stream"))
        try:
            response = original(self, request, *args, **kwargs)
        except Exception as exc:
            recorder.record(request, None, exc, time.monotonic() - started, streamed)
            raise
        if not streamed:
            response.read()
        recorder.record(request, response, None, time.monotonic() - started, streamed)
        return response

    httpx.Client.send = send  # type: ignore[method-assign]
    try:
        yield
    finally:
        httpx.Client.send = original  # type: ignore[method-assign]


def _sample(db, per_source: int) -> list[Tender]:
    """По каждой площадке: свежие закупки с документами, с ошибкой получения/скачивания и без документов."""

    rows = db.execute(text("""
        WITH failed AS (
            SELECT DISTINCT substr(action, length('sync_documents:') + 1) AS external_id
            FROM logs WHERE action LIKE 'sync_documents:%' AND result = 'error'
        ), docs AS (
            SELECT tender_id, bool_or(parse_status = 'error') AS doc_error FROM tender_documents GROUP BY tender_id
        ), t AS (
            SELECT t.id, s.adapter_key, t.publish_date, t.created_at,
                   docs.tender_id IS NOT NULL AS has_docs,
                   coalesce(docs.doc_error, false) AS doc_error,
                   (c.error IS NOT NULL OR f.external_id IS NOT NULL) AS list_error
            FROM tenders t JOIN sources s ON s.id = t.source_id
            LEFT JOIN docs ON docs.tender_id = t.id
            LEFT JOIN tender_document_checks c ON c.tender_id = t.id
            LEFT JOIN failed f ON f.external_id = t.external_id AND docs.tender_id IS NULL
            WHERE s.adapter_key = ANY(:adapters) AND t.analysis_tender_id IS NULL
              AND t.created_at > now() - interval '120 days'
        ), ranked AS (
            SELECT id, adapter_key,
                   CASE WHEN list_error THEN 'list_error' WHEN doc_error THEN 'doc_error'
                        WHEN has_docs THEN 'ok' ELSE 'never' END AS kind,
                   row_number() OVER (
                       PARTITION BY adapter_key,
                           CASE WHEN list_error THEN 'list_error' WHEN doc_error THEN 'doc_error'
                                WHEN has_docs THEN 'ok' ELSE 'never' END
                       ORDER BY publish_date DESC NULLS LAST, created_at DESC) AS rn
            FROM t
        )
        SELECT id FROM ranked WHERE rn <= :per_kind ORDER BY adapter_key, kind, rn
    """), {"adapters": list(TENDER_ADAPTERS), "per_kind": max(1, per_source // 2)}).scalars().all()
    return [db.get(Tender, row) for row in rows]


def _db_stats(db) -> dict:
    """Сводка ошибок документов по площадкам — что и где ломается чаще всего."""

    def query(sql: str) -> list[dict]:
        return [dict(row._mapping) for row in db.execute(text(sql))]

    return {
        "documents_by_source_status": query("""
            SELECT s.key AS source, d.parse_status, coalesce(d.file_type, '?') AS file_type,
                   (d.extracted_text IS NOT NULL AND d.extracted_text <> '') AS has_text, count(*) AS n
            FROM tender_documents d JOIN tenders t ON t.id = d.tender_id JOIN sources s ON s.id = t.source_id
            GROUP BY 1, 2, 3, 4 ORDER BY 1, 5 DESC"""),
        "document_errors": query("""
            SELECT s.key AS source, left(regexp_replace(d.parse_error, '[0-9a-f]{8,}', '…', 'g'), 160) AS error,
                   count(*) AS n
            FROM tender_documents d JOIN tenders t ON t.id = d.tender_id JOIN sources s ON s.id = t.source_id
            WHERE d.parse_status = 'error' GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 80"""),
        "list_errors_logs": query("""
            SELECT left(details, 200) AS details, count(*) AS n, max(timestamp) AS last
            FROM logs WHERE action LIKE 'sync_documents:%' AND result = 'error'
            GROUP BY 1 ORDER BY 2 DESC LIMIT 60"""),
        "list_errors_checks": query("""
            SELECT s.key AS source, left(c.error, 200) AS error, count(*) AS n
            FROM tender_document_checks c JOIN tenders t ON t.id = c.tender_id JOIN sources s ON s.id = t.source_id
            WHERE c.error IS NOT NULL GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 60"""),
        "opened_without_documents": query("""
            WITH opened AS (
                SELECT DISTINCT substr(action, length('sync_documents:') + 1) AS external_id
                FROM logs WHERE action LIKE 'sync_documents:%'
            )
            SELECT s.key AS source, count(*) AS n
            FROM tenders t JOIN sources s ON s.id = t.source_id JOIN opened o ON o.external_id = t.external_id
            WHERE NOT EXISTS (SELECT 1 FROM tender_documents d WHERE d.tender_id = t.id)
            GROUP BY 1 ORDER BY 2 DESC"""),
    }


def _tools() -> dict:
    return {tool: shutil.which(tool) for tool in ("bsdtar", "7z", "7zz", "unrar", "unar", "tesseract")}


def _capture_tender(db, tender: Tender | None, number: str, directory: Path, budget: list[int]) -> dict:
    from app.adapters.eis import EisAdapter, normalize_number
    from app.adapters.eis_documents import normalize_eis_number
    from app.services import document_service, tender_twins
    from app.services.document_extraction import extract_text, sniff_extension

    directory.mkdir(parents=True, exist_ok=True)
    summary: dict = {"number": number, "steps": []}
    if tender is not None:
        subject = tender_twins.subject(db, tender)
        summary.update({
            "source": subject.source.key if subject.source else None,
            "adapter": subject.source.adapter_key if subject.source else None,
            "external_id": subject.external_id,
            "registry_number": subject.registry_number,
            "source_url": subject.source_url,
            "procurement_method": subject.procurement_method,
            "status": subject.status,
            "stored_documents": [
                {"file_name": d.file_name, "file_type": d.file_type, "url": d.source_url, "status": d.parse_status,
                 "text_chars": len(d.extracted_text or ""), "error": d.parse_error}
                for d in document_service.list_tender_documents(db, subject.id)
            ],
        })
    else:
        subject = None

    counter = [0]

    def step(name: str, action):  # type: ignore[no-untyped-def]
        recorder = _Recorder(directory, budget, counter)
        started = time.monotonic()
        result: dict = {"step": name}
        with _recording(recorder):
            try:
                value = action()
                result["result"] = value
            except Exception as exc:  # noqa: BLE001 - записываем и идём дальше
                result["error"] = f"{type(exc).__name__}: {exc}"
                result["traceback"] = traceback.format_exc(limit=8)
        result["seconds"] = round(time.monotonic() - started, 1)
        result["http"] = recorder.index
        summary["steps"].append(result)
        return result.get("result")

    refs = []
    if subject is not None:
        found = step("list_document_refs", lambda: [
            {"file_name": r.file_name, "url": r.url} for r in document_service.list_document_refs(subject)
        ])
        refs = found or []

    eis_number = normalize_eis_number(number) or (
        normalize_eis_number(subject.external_id) or normalize_eis_number(subject.registry_number) if subject else None
    )
    if eis_number:
        from app.adapters.eis_file_list import gosplan_refs

        step("gosplan_refs", lambda: [
            {"file_name": r.file_name, "url": r.url} for r in (gosplan_refs(normalize_number(eis_number)) or [])
        ])
        step("eis_search", lambda: EisAdapter().get_tender_details(normalize_number(eis_number)).source_url)
        eis_refs = step("eis_download_documents", lambda: [
            {"file_name": r.file_name, "url": r.url}
            for r in EisAdapter().download_documents(eis_number, subject.source_url if subject else None)
        ])
        if not refs:
            refs = eis_refs or []

    files_dir = directory / "files"
    for ref in refs[:MAX_FILES_PER_TENDER]:
        def fetch(ref=ref):  # type: ignore[no-untyped-def]
            content = document_service._download_bytes(ref["url"], attempts=2)  # noqa: SLF001
            extension = document_service._guess_extension(ref["file_name"], ref["url"]) or sniff_extension(content)  # noqa: SLF001
            info: dict = {"file_name": ref["file_name"], "bytes": len(content), "extension": extension,
                          "sniffed": sniff_extension(content), "html_stub": document_service.is_html_stub(content, extension)}
            if len(content) <= MAX_FILE_BYTES and budget[0] > len(content):
                files_dir.mkdir(exist_ok=True)
                saved = files_dir / f"{len(list(files_dir.iterdir())) + 1:02d}{extension or ''}"
                saved.write_bytes(content)
                budget[0] -= len(content)
                info["saved_as"] = str(saved.relative_to(directory))
            try:
                extracted = extract_text(extension, content)
                info["text_chars"] = len(extracted or "")
                info["text_head"] = (extracted or "")[:1500]
            except Exception as exc:  # noqa: BLE001
                info["extract_error"] = f"{type(exc).__name__}: {exc}"
            return info

        step(f"file:{ref['file_name']}", fetch)

    (directory / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("numbers", nargs="*", help="номера закупок; без них — выборка по площадкам")
    parser.add_argument("--per-source", type=int, default=6, help="закупок на площадку в выборке (по умолчанию 6)")
    parser.add_argument("--out", default=".", help="каталог для архива")
    args = parser.parse_args()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    work = Path(tempfile.mkdtemp(prefix="document_capture_"))
    root = work / f"document_capture_{stamp}"
    root.mkdir()
    budget = [MAX_TOTAL_BYTES]

    with SessionLocal() as db:
        meta = {"started": datetime.now(timezone.utc).isoformat(), "tools": _tools(), "numbers": args.numbers}
        (root / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
        print("Сводка ошибок из базы…", flush=True)
        try:
            (root / "db_stats.json").write_text(json.dumps(_db_stats(db), ensure_ascii=False, indent=2, default=str))
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            (root / "db_stats.json").write_text(json.dumps({"error": str(exc)}, ensure_ascii=False))

        targets: list[tuple[Tender | None, str]] = []
        numbers = args.numbers or ["32616702045"]
        for number in numbers:
            found = db.execute(
                text("SELECT id FROM tenders WHERE external_id = :n OR registry_number = :n ORDER BY created_at LIMIT 1"),
                {"n": number},
            ).scalar()
            targets.append((db.get(Tender, found) if found else None, number))
        if not args.numbers:
            known = {t.id for t, _ in targets if t is not None}
            targets += [(t, t.registry_number or t.external_id) for t in _sample(db, args.per_source) if t.id not in known]

        for position, (tender, number) in enumerate(targets, 1):
            label = f"{tender.source.key if tender is not None and tender.source else 'без записи'} {number}"
            print(f"[{position}/{len(targets)}] {label}", flush=True)
            safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in f"{position:03d}_{label}")
            try:
                summary = _capture_tender(db, tender, number, root / safe, budget)
                errors = [s["step"] for s in summary["steps"] if "error" in s]
                print(f"    шагов {len(summary['steps'])}, с ошибкой: {', '.join(errors) or 'нет'}", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"    ! {exc}", flush=True)
            db.rollback()  # только чтение: ничего из прохода не сохраняется
            if budget[0] <= 0:
                print("Достигнут предел размера архива — остальные закупки пропущены", flush=True)
                break

    archive = Path(args.out).resolve() / f"{root.name}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(root, arcname=root.name)
    shutil.rmtree(work, ignore_errors=True)
    print(f"\nГотово: {archive} ({archive.stat().st_size // 1024} КБ)", flush=True)


if __name__ == "__main__":
    main()
