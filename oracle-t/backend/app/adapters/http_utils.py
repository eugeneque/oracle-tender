"""Общий HTTP-хелпер для адаптеров источников: повторные попытки с экспоненциальной
задержкой при ошибке загрузки (раздел 5.1, 5.9 ТЗ: "по умолчанию 3 попытки с экспоненциальной
задержкой"). Один источник ошибки не должен использовать свою собственную логику ретраев —
иначе поведение будет расходиться между адаптерами без причины."""

from __future__ import annotations

import ssl
import time
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

import httpx
from loguru import logger

from app.core.config import get_settings
from app.db.network_gate import before_network

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (compatible; SovaScannerBot/1.0; +tender collection for Sova Scanner)"
)

# ГИСП (28.10.2026): на запрос с ботовым User-Agent (наш, curl) сразу отвечает 403, на
# браузерный — 307 на тот же адрес с cookie `spid`/`spsc`, повтор с ними отдаёт JSON грида.
# Проверено с сервера: без браузерного User-Agent реестр недоступен вовсе. Только для
# перечисленных доменов — остальным площадкам представляемся своим именем.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)
_BROWSER_UA_HOSTS = ("gisp.gov.ru",)


def user_agent_for(url: str) -> str:
    """User-Agent для запроса к URL: браузерный для доменов из `_BROWSER_UA_HOSTS`, иначе свой."""

    host = urlparse(url).hostname or ""
    if any(host == h or host.endswith(f".{h}") for h in _BROWSER_UA_HOSTS):
        return BROWSER_USER_AGENT
    return DEFAULT_USER_AGENT

_CERTS_DIR = Path(__file__).resolve().parent.parent / "certs"

# Бандл Russian Trusted CA (Минцифры России): сертификаты *.zakupki.gov.ru и *.etp.gpb.ru
# подписаны государственным Sub CA, самоподписанный корень которого нет смысла добавлять в
# системный список — доверяем ему только явно для этих доменов, заменяя весь список CA целиком
# (`verify=<путь к бандлу>`), не отключая проверку.
RUSSIAN_CA_BUNDLE = _CERTS_DIR / "russian_trusted_ca.pem"
# `etp.gpb.ru` — торговая часть ЭТП ГПБ, откуда отдаются файлы документации (сам портал
# `etpgpb.ru` живёт на обычном международном сертификате, а вот файловый хост — на
# государственном). Без этого исключения скачивание документов ЭТП ГПБ, крупнейшего нашего
# источника, падало с "self-signed certificate in certificate chain".
_RUSSIAN_CA_HOSTS = ("zakupki.gov.ru", "etp.gpb.ru")

# etprf.ru — другой случай: сервер не досылает промежуточный сертификат
# "GlobalSign GCC R6 AlphaSSL CA 2025" (частая ошибка конфигурации веб-сервера), из-за чего
# цепочка не строится, хотя корневой GlobalSign R6 давно в любом системном списке. Сам
# промежуточный сертификат — из поля Authority Information Access листового сертификата
# (http://secure.globalsign.com/cacert/gsgccr6alphasslca2025.crt), официальный публичный CA,
# просто добавляем недостающее звено к системному списку, а не заменяем его целиком.
_MISSING_INTERMEDIATE_HOSTS: dict[str, Path] = {
    "etprf.ru": _CERTS_DIR / "globalsign_gcc_r6_alphassl_2025.pem",
}


@lru_cache(maxsize=8)
def _context_with_extra_ca(extra_cert_path: Path) -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=str(extra_cert_path))
    return context


# Хосты, сервер которых не присылает промежуточный сертификат, а какой именно — заранее не
# известно (15.12.2026, раздел 195): у etp.zakazrf.ru получение документов 1644 раза упало с
# «unable to get local issuer certificate», у файлов etpgaz.gazprombank.ru — то же. Недостающее
# звено берётся так же, как его берёт браузер: по ссылке «CA Issuers» (Authority Information
# Access) из сертификата самого сервера. Проверка цепочки при этом полная: доверенными остаются
# только системный список CA и государственный корень Минцифры (если сайт подписан им).
_FETCH_ISSUER_HOSTS = ("zakazrf.ru", "gazprombank.ru")


