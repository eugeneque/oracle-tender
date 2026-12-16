"""Адаптер Сбербанк-АСТ (sberbank-ast.ru) — раздел 4.1 (источник №10), 5.1 ТЗ.

Сводный реестр закупок (`/UnitedPurchaseList.html`) — Vue-приложение (Element Plus), список
процедур не рендерится на сервере. При наблюдении за сетевыми запросами страницы нашёлся общий
эндпоинт `POST /api/Processing/main`, но это не публичный REST API вроде найденного у ЭТП ГПБ
(`app/adapters/etpgpb.py`), а внутренний RPC-шлюз с собственным протоколом (`windowCode`,
`actionType` MONITOR/TEMPLATE, XML внутри `filterBody`, зависящий от состояния сессии) —
воспроизводить его напрямую слишком ненадёжно. Поэтому адаптер использует Playwright: реально
вводит ключевое слово в поле поиска и нажимает Enter, как пользователь, затем разбирает
получившуюся HTML-разметку карточек (`div.purchase-card`).
"""

from __future__ import annotations

from datetime import datetime
import json
import re
import time
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup
from loguru import logger
from lxml import etree
from playwright.sync_api import sync_playwright

from app.adapters.eis_card import CardSection, CardTable, TenderCard
from app.adapters.eis_documents import EisUnavailableError, fetch_eis_documents, normalize_eis_number
from app.adapters.base import (
    DocumentRef,
    PollError,
    PollOutcome,
    SourceAdapter,
    TenderDetails,
    TenderSummary,
)
from app.adapters.http_utils import DEFAULT_USER_AGENT, resolve_verify
from app.adapters.parsing_utils import element_text, parse_price, parse_ru_date
from app.db.network_gate import before_network

BASE_URL = "https://www.sberbank-ast.ru"
# Карточки процедур и их файлы — на торговой площадке, относительные адреса — от неё.
PLATFORM_URL = "https://utp.sberbank-ast.ru"
LIST_PATH = "/UnitedPurchaseList.html"
SEARCH_INPUT_SELECTOR = "input[placeholder='Введите ключевые слова или номер процедуры']"
# Кнопка «следующая страница» пагинации Element UI; на последней странице получает
# атрибут `disabled`.
NEXT_PAGE_SELECTOR = "button.btn-next"
CARD_CODE_SELECTOR = "a.purchase-card__purchcode"
# Защитный предел обхода — тот же принцип, что и в остальных адаптерах (см. app/adapters/eis.py).
MAX_SEARCH_PAGES = 20

DEFAULT_SEARCH_KEYWORDS = [
    "счетчик электрической энергии",
    "прибор учета электрической энергии",
]

# На выборке при разработке встретились только эти два значения тега этапа — прочие останутся
# неразмеченными, а не будут угаданы (тот же принцип, что и в остальных адаптерах).
_STAGE_TO_STATUS = {
    "подача заявок": "collecting_bids",
    "завершено": "completed",
}


def _parse_status(stage_text: str | None) -> str | None:
    if not stage_text:
        return None
    return _STAGE_TO_STATUS.get(stage_text.strip().lower())


def _find_date_row_value(card, label_substring: str) -> str | None:
    for row in card.select(".purchase-date__row"):
        label = element_text(row.select_one(".purchase-date__label"))
        if label and label_substring in label:
            return element_text(row.select_one(".purchase-date__value"))
    return None


