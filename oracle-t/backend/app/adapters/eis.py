"""Адаптер ЕИС (zakupki.gov.ru) — раздел 4.1 (источник №1), 5.1 ТЗ.

Открытый вопрос №2 ТЗ (раздел 11) — можно ли использовать открытый API ЕИС вместо HTML-
скрапинга поисковой выдачи: проверено при реализации, публичный экспорт открытых данных
(`/epz/opendata/main.html`, ранее также раздававшийся по FTP) недоступен — оба способа
доступа отдают 404 / DNS не резолвится. Поэтому используется HTML-скрапинг страницы
результатов расширенного поиска (`/epz/order/extendedsearch/results.html`), как и
предполагает раздел 6.2 ТЗ (httpx + BeautifulSoup — верстка страницы серверная, без JS).

TLS-особенность (важно для эксплуатации): сертификат `*.zakupki.gov.ru` подписан
государственным `Russian Trusted Sub CA` (Минцифры России), которого нет в стандартном
доверенном списке большинства окружений вне РФ. Решение — доверять для этого клиента
только сохранённой цепочке `app/certs/russian_trusted_ca.pem` (Sub CA + Root CA сервера,
снята напрямую с боевого TLS-хендшейка), а не отключать проверку сертификата
полностью. Этот же бандл нужен на сервере при боевом развёртывании (раздел 14 ТЗ).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from app.adapters.base import (
    DocumentRef,
    PollError,
    PollOutcome,
    SourceAdapter,
    TenderDetails,
    TenderSummary,
)
from app.adapters.http_utils import DEFAULT_USER_AGENT, fetch_with_retry, resolve_verify
from app.adapters.parsing_utils import element_text, parse_price, parse_ru_date

_MSK = ZoneInfo("Europe/Moscow")

BASE_URL = "https://zakupki.gov.ru"
SEARCH_PATH = "/epz/order/extendedsearch/results.html"

# Фильтрация по ОКПД2 (решение №9 ТЗ, код 26.51.63.130 — приоритетный) в поисковой форме
# ЕИС не работает через простой параметр вида "код=значение": скрытые поля формы
# (`okpd2Ids`/`okpd2IdsCodes`) ожидают внутренний GUID категории, а не сам код ОКПД2 —
# на исследованиях перед реализацией передача одного лишь текстового кода молча игнорировалась
# площадкой (возвращалась нефильтрованная лента всех закупок). Резолвинг кода в GUID через
# справочник категорий ЕИС — отдельная доработка (см. TODO в `_search_params`); пока адаптер
# фильтрует релевантность через обычный полнотекстовый поиск по ключевым словам, который
# на практике даёт релевантную выдачу (проверено вручную).
DEFAULT_SEARCH_KEYWORDS = [
    "счетчик электрической энергии",
    "прибор учета электрической энергии",
]

# `.registry-entry__header-mid__title` в карточке результата поиска — это не название
# закупки, а название текущего этапа процедуры (площадка использует его как статус).
# Настоящее название объекта закупки лежит в блоке "Объект закупки"
# (`.registry-entry__body-block` с соответствующим `.registry-entry__body-title`).
_STAGE_TO_STATUS = {
    "подача заявок": "collecting_bids",
    "работа комиссии": "evaluation",
    "закупка завершена": "completed",
    "определение поставщика завершено": "completed",
    "закупка отменена": "cancelled",
}


def _body_value(card, label: str) -> str | None:
    """Значение блока карточки `.registry-entry__body-block` по заголовку (например,
    "Объект закупки" или "Заказчик") — блоки идут в фиксированном, но не гарантированном
    порядке, поэтому ищем по подписи, а не по индексу."""

    for block in card.select(".registry-entry__body-block"):
        title = element_text(block.select_one(".registry-entry__body-title"))
        if title and label in title:
            value = block.select_one(".registry-entry__body-href a") or block.select_one(
                ".registry-entry__body-value"
            )
            return element_text(value)
    return None


def _parse_status(stage_label: str | None) -> str | None:
    if not stage_label:
        return None
    return _STAGE_TO_STATUS.get(stage_label.strip().lower())


def _parse_updated_date(card) -> date | None:
    """Дата "Обновлено" карточки — по ней отсортирована выдача (`sortBy=UPDATE_DATE`
    в `_search_params`), поэтому именно она, а не "Размещено", определяет, когда можно
    прекратить пагинацию при инкрементальном опросе (см. `list_new_tenders`): тендер,
    размещённый давно, но недавно изменившийся (цена, срок подачи и т.д.), должен быть
    подхвачен, а не пропущен из-за старой даты размещения."""

    data_values = card.select(".data-block__value")
    if len(data_values) < 2:
        return None
    return parse_ru_date(element_text(data_values[1]))


class EisAdapter(SourceAdapter):
    """Адаптер ЕИС. Извещения по 44-ФЗ и 223-ФЗ одинаково присутствуют в выдаче
    `extendedsearch` — тип закупки виден в `procurement_method` (см. `_parse_card`)."""

    source_key = "eis"

    def __init__(
        self,
        *,
        search_keywords: list[str] | None = None,
        records_per_page: int = 50,
    ) -> None:
        self.search_keywords = search_keywords or DEFAULT_SEARCH_KEYWORDS
        self.records_per_page = records_per_page

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=BASE_URL,
            headers={"User-Agent": DEFAULT_USER_AGENT},
            timeout=30.0,
            verify=resolve_verify(BASE_URL),
            follow_redirects=True,
        )

    def _search_params(self, page: int, search_string: str) -> dict[str, str]:
        # TODO(Этап 12 или доработка): резолвить ОКПД2-код в GUID через справочник категорий
        # ЕИС (виден в форме поиска как `okpd2Ids`/`okpd2IdsCodes`) и фильтровать по нему —
        # точнее, чем полнотекстовый поиск. Пока используется `searchString` (см. модульный
        # докстринг и `DEFAULT_SEARCH_KEYWORDS`).
        return {
            "searchString": search_string,
            "morphology": "on",
            "pageNumber": str(page),
            "sortDirection": "false",
            "recordsPerPage": f"_{self.records_per_page}",
            "showLotsInfoHidden": "false",
            "sortBy": "UPDATE_DATE",
            "fz44": "on",
            "fz223": "on",
            "currencyIdGeneral": "-1",
        }

    def _parse_card(self, card, errors: list[PollError]) -> TenderSummary | None:
        number_link = card.select_one(".registry-entry__header-mid__number a")
        if number_link is None:
            errors.append(PollError(None, "Не найден номер закупки в карточке результата поиска"))
            return None

        external_id = re.sub(r"\s+", "", number_link.get_text(strip=True)).lstrip("№")
        if not external_id:
            errors.append(PollError(None, "Пустой номер закупки в карточке результата поиска"))
            return None

        detail_href = number_link.get("href", "")
        source_url = urljoin(BASE_URL, detail_href) if detail_href else f"{BASE_URL}{SEARCH_PATH}"

        try:
            title = _body_value(card, "Объект закупки") or "(без наименования)"
            status = _parse_status(element_text(card.select_one(".registry-entry__header-mid__title")))
            procurement_method = element_text(card.select_one(".registry-entry__header-top__title"))
            # 44-ФЗ карточки иногда не публикуют заказчика напрямую, только организацию,
            # осуществляющую размещение — тогда используем её как ближайший доступный аналог.
            customer_name = (
                _body_value(card, "Заказчик")
                or _body_value(card, "Организатор")
                or _body_value(card, "Организация, осуществляющая")
            )

            price_text = element_text(card.select_one(".price-block__value"))
            price = parse_price(price_text)

            data_values = card.select(".data-block__value")
            publish_date = parse_ru_date(element_text(data_values[0])) if len(data_values) > 0 else None
            application_end_text = None
            for label in card.select(".data-block__title"):
                if "Окончание" in (label.get_text(strip=True) or ""):
                    value = label.find_next_sibling(class_="data-block__value")
                    application_end_text = element_text(value)
                    break
            application_end_date = parse_ru_date(application_end_text)
            # В выдаче только дата — полночь по Москве явно, а не naive (иначе смысл значения
            # зависел бы от пояса сессии БД). Точное время ставит карточка закупки
            # (`eis_card_dates.refine_deadlines`, 20.10.2026).
            application_end = (
                datetime(
                    application_end_date.year,
                    application_end_date.month,
                    application_end_date.day,
                    tzinfo=_MSK,
                )
                if application_end_date
                else None
            )

            return TenderSummary(
                external_id=external_id,
                # В ЕИС идентификатор закупки и есть её реестровый номер — по нему та же
                # закупка узнаётся среди записей ЭТП (раздел 5.1 ТЗ).
                registry_number=external_id,
                title=title,
                source_url=source_url,
                customer_name=customer_name,
                procurement_method=procurement_method,
                status=status,
                price=price,
                currency="RUB",
                application_end=application_end,
                publish_date=publish_date,
            )
        except Exception as exc:  # noqa: BLE001 - ошибка одной карточки не должна прервать опрос
            errors.append(PollError(external_id, f"Не удалось разобрать карточку: {exc}"))
            return None

    def list_new_tenders(self, since: datetime | None) -> PollOutcome:
        outcome = PollOutcome()
        seen: dict[str, TenderSummary] = {}
        max_pages = 20  # защитный предел, чтобы один сбой площадки не ушёл в бесконечный цикл

        with self._client() as client:
            for keyword in self.search_keywords:
                # Сбой на одном ключевом слове не должен обнулять уже собранное по другим:
                # раньше исключение уходило наружу, сервис опроса ловил его на уровне всего
                # источника (`poll_source`) и терял весь результат целиком.
                try:
                    page = 1
                    while page <= max_pages:
                        response = fetch_with_retry(
                            client, "GET", SEARCH_PATH, params=self._search_params(page, keyword)
                        )
                        response.raise_for_status()
                        soup = BeautifulSoup(response.text, "lxml")
                        cards = soup.select(".search-registry-entry-block")
                        if not cards:
                            break

                        stop = False
                        for card in cards:
                            if since is not None:
                                updated_date = _parse_updated_date(card)
                                if updated_date and updated_date < since.date():
                                    stop = True
                                    continue
                            summary = self._parse_card(card, outcome.errors)
                            if summary is None:
                                continue
                            self._collect(seen, summary)

                        if stop or len(cards) < self.records_per_page:
                            break
                        page += 1
                except Exception as exc:  # noqa: BLE001 - см. комментарий выше
                    outcome.errors.append(
                        PollError(None, f"Не удалось получить выдачу по '{keyword}': {exc}")
                    )

        outcome.tenders = list(seen.values())
        return outcome

    def get_tender_details(self, external_id: str) -> TenderDetails:
        """Строка реестра закупки по её номеру — из выдачи поиска.

        Берётся только карточка с тем же номером (15.12.2026). Раньше бралась первая карточка
        выдачи: полнотекстовый поиск по номеру находит и чужие закупки, в тексте которых этот
        номер упоминается (перепубликация, ссылка на прошлую процедуру), — и тогда закупка
        получала чужие поля и чужие документы.
        """

        number = normalize_number(external_id)
        with self._client() as client:
            response = fetch_with_retry(
                client, "GET", SEARCH_PATH, params=self._search_params(1, number)
            )
            response.raise_for_status()
            soup = BeautifulSoup(response.text, "lxml")
            errors: list[PollError] = []
            for card in soup.select(".search-registry-entry-block"):
                summary = self._parse_card(card, errors)
                if summary is not None and summary.external_id == number:
                    return TenderDetails(**summary.__dict__, raw_html=str(card))
        raise EisNotFoundError(f"Тендер {external_id} не найден в выдаче ЕИС")

    def _notice_urls(self, number: str, source_url: str | None):
        """Адреса карточки извещения в ЕИС — по очереди, пока одна не откроется (15.12.2026).

        Поиск ЕИС — самая медленная и капризная часть сайта (полнотекстовый, отвечает по
        полминуты и отваливается по таймауту), а карточка 223-ФЗ открывается прямо по
        реестровому номеру — так её адрес строят Тендерплан и Госплан. Поэтому у 223-ФЗ поиск
        последний. У 44-ФЗ раздел сайта зависит от способа закупки (`ea20`, `ok20`, `zk20`…),
        а Тендерплан пишет в адрес всегда `ea20`, — там поиск первый, адрес по номеру — запасной.
        """

        known = source_url if source_url and "zakupki.gov.ru" in source_url and "common-info.html" in source_url else None
        by_number = (
            f"{BASE_URL}/epz/order/notice/notice223/common-info.html?regNumber={number}"
            if len(number) == 11
            else f"{BASE_URL}/epz/order/notice/ea20/view/common-info.html?regNumber={number}"
        )
        if len(number) == 11:
            yield from dict.fromkeys(filter(None, (known, by_number)))
            yield lambda: self.get_tender_details(number).source_url
        else:
            yield lambda: self.get_tender_details(number).source_url
            yield from dict.fromkeys(filter(None, (known, by_number)))

    def _open_notice(self, client: httpx.Client, number: str, source_url: str | None) -> httpx.Response:
        """Первая из `_notice_urls` карточка, на которой действительно эта закупка."""

        errors: list[Exception] = []
        tried: set[str] = set()
        for candidate in self._notice_urls(number, source_url):
            try:
                url = candidate() if callable(candidate) else candidate
                if url in tried:
                    continue
                tried.add(url)
                response = fetch_with_retry(client, "GET", url)
                if response.status_code == 404:
                    raise EisNotFoundError(f"ЕИС ответил 404 на {url}")
                response.raise_for_status()
            except httpx.TransportError:
                # Сайт не отвечает вовсе (таймаут, сброс соединения): остальные адреса того же
                # сайта ответят так же, а каждый — это ещё минута ожидания у открытой карточки.
                raise
            except (httpx.HTTPError, EisNotFoundError) as exc:
                errors.append(exc)
                continue
            if is_notice_of(response.text, number):
                return response
            errors.append(EisCardError(f"по адресу {url} открылась страница без номера {number}"))

        network = [exc for exc in errors if isinstance(exc, httpx.HTTPError)]
        if network and len(network) == len(errors):
            raise network[-1]
        if all(isinstance(exc, EisNotFoundError) for exc in errors):
            raise EisNotFoundError(f"Закупки {number} в ЕИС нет")
        raise EisCardError(
            f"Карточка закупки {number} в ЕИС не открылась: " + "; ".join(str(exc) for exc in errors)
        )

    def download_documents(
        self, external_id: str, source_url: str | None = None
    ) -> list[DocumentRef]:
        """Перечень файлов закупки ЕИС со ссылками на файловое хранилище ЕИС (раздел 5.2 ТЗ).

        С 15.12.2026 (раздел 195) перечень берётся по очереди: Госплан → сайт ЕИС → Тендерплан.
        Страницы ЕИС с 11.12.2026 закрыты проверкой браузера, а Госплан раздаёт те же извещения
        ЕИС открытым API; сайт остаётся вторым — на случай, если проверку снимут или Госплан
        ещё не выкачал свежую закупку. Файлы во всех случаях скачиваются из хранилища ЕИС.

        Пустой список — только если источник, знающий закупку, сказал «файлов нет». Не удалось
        получить ни из одного — исключение с причинами по каждому источнику: «документов нет»
        там, где их не удалось получить, — недостоверно (32616702045).
        """

        from app.adapters.eis_file_list import FileListSkipped, mirror_sources

        number = normalize_number(external_id)
        mirrors = mirror_sources()
        site = ("сайт ЕИС", lambda n: self._site_documents(n, source_url))
        sources = [*mirrors[:1], site, *mirrors[1:]]

        problems: list[str] = []
        not_found: list[str] = []
        said_empty: list[str] = []
        for name, fetch in sources:
            try:
                refs = fetch(number)
            except FileListSkipped:
                continue
            except EisNotFoundError:
                not_found.append(name)
                continue
            except Exception as exc:  # noqa: BLE001 - следующий источник
                problems.append(f"{name}: {str(exc).strip() or type(exc).__name__}")
                continue
            if refs is None:
                not_found.append(name)
            elif refs:
                return refs
            else:
                said_empty.append(name)

        if said_empty:
            return []
        if not problems:
            raise EisNotFoundError(f"Закупки {number} нет в ЕИС ({', '.join(not_found)})")
        raise EisCardError(f"Перечень файлов закупки {number} не получен — " + "; ".join(problems))

    def _site_documents(self, number: str, source_url: str | None) -> list[DocumentRef]:
        """Перечень со страниц zakupki.gov.ru: карточка — первая открывшаяся из `_notice_urls`;
        вкладка «Документы» — по ссылке из самой карточки (у 223-ФЗ в адресе вкладки
        `noticeInfoId`, которого в номере нет), а если вкладки в вёрстке не нашлось — тот же
        адрес с `documents.html` вместо `common-info.html`.

        Пустой список — только когда страница документов открылась и файлов на ней нет; карточка
        не та, не открылась, вкладки нет, проверка браузера — исключение с понятным текстом."""

        with self._client() as client:
            card = self._open_notice(client, number, source_url)
            documents_url = documents_tab_url(card.text, str(card.url))
            if documents_url is None:
                raise EisCardError(
                    f"На карточке закупки {number} в ЕИС не найдена вкладка «Документы» ({card.url})"
                )
            docs_response = fetch_with_retry(client, "GET", documents_url)
            docs_response.raise_for_status()
            return parse_document_links(docs_response.text)


class EisNotFoundError(ValueError):
    """Закупки с таким номером в ЕИС нет (или её ещё не видно в поиске) — не сбой сайта."""


class EisCardError(RuntimeError):
    """Карточка ЕИС открылась не та или не той вёрстки — документы не получены."""


def normalize_number(external_id: str | None) -> str:
    """Номер без пробелов и суффикса лота: `32110674684.lot1` → `32110674684`."""

    from app.adapters.eis_documents import normalize_eis_number

    raw = re.sub(r"\s+", "", external_id or "")
    return normalize_eis_number(raw) or raw


def is_notice_of(html: str, number: str) -> bool:
    """На странице — эта закупка: её номер есть в видимом тексте, а не только в адресе ссылок
    (страница ошибки ЕИС может повторять запрошенный адрес в разметке)."""

    text = re.sub(r"\s+", "", BeautifulSoup(html, "lxml").get_text(" "))
    return number in text


def documents_tab_url(card_html: str, card_url: str) -> str | None:
    """Адрес вкладки «Документы» карточки извещения: из ссылки вкладки, иначе — по адресу
    самой карточки (`common-info.html` → `documents.html` с теми же параметрами)."""

    soup = BeautifulSoup(card_html, "lxml")
    for tab in soup.select("a.tabsNav__item, .tabsNav a"):
        href = tab.get("href") or ""
        if "documents.html" in href:
            return urljoin(card_url, href)
    for tab in soup.select("a[href]"):
        href = tab.get("href") or ""
        label = (element_text(tab) or "").lower()
        if "documents.html" in href and "документ" in label:
            return urljoin(card_url, href)
    if "common-info.html" in card_url:
        return card_url.replace("common-info.html", "documents.html")
    return None


# Ссылка на сам файл. У 44-ФЗ и 223-ФЗ она ведёт в файловое хранилище ЕИС
# (`/44fz/filestore/public/…`, `/223/filestore/public/…`); у старых закупок 223-ФЗ — на
# `/223/purchase/public/download/download.html?id=…`. Печатные формы и подписи (иконка
# ключа рядом с файлом) — не файлы документации.
_FILE_HREF = re.compile(r"filestore/public|/download/download\.html\?id=|/download/.*[?&](uid|id)=", re.IGNORECASE)
_NOT_FILE_HREF = re.compile(r"printForm|signview|sign\.html|signature", re.IGNORECASE)


def parse_document_links(html: str) -> list[DocumentRef]:
    """Файлы со страницы «Документы» извещения ЕИС.

    44-ФЗ и 223-ФЗ верстают карточку файла по-разному (у 223-ФЗ имя лежит в `data-tooltip`
    с вложенным HTML, у 44-ФЗ — в `title`), поэтому ищем по общему признаку — прямой ссылке
    на скачивание. Одна ссылка — один файл, даже если на странице она встречается дважды
    (иконка и подпись).
    """

    soup = BeautifulSoup(html, "lxml")
    refs: list[DocumentRef] = []
    seen: set[str] = set()
    for link in soup.select("a[href]"):
        file_url = (link.get("href") or "").strip()
        if not _FILE_HREF.search(file_url) or _NOT_FILE_HREF.search(file_url):
            continue
        url = urljoin(BASE_URL, file_url)
        file_name = (link.get("title") or "").strip()
        if not file_name:
            tooltip_html = link.get("data-tooltip")
            if tooltip_html:
                file_name = element_text(BeautifulSoup(tooltip_html, "lxml")) or ""
        file_name = file_name or element_text(link) or ""
        if url in seen:
            # Вторая ссылка на тот же файл может нести имя, которого не было у первой.
            if file_name:
                for index, ref in enumerate(refs):
                    if ref.url == url and ref.file_name == "Документ":
                        refs[index] = DocumentRef(file_name=file_name, url=url)
            continue
        seen.add(url)
        refs.append(DocumentRef(file_name=file_name or "Документ", url=url))
    return refs