def _host_in(host: str, hosts) -> bool:
    return any(host == h or host.endswith(f".{h}") for h in hosts)


def _aia_issuer_urls(der: bytes) -> list[str]:
    from cryptography import x509
    from cryptography.x509.oid import AuthorityInformationAccessOID, ExtensionOID

    try:
        cert = x509.load_der_x509_certificate(der)
        access = cert.extensions.get_extension_for_oid(ExtensionOID.AUTHORITY_INFORMATION_ACCESS).value
    except Exception:  # noqa: BLE001 - нет расширения или сертификат не читается
        return []
    return [
        str(item.access_location.value)
        for item in access
        if item.access_method == AuthorityInformationAccessOID.CA_ISSUERS
        and str(item.access_location.value).lower().startswith("http")
    ]


def _issuer_pems(leaf_der: bytes, depth: int = 3) -> list[str]:
    """Промежуточные сертификаты по цепочке ссылок «CA Issuers», начиная с сертификата сервера."""

    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding

    pems: list[str] = []
    der = leaf_der
    for _ in range(depth):
        urls = _aia_issuer_urls(der)
        if not urls:
            break
        try:
            response = httpx.get(
                urls[0], timeout=15.0, follow_redirects=True, headers={"User-Agent": DEFAULT_USER_AGENT}
            )
            response.raise_for_status()
            body = response.content
            cert = (
                x509.load_pem_x509_certificate(body) if body.lstrip().startswith(b"-----BEGIN")
                else x509.load_der_x509_certificate(body)
            )
        except Exception as exc:  # noqa: BLE001 - без звена проверка просто не пройдёт, как раньше
            logger.warning(f"Промежуточный сертификат по ссылке {urls[0]} не получен: {exc}")
            break
        pems.append(cert.public_bytes(Encoding.PEM).decode())
        if cert.issuer == cert.subject:
            break
        der = cert.public_bytes(Encoding.DER)
    return pems


def _server_certificate(host: str, port: int = 443) -> bytes:
    """Сертификат сервера — только чтобы прочитать из него ссылку на издателя; доверие к нему
    решает обычная проверка цепочки при самом запросе."""

    import socket

    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=15.0) as sock:
        with context.wrap_socket(sock, server_hostname=host) as tls:
            return tls.getpeercert(binary_form=True) or b""


_ISSUER_CONTEXTS: dict[tuple[str, int], ssl.SSLContext] = {}


def _context_with_issuers(host: str, port: int = 443) -> ssl.SSLContext:
    """Системный список CA + государственный корень + промежуточные звенья сервера по AIA.
    Запоминается на процесс (звено меняется вместе с сертификатом сервера — раз в год), но
    только если сервер ответил: недоступный в эту минуту сайт не должен остаться без звена до
    перезапуска."""

    cached = _ISSUER_CONTEXTS.get((host, port))
    if cached is not None:
        return cached
    context = ssl.create_default_context()
    if RUSSIAN_CA_BUNDLE.exists():
        context.load_verify_locations(cafile=str(RUSSIAN_CA_BUNDLE))
    try:
        leaf = _server_certificate(host, port)
    except Exception as exc:  # noqa: BLE001 - сервер недоступен — ошибку покажет сам запрос
        logger.warning(f"Сертификат {host} не прочитан для поиска промежуточного: {exc}")
        return context
    pems = _issuer_pems(leaf)
    if pems:
        context.load_verify_locations(cadata="\n".join(pems))
    _ISSUER_CONTEXTS[(host, port)] = context
    return context


def resolve_verify(url: str) -> str | bool | ssl.SSLContext:
    """Какой набор доверенных CA использовать для запроса к данному URL — по умолчанию
    стандартный системный список (`True`), для отдельных проблемных доменов — точечное
    исключение (см. константы выше)."""

    host = urlparse(url).hostname or ""

    if any(host == h or host.endswith(f".{h}") for h in _RUSSIAN_CA_HOSTS):
        if RUSSIAN_CA_BUNDLE.exists():
            return str(RUSSIAN_CA_BUNDLE)
        logger.warning(
            f"Бандл Russian Trusted CA не найден по пути {RUSSIAN_CA_BUNDLE} — используется "
            f"системный список доверенных CA (запрос к {host} может не пройти)."
        )
        return True

    if _host_in(host, _FETCH_ISSUER_HOSTS):
        return _context_with_issuers(host)

    for suffix, cert_path in _MISSING_INTERMEDIATE_HOSTS.items():
        if host == suffix or host.endswith(f".{suffix}"):
            if cert_path.exists():
                return _context_with_extra_ca(cert_path)
            logger.warning(
                f"Дополнительный сертификат не найден по пути {cert_path} — используется "
                f"системный список доверенных CA (запрос к {host} может не пройти)."
            )
            return True

    return True