# --------------------------------------------------------------------- карточка процедуры
#
# Карточка процедуры (`utp.sberbank-ast.ru/…/PurchaseView/…`) — шаблон, который скрипт
# заполняет данными процедуры: заказчик, сроки, файлы документации с прямыми ссылками, журнал
# событий площадки («Подача запроса на разъяснение документации», «Ответ на запрос разъяснений
# № 271739»), протоколы и изменения (замечание 22.10.2026).
#
# До декабря 2026 эти данные лежали XML-ем в скрытом поле `input#xmlData` исходного HTML, и
# браузер был не нужен. Карточка нового вида («theme2023», замечание 16.12.2026, закупка
# SBR003-260598307100001) поля не содержит: Vue-приложение запрашивает данные само после
# загрузки и держит их в `formData` — те же группы и поля, только строчными буквами
# (`purchase.purchaseinfopanel.purchaseinfo.purchasecode`, `…docfiles.document[].filename`).
# Таблицы `PurchaseDocumentationInfo_DocFilesRO`, которую ждал прежний путь браузером, тоже не
# стало — оба пути отдавали 0 файлов. Теперь: поле есть — читаем его, нет — открываем карточку
# браузером и берём `formData`, переведённый в такой же XML. Теги в обоих случаях — строчные,
# поэтому дальше один разбор.
#
# Файлы коммерческих процедур лежат на самой площадке (`/File/DownloadFile?fid=…`) и без
# входа в личный кабинет не отдаются: вместо файла приходит страница «Для скачивания файла
# требуется войти в систему», и она сохранялась под именем «Закупочная документация.rar» —
# «документация скачивается в ломаном виде». У процедур, опубликованных и в ЕИС, те же файлы
# берутся оттуда.

# Ссылки площадки, требующие входа в личный кабинет.
LOGIN_ONLY_FILE = re.compile(r"sberbank-ast\.ru/.*/DownloadFile", re.IGNORECASE)

# Поля карточки: группа данных → заголовок раздела и подписи полей. Заголовок «Заказчик» и
# подпись «Наименование организации» — те же, что у ЕИС: по ним `tender_card_service`
# заполняет пустого заказчика и регион (по ИНН). Имена — строчными (см. выше).
_CARD_SECTIONS: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    ("purchaseinfo", "Общие сведения о закупке", (
        ("purchasecode", "Номер процедуры"),
        ("purchasename", "Наименование"),
        ("purchaseintegratorcode", "Номер в ЕИС"),
        ("purchasestatusname", "Статус"),
        ("purchasepublicdate", "Дата публикации"),
    )),
    ("purchaseorderinfo", "Порядок проведения", (
        ("purchasepurchasetypecustomname", "Способ закупки"),
        ("purchaseeiscompetitivename", "Конкурентность"),
        ("purchaseaccesslevelname", "Доступ"),
    )),
    ("maincustomerinfo", "Заказчик", (
        ("maincustomername", "Наименование организации"),
        ("maincustomerinn", "ИНН"),
        ("maincustomerkpp", "КПП"),
        ("maincustomerogrn", "ОГРН"),
    )),
    ("organizatorinfo", "Организатор", (
        ("orgname", "Наименование организации"),
        ("orginn", "ИНН"),
        ("orgregionokatoname", "Регион"),
    )),
    # Подписи сроков — как у ЕИС: по ним `eis_card_dates` ставит точное время окончания
    # подачи (в выдаче площадки — только дата). Время площадки — московское.
    ("applsubmissioninfo", "Подача заявок", (
        ("applsubmissionstartdate", "Дата начала срока подачи заявок"),
        ("applsubmissionstopdate", "Дата и время окончания срока подачи заявок (МСК)"),
        ("applsubmissionorder", "Порядок подачи заявок"),
    )),
    ("summingupinfo", "Подведение итогов", (
        ("summingupdate", "Дата подведения итогов"),
    )),
    ("contactinfo", "Контактная информация", (
        ("contactperson", "Контактное лицо"),
        ("contactemail", "Электронная почта"),
        ("contactphone", "Телефон"),
    )),
)

# Ссылка карточки на ЕИС (`purchaseeishref` в карточке нового вида — отдельного поля с номером
# там нет): «…/purchase/info/common-info.html?regNumber=32616247862».
_EIS_HREF_NUMBER = re.compile(r"(?:regNumber|noticeInfoId|purchaseNumber)=(\d{11,19})", re.IGNORECASE)
_XML_TAG = re.compile(r"^[A-Za-z_][\w.-]*$")


def _lowercase_tags(root: etree._Element) -> etree._Element:
    for node in root.iter():
        if isinstance(node.tag, str):
            node.tag = node.tag.lower()
    return root


def purchase_xml(html: str) -> etree._Element | None:
    """XML процедуры из скрытого поля карточки прежнего вида; None — поля нет или XML не
    разобрался. Теги — строчными, как в `formData` карточки нового вида."""

    field = BeautifulSoup(html, "lxml").select_one("input#xmlData")
    value = (field.get("value") or "").strip() if field is not None else ""
    if not value.startswith("<"):
        return None
    try:
        root = etree.fromstring(value.encode("utf-8"), parser=etree.XMLParser(recover=True, huge_tree=True))
    except etree.XMLSyntaxError:
        return None
    return _lowercase_tags(root) if root is not None else None


def form_data_xml(form_data: dict) -> etree._Element:
    """`formData` карточки нового вида → XML того же устройства, что в поле `xmlData`.

    Список — повторяющиеся элементы с именем ключа (`document` → несколько `<document>`), как
    в XML площадки; значения — текстом."""

    def fill(parent: etree._Element, key: str, value) -> None:
        if not _XML_TAG.match(key):
            return
        if isinstance(value, list):
            for item in value:
                fill(parent, key, item)
            return
        node = etree.SubElement(parent, key.lower())
        if isinstance(value, dict):
            for child_key, child in value.items():
                fill(node, str(child_key), child)
        elif value is not None and not isinstance(value, bool):
            node.text = str(value)

    root = etree.Element("formdata")
    for key, value in (form_data or {}).items():
        fill(root, str(key), value)
    return root


def _text(node, path: str) -> str:
    return re.sub(r"\s+", " ", (node.findtext(path) or "") if node is not None else "").strip()


def eis_number(root) -> str | None:
    """Реестровый номер ЕИС процедуры, если она опубликована и там: поле номера (карточка
    прежнего вида) или номер из ссылки на ЕИС (нового)."""

    number = _text(root, ".//purchaseinfo/purchaseintegratorcode")
    if not number:
        match = _EIS_HREF_NUMBER.search(_text(root, ".//purchaseinfo/purchaseeishref"))
        number = match.group(1) if match else ""
    return normalize_eis_number(number or None)


def _absolute_file_url(url: str) -> str:
    # В шаблонах карточки нового вида адреса площадки пишутся с подстановкой раздела
    # («/{TSCode}/File/…»); у карточек закупок раздел — «Trade».
    return urljoin(PLATFORM_URL, url.replace("{TSCode}", "Trade"))


def documents_from_xml(root) -> list[DocumentRef]:
    documents: list[DocumentRef] = []
    seen: set[str] = set()
    for node in root.iter("document"):
        url = _text(node, "url")
        name = _text(node, "filename") or _text(node, "description")
        if not url or not name:
            continue
        url = _absolute_file_url(url)
        if url in seen:
            continue
        seen.add(url)
        documents.append(DocumentRef(file_name=name, url=url))
    return documents


def card_from_xml(root, card_url: str) -> TenderCard:
    card = TenderCard(source="sberbank_ast")
    for group, title, fields in _CARD_SECTIONS:
        node = root.find(f".//{group}")
        if node is None:
            continue
        section = CardSection(title=title)
        for tag, label in fields:
            value = _text(node, tag)
            if value:
                section.fields.append((label, value))
        if section.fields:
            card.sections.append(section)
    card.tab_urls["common"] = card_url

    events = [
        [_text(event, "eventdate"), _text(event, "eventdescription")]
        for event in root.iter("event")
        if _text(event, "eventdescription")
    ]
    if events:
        card.tables["events"] = CardTable("Журнал событий площадки", ["Дата и время (МСК)", "Событие"], events)
        card.tab_urls["events"] = card_url
    protocols = [
        [_text(item, "protocoldate"), _text(item, "protocolname"), _text(item, "protocolstatus")]
        for item in root.iter("protocol")
        if _text(item, "protocolname")
    ]
    if protocols:
        card.tables["protocols"] = CardTable("Протоколы", ["Дата", "Протокол", "Статус"], protocols)
        card.tab_urls["protocols"] = card_url
    changes = [
        [_text(item, "changedate"), _text(item, "changedocid")]
        for item in root.iter("change")
        if _text(item, "changedate")
    ]
    if changes:
        card.tables["changes"] = CardTable("Изменения извещения", ["Дата и время (МСК)", "Номер документа"], changes)
        card.tab_urls["changes"] = card_url
    return card