class BrowserCheckError(RuntimeError):
    """Сайт вместо страницы отдал «Проверку браузера» — Anubis: JavaScript решает задачу на
    вычисление, и только потом сайт пускает к странице (ЕИС — с 11.12.2026, раздел 195).

    Ответ при этом 200, и раньше такая страница разбиралась как обычная: «закупка не найдена
    в выдаче ЕИС», «карточка не та», «документов нет». Проверку мы не обходим — это защита
    сайта от автоматических посетителей; вызывающий код идёт к другому источнику тех же
    данных, а человеку показывается настоящая причина."""


_BROWSER_CHECK_MARKERS = (b'id="anubis_challenge"', b"/.within.website/x/cmd/anubis/")


def is_browser_check(response: httpx.Response) -> bool:
    if "html" not in (response.headers.get("content-type") or "").lower():
        return False
    head = response.content[:65536]
    return any(marker in head for marker in _BROWSER_CHECK_MARKERS)


def browser_check_text(url: str) -> str:
    host = urlparse(str(url)).hostname or str(url)
    return (
        f"{host} закрыл страницу проверкой браузера (Anubis): программе страница недоступна, "
        f"данные берутся из других источников"
    )


# Пауза перед повтором после HTTP 429, если сайт не назвал свою (Retry-After), и её потолок.
TOO_MANY_REQUESTS_PAUSE = 10.0
MAX_RETRY_AFTER_SECONDS = 60.0


def _retry_after_seconds(response: httpx.Response) -> float | None:
    value = (response.headers.get("Retry-After") or "").strip()
    if not value.isdigit():
        return None
    return min(float(value), MAX_RETRY_AFTER_SECONDS)


def fetch_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    max_attempts: int | None = None,
    backoff_base: float | None = None,
    **kwargs,
) -> httpx.Response:
    """Выполняет запрос с повторными попытками при сетевых ошибках или HTTP 5xx/429.
    Не глотает окончательную ошибку — вызывающий код (сервис опроса) сам решает, как её
    залогировать и изолировать от остальных источников/документов (раздел 5.9 ТЗ)."""

    settings = get_settings()
    attempts = max_attempts if max_attempts is not None else settings.http_retry_attempts
    base = backoff_base if backoff_base is not None else settings.http_retry_backoff_base

    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            # Фоновая задача справочника не ждёт ответа сайта с открытой транзакцией
            # (раздел 200): гейт отпускает её, если в ней были только чтения.
            before_network()
            response = client.request(method, url, **kwargs)
            if response.status_code >= 500 or response.status_code == 429:
                raise httpx.HTTPStatusError(
                    f"HTTP {response.status_code}", request=response.request, response=response
                )
            if is_browser_check(response):
                # Повтор не поможет: проверка встречает каждый запрос без решённой задачи.
                raise BrowserCheckError(browser_check_text(response.request.url))
            return response
        except (httpx.HTTPError, httpx.HTTPStatusError) as exc:
            last_exc = exc
            if attempt < attempts:
                delay = base * (2 ** (attempt - 1))
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
                    # «Слишком часто»: повтор через 2-4 с упирается в тот же лимит (waviot.ru,
                    # 28.09.2026 — все три попытки каждой карточки получили 429). Ждём, сколько
                    # просит сайт, иначе — не меньше 10 с.
                    delay = max(delay, _retry_after_seconds(exc.response) or TOO_MANY_REQUESTS_PAUSE)
                logger.warning(
                    f"Попытка {attempt}/{attempts} загрузки {url} не удалась ({exc}); "
                    f"повтор через {delay:.1f}с"
                )
                time.sleep(delay)

    assert last_exc is not None
    raise last_exc