def _has_purchase(root) -> bool:
    """Данные процедуры, а не пустой каркас формы: есть номер процедуры или файлы."""

    return root is not None and (bool(_text(root, ".//purchasecode")) or root.find(".//document") is not None)


def _xml_or_none(text: str):
    try:
        root = etree.fromstring(text.encode("utf-8"), parser=etree.XMLParser(recover=True, huge_tree=True))
    except (etree.XMLSyntaxError, ValueError):
        return None
    return _lowercase_tags(root) if root is not None else None


def purchase_from_response(text: str):
    """Данные процедуры из ответа внутреннего шлюза площадки (`POST /api/Processing/main`).

    Устройство ответа площадка не описывает; на 16.12.2026 известно лишь, что данные карточки
    нового вида приходят через него. Поэтому ищем без привязки к полям: XML процедуры (как
    прежний `xmlData`) — ответом целиком или строкой внутри JSON (в том числе JSON в строке),
    либо объект с ключом `purchase` — как `formData`. None — данных процедуры в ответе нет."""

    stack: list = [text]
    seen = 0
    while stack and seen < 10000:
        seen += 1
        item = stack.pop()
        if isinstance(item, str):
            value = item.strip()
            if value.startswith("<"):
                root = _xml_or_none(value)
                if _has_purchase(root):
                    return root
            elif value.startswith(("{", "[")):
                try:
                    stack.append(json.loads(value))
                except ValueError:
                    pass
        elif isinstance(item, dict):
            if any(str(key).lower() == "purchase" for key in item):
                root = form_data_xml(item)
                if _has_purchase(root):
                    return root
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return None


# `formData` корневого Vue-приложения карточки (запасной путь, если ответ шлюза не разобрался).
# Приложение объявлено в странице как `const app = new Vue(…)`; на случай другого имени —
# корень по `__vue__` у элемента. Пока данные не пришли, `formData` — пустой каркас формы:
# его отсекает `_has_purchase`.
_FIND_VM = """
    let vm = null, how = null;
    try { vm = app; how = 'app'; } catch (e) { vm = null; }
    if (!vm || !vm.$data) {
        const el = document.querySelector('#app');
        vm = el && el.__vue__ ? el.__vue__.$root : null;
        how = vm ? '#app' : null;
    }
    if (!vm) {
        for (const el of document.querySelectorAll('body *')) {
            if (el.__vue__) { vm = el.__vue__.$root; how = '__vue__'; break; }
        }
    }
"""
_FORM_DATA_SCRIPT = "() => {" + _FIND_VM + """
    if (!vm || !vm.formData) return null;
    try { return JSON.stringify(vm.formData); } catch (e) { return null; }
}"""
# Что видно на странице, когда данных так и не нашлось, — в журнал для разбора.
_PROBE_SCRIPT = "() => {" + _FIND_VM + """
    const out = {vm: how, title: document.title, app: !!document.querySelector('#app')};
    if (!vm) return out;
    out.received = String(vm.isGetDataResponseReceived);
    out.data_keys = Object.keys(vm.$data || {}).slice(0, 40);
    const fd = vm.formData;
    out.form_keys = fd ? Object.keys(fd).slice(0, 20) : null;
    out.purchase_keys = fd && fd.purchase ? Object.keys(fd.purchase).slice(0, 20) : null;
    return out;
}"""

# Браузеру не нужны картинки, шрифты и видео; скрипты (в том числе сторонние) и стили грузятся
# все: без какого-то из них приложение карточки может не запуститься.
_SKIPPED_RESOURCES = {"image", "media", "font"}
_WAIT_SECONDS = 45

# Карточка открывается и для документов, и для «Журнала событий» — в один заход по закупке;
# повторный вызов в течение 5 минут не открывает браузер заново.
_FORM_DATA_TTL_SECONDS = 300
_form_data_cache: dict[str, tuple[float, bytes]] = {}


def _skip_heavy(route) -> None:
    if route.request.resource_type in _SKIPPED_RESOURCES:
        route.abort()
    else:
        route.continue_()


def _gateway_response(response) -> bool:
    return response.request.resource_type in {"xhr", "fetch"}


def fetch_form_data(card_url: str):
    """Данные карточки нового вида — браузером (они приходят только скриптом), XML-ем того же
    устройства, что прежний `xmlData` (теги строчными).

    Источники по очереди: ответы шлюза площадки (`purchase_from_response`), затем `formData`
    приложения. None — данных нет; тогда в журнал пишутся запросы страницы с началом ответов,
    ошибки скриптов и состояние приложения — по ним видно, что поменялось на площадке."""

    cached = _form_data_cache.get(card_url)
    if cached and time.monotonic() - cached[0] < _FORM_DATA_TTL_SECONDS:
        return _xml_or_none(cached[1].decode("utf-8"))

    before_network()  # раздел 200: браузер открывается на десятки секунд
    responses: list = []
    errors: list[str] = []
    bodies: dict[int, str] = {}
    root = None
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(user_agent=DEFAULT_USER_AGENT)
            page.route("**/*", _skip_heavy)
            page.on("response", lambda response: responses.append(response) if _gateway_response(response) else None)
            page.on("pageerror", lambda error: errors.append(str(error)[:300]))
            page.goto(card_url, wait_until="domcontentloaded", timeout=40000)
            deadline = time.monotonic() + _WAIT_SECONDS
            while root is None and time.monotonic() < deadline:
                page.wait_for_timeout(700)
                for index, response in enumerate(list(responses)):
                    if index in bodies:
                        continue
                    try:
                        bodies[index] = response.text()
                    except Exception as exc:  # noqa: BLE001 - тело ответа недоступно: просто пропускаем
                        bodies[index] = f"<тело недоступно: {exc}>"
                        continue
                    root = purchase_from_response(bodies[index])
                    if root is not None:
                        break
                if root is None:
                    payload = page.evaluate(_FORM_DATA_SCRIPT)
                    if isinstance(payload, str):
                        candidate = form_data_xml(json.loads(payload))
                        root = candidate if _has_purchase(candidate) else None
            if root is None:
                try:
                    probe = page.evaluate(_PROBE_SCRIPT)
                except Exception as exc:  # noqa: BLE001 - страница могла упасть
                    probe = f"не получено: {exc}"
                seen = [
                    f"{response.request.method} {response.url} → {response.status}: "
                    + re.sub(r"\s+", " ", bodies.get(index, ""))[:400]
                    for index, response in enumerate(responses)
                ]
                logger.warning(
                    f"Карточка Сбербанк-АСТ {card_url}: данные процедуры не получены за {_WAIT_SECONDS} с. "
                    f"Приложение: {probe}. Ошибки скриптов: {errors[:5]}. Ответы: {seen[:12]}"
                )
        finally:
            browser.close()

    if root is not None:
        _form_data_cache[card_url] = (time.monotonic(), etree.tostring(root, encoding="utf-8"))
    return root


def fetch_purchase_xml(card_url: str):
    """Данные процедуры по адресу карточки: XML из поля карточки прежнего вида обычным
    запросом, иначе — `formData` карточки нового вида браузером. None — данных нет."""

    with httpx.Client(
        headers={"User-Agent": DEFAULT_USER_AGENT},
        timeout=40.0,
        verify=resolve_verify(card_url),
        follow_redirects=True,
    ) as client:
        before_network()
        response = client.get(card_url)
        response.raise_for_status()
        root = purchase_xml(response.text)
    if root is not None:
        return root
    return fetch_form_data(card_url)


def is_platform_card(url: str | None) -> bool:
    return bool(url) and "sberbank-ast.ru" in url and "PurchaseView" in url


class SberbankAstAdapter(SourceAdapter):
    source_key = "sberbank_ast"

    def __init__(self, *, search_keywords: list[str] | None = None) -> None:
        self.search_keywords = search_keywords or DEFAULT_SEARCH_KEYWORDS

    def _search_html(self, keyword: str) -> str:
        """Первая страница выдачи — отдельным методом ради простых проверок разбора; полный
        обход страниц делает `_search_pages`."""

        for html in self._search_pages(keyword, max_pages=1):
            return html
        return ""

    def _search_pages(self, keyword: str, max_pages: int = MAX_SEARCH_PAGES):
        """Все страницы выдачи по ключевому слову.

        Раньше забиралась только первая страница из двадцати — по наблюдаемому запросу
        пагинация показывала 17 страниц, то есть терялось около 95% найденного. Пагинация
        клиентская (Element UI), состояние в URL не отражается, поэтому листаем кликом по
        кнопке «вперёд» в той же сессии; признак последней страницы — её атрибут `disabled`."""

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(user_agent=DEFAULT_USER_AGENT)
                page.goto(f"{BASE_URL}{LIST_PATH}", wait_until="networkidle", timeout=30000)
                page.fill(SEARCH_INPUT_SELECTOR, keyword)
                page.keyboard.press("Enter")
                page.wait_for_load_state("networkidle", timeout=30000)
                page.wait_for_timeout(1500)  # список обновляется после AJAX-запроса

                for _ in range(max_pages):
                    try:
                        html = page.content()
                    except Exception:
                        page.wait_for_timeout(1500)
                        html = page.content()
                    yield html

                    next_button = page.query_selector(NEXT_PAGE_SELECTOR)
                    if next_button is None or next_button.get_attribute("disabled") is not None:
                        break

                    first_code = page.text_content(CARD_CODE_SELECTOR)
                    next_button.click()
                    try:
                        # Карточки перерисовываются на месте, поэтому ждём смены номера
                        # первой процедуры, а не просто затишья в сети.
                        page.wait_for_function(
                            "code => document.querySelector('a.purchase-card__purchcode')"
                            "?.textContent?.trim() !== code",
                            arg=(first_code or "").strip(),
                            timeout=15000,
                        )
                    except Exception:
                        break  # страница не сменилась — считаем выдачу исчерпанной
                    page.wait_for_timeout(500)
            finally:
                browser.close()

    def _parse_card(self, card, errors: list[PollError]) -> TenderSummary | None:
        link = card.select_one("a.purchase-card__purchcode")
        if link is None:
            return None
        external_id = element_text(link)
        if not external_id:
            return None
        external_id = external_id.lstrip("№").strip()

        try:
            detail_href = link.get("href", "")
            source_url = urljoin(BASE_URL, detail_href) if detail_href else f"{BASE_URL}{LIST_PATH}"

            deadline_date = parse_ru_date(_find_date_row_value(card, "Подача заявок по"))
            application_end = (
                datetime(deadline_date.year, deadline_date.month, deadline_date.day)
                if deadline_date
                else None
            )
            publish_date = parse_ru_date(_find_date_row_value(card, "Опубликовано"))

            # `div#PurchaseStageTerm`, а не просто `#PurchaseStageTerm`: площадка (баг вёрстки
            # на её стороне) дублирует один и тот же id на внешнем <span>-контейнере тултипа
            # ("Этап проведения процедуры") и на внутреннем <div> с самим значением ("Подача
            # заявок") — без тега-квалификатора `select_one` находил бы внешний и склеивал текст
            # подсказки со значением.
            status_el = card.select_one("div#PurchaseStageTerm")

            # `.amount-item__value` тоже не работает: у этого <span> на площадке (тот же класс
            # бракованной вёрстки) атрибут `class` записан как `lass` — сам селектор по классу
            # никогда не совпадёт. Берём текст родительской обёртки `.amount-item__wrapper`
            # (у неё атрибут class валиден), внутри нет ничего другого, кроме суммы.
            price_text = element_text(card.select_one(".amount-item__wrapper"))

            return TenderSummary(
                external_id=external_id,
                title=element_text(card.select_one(".purchase-object__content")) or "(без наименования)",
                source_url=source_url,
                customer_name=element_text(card.select_one(".purchase-organizer__content")),
                status=_parse_status(element_text(status_el)),
                price=parse_price(price_text),
                currency="RUB",
                publish_date=publish_date,
                application_end=application_end,
            )
        except Exception as exc:  # noqa: BLE001 - ошибка одной карточки не должна прервать разбор
            errors.append(PollError(external_id, f"Не удалось разобрать карточку: {exc}"))
            return None

    def list_new_tenders(self, since: datetime | None) -> PollOutcome:
        outcome = PollOutcome()
        seen: dict[str, TenderSummary] = {}

        for keyword in self.search_keywords:
            found_any = False
            try:
                for html in self._search_pages(keyword):
                    cards = BeautifulSoup(html, "lxml").select("div.purchase-card")
                    if not cards:
                        break
                    found_any = True
                    for card in cards:
                        summary = self._parse_card(card, outcome.errors)
                        if summary is not None:
                            self._collect(seen, summary)
            except Exception as exc:  # noqa: BLE001 - ошибка одного ключевого слова не должна прервать остальные
                outcome.errors.append(
                    PollError(None, f"Не удалось получить выдачу по '{keyword}': {exc}")
                )
                continue

            if not found_any:
                outcome.errors.append(
                    PollError(None, f"Результаты поиска не найдены по '{keyword}'")
                )

        outcome.tenders = list(seen.values())
        return outcome

    def get_tender_details(self, external_id: str) -> TenderDetails:
        outcome = self.list_new_tenders(since=None)
        for summary in outcome.tenders:
            if summary.external_id == external_id:
                return TenderDetails(**summary.__dict__)
        raise ValueError(f"Тендер {external_id} не найден в выдаче Сбербанк-АСТ")

    def download_documents(
        self, external_id: str, source_url: str | None = None
    ) -> list[DocumentRef]:
        """Файлы документации с карточки закупки, а если их нет — из ЕИС по номеру.

        Перечень берётся из данных карточки (`fetch_purchase_xml`): XML карточки прежнего вида
        или `formData` нового, полученный браузером. В них только файлы документации — справочные
        памятки площадки («Онлайн-помощь») со своими ссылками «Сохранить» туда не попадают.
        """

        card_url = source_url or self.get_tender_details(external_id).source_url
        documents: list[DocumentRef] = []
        number: str | None = None
        if is_platform_card(card_url):
            try:
                root = fetch_purchase_xml(card_url)
            except Exception as exc:  # noqa: BLE001 - карточка не открылась: остаётся путь через ЕИС
                logger.warning(f"Карточка {external_id} Сбербанк-АСТ не получена: {exc}")
                root = None
            if root is not None:
                documents = documents_from_xml(root)
                number = eis_number(root)

        # Файлы «только после входа» — из ЕИС, если процедура там опубликована.
        if number and (not documents or any(LOGIN_ONLY_FILE.search(doc.url) for doc in documents)):
            try:
                from_eis = fetch_eis_documents(number)
            except EisUnavailableError as exc:
                logger.warning(f"Документы закупки {external_id} не получены из ЕИС: {exc}")
                from_eis = []
            if from_eis:
                documents = [doc for doc in documents if not LOGIN_ONLY_FILE.search(doc.url)]
                known = {doc.url for doc in documents}
                documents += [doc for doc in from_eis if doc.url not in known]

        return documents or fetch_eis_documents(external_id)
