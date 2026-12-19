"""Адаптер «ГосПлан» — REST API к данным ЕИС (https://v2.gosplan.info, решение 28.09.2026).

Госплан сам выкачивает ЕИС и отдаёт закупки 44-ФЗ и 223-ФЗ структурированным JSON: номер,
объект закупки, НМЦК, срок подачи, коды ОКПД2 и субъекта РФ. В системе это отдельный канал
сбора (переключатель «Стандартные ресурсы | Госплан» на странице тендеров), а не ещё одна
площадка — см. `SourceType.GOSPLAN`.

**Тарифы.** Бесплатный контур `v2test.gosplan.info` работает без ключа, но с лимитом 10
запросов в минуту на адрес; платный `v2.gosplan.info` требует ключ в заголовке `apikey`
(Kong key-auth). Ключ берётся из «Настройки → Доступы к площадкам» (источник «Госплан»,
пароль = ключ); нет ключа — идём в бесплатный контур и сами держим темп.

**Как искать.** Поиск по `object_info` — полнотекстовый со стеммингом, но слова фразы
объединяются через ИЛИ: «счетчиков электрической энергии» возвращает всё подряд про
электросети и электроплиты (проверено 28.09.2026). Поэтому фразы профиля релевантности сюда
не передаются: адаптер берёт закупки по коду ОКПД2 приборов учёта и по нескольким
одиночным словам, а отсев воды, газа и тепла делает профиль релевантности при сохранении —
так же, как для остальных площадок.

**История** (09.12.2026, раздел 176): `list_history` — по месяцам `published_after`/`published_before`,
опрос сам вызывает её, пока период `history_target()` не покрыт (`sources.history_from`).

**Документы.** Файлов Госплан не хранит, но в извещении есть их перечень со ссылками на
файловое хранилище ЕИС (`document_refs`). С 15.12.2026 это первый источник перечня для всех
закупок ЕИС (`eis_file_list`, раздел 195): HTML-страницы zakupki.gov.ru закрыты проверкой
браузера, а хранилище файлов — нет.
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo
from decimal import Decimal, InvalidOperation

import httpx

from app.adapters.base import (
    DocumentRef,
    PollError,
    PollOutcome,
    SourceAdapter,
    TenderDetails,
    TenderSummary,
)
from app.adapters.http_utils import DEFAULT_USER_AGENT, fetch_with_retry
from app.services import okpd2_service

FREE_BASE_URL = "https://v2test.gosplan.info"
PAID_BASE_URL = "https://v2.gosplan.info"

# Бесплатный контур: 10 запросов в минуту. Семь секунд между запросами оставляют запас на
# проверку доступности и ручные запросы с того же адреса.
FREE_REQUEST_INTERVAL = 7.0
PAID_REQUEST_INTERVAL = 0.3

PAGE_SIZE = 100
# API не отдаёт дальше skip=1000 — это и есть предел глубины одного запроса.
MAX_SKIP = 1000

# Код ОКПД2 приборов учёта (26.51.63 — счётчики электроэнергии, газа, воды). Классификатор
# в API ищет по началу кода.
DEFAULT_CLASSIFIERS: tuple[str, ...] = ("26.51.63",)
# Одиночные слова: закупки монтажа, поверки и АСКУЭ часто идут под кодом работ (43.21,
# 71.20), и по ОКПД2 их не найти.
DEFAULT_WORDS: tuple[str, ...] = ("счетчик", "АСКУЭ", "АИИС")

# Первый опрос без `since` — глубина выборки. Госплан понимает сокращения вида «1m».
FIRST_POLL_DEPTH = "1m"

LAWS: tuple[str, ...] = ("fz44", "fz223")

# Этап закупки в ЕИС (поле `stage`) → статус тендера в системе.
_STAGE_TO_STATUS = {
    1: "collecting_bids",
    2: "evaluation",
    3: "completed",
    4: "cancelled",
}

# Самые частые способы определения поставщика. Незнакомый код не теряется — остаётся
# подпись закона, а сам код виден в карточке ЕИС.
_PURCHASE_TYPES = {
    "epNotificationEF2020": "Электронный аукцион",
    "epNotificationEZK2020": "Запрос котировок в электронной форме",
    "epNotificationEOK2020": "Открытый конкурс в электронной форме",
    "purchaseNotice": "Извещение о закупке",
    "purchaseNoticeAE": "Аукцион в электронной форме",
    "purchaseNoticeAE94": "Аукцион в электронной форме",
    "purchaseNoticeEP": "Закупка у единственного поставщика",
    "purchaseNoticeOK": "Открытый конкурс",
    "purchaseNoticeZK": "Запрос котировок",
    "purchaseNoticeZP": "Запрос предложений",
}

_MSK = ZoneInfo("Europe/Moscow")

# Темп общий у всех экземпляров адаптера в процессе: перечни документов (раздел 195) просит
# свой экземпляр на каждую закупку, а лимит бесплатного контура — на адрес сервера целиком.
_PACE_LOCK = threading.Lock()
_LAST_REQUEST_AT = [0.0]

# Короткая память ответов по одной закупке (15.12.2026, раздел 196): проверка отслеживания
# за минуту просит один и тот же XML дважды — для перечня документов и для карточки, — а на
# бесплатном контуре каждый запрос стоит семь секунд. Пять минут — меньше, чем шаг опроса и
# отслеживания, поэтому устаревших данных проверка не получит.
_CACHE_TTL = 300.0
# Ответ о закупке 44-ФЗ с сотней объектов весит до двух мегабайт: памяти — не больше 64 ответов,
# и устаревшие выбрасываются при каждой записи, а не только когда место кончилось (16.12.2026).
_CACHE_LIMIT = 64
_CACHE: dict[tuple[str, str], tuple[float, dict | None]] = {}

# Сколько карточек договоров смотреть в поисках поставщика (раздел 199).
_WINNER_CARDS = 3

_EIS_SEARCH_URL = "https://zakupki.gov.ru/epz/order/extendedsearch/results.html?searchString={number}"
_EIS_223_URL = "https://zakupki.gov.ru/epz/order/notice/notice223/common-info.html?regNumber={number}"


def _parse_datetime(value: str | None, *, naive_tz: tzinfo = timezone.utc) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    # Госплан отдаёт время без зоны: по 44-ФЗ — в UTC, а срок подачи по 223-ФЗ
    # (`submission_close_at`) — местным временем заказчика (см. `_summary`).
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=naive_tz)


def _parse_price(value) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def _region_code(value) -> str | None:
    if isinstance(value, int) and 1 <= value <= 99:
        return f"{value:02d}"
    return None


class GosplanAdapter(SourceAdapter):
    source_key = "gosplan"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        classifiers: tuple[str, ...] = DEFAULT_CLASSIFIERS,
        words: tuple[str, ...] = DEFAULT_WORDS,
        sleep=time.sleep,
    ) -> None:
        self.api_key = api_key
        self.classifiers = classifiers
        self.words = words
        self._sleep = sleep

    @classmethod
    def with_stored_key(cls) -> "GosplanAdapter":
        """Адаптер с ключом из «Доступов к площадкам» — для запросов вне опроса (перечень
        документов): `get_adapter` создаёт адаптер без учёток. Нет ключа — бесплатный контур."""

        adapter = cls()
        try:
            from app.db.session import SessionLocal
            from app.services.credentials_service import get_credentials_for_source

            with SessionLocal() as db:
                adapter.use_credentials(get_credentials_for_source(db, "gosplan"))
        except Exception:  # noqa: BLE001 - без ключа работает бесплатный контур
            pass
        return adapter

    def use_credentials(self, credentials) -> None:
        """Ключ платного тарифа — пароль первой активной учётки источника «Госплан»."""

        for credential in credentials:
            if credential.password:
                self.api_key = credential.password.strip()
                return

    @property
    def base_url(self) -> str:
        return PAID_BASE_URL if self.api_key else FREE_BASE_URL

    @property
    def tariff(self) -> str:
        return "платный" if self.api_key else "бесплатный"

    def _client(self) -> httpx.Client:
        headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}
        if self.api_key:
            headers["apikey"] = self.api_key
        return httpx.Client(base_url=self.base_url, headers=headers, timeout=60.0)

    def _throttle(self) -> None:
        interval = PAID_REQUEST_INTERVAL if self.api_key else FREE_REQUEST_INTERVAL
        with _PACE_LOCK:
            wait = _LAST_REQUEST_AT[0] + interval - time.monotonic()
            if wait > 0:
                self._sleep(wait)
            _LAST_REQUEST_AT[0] = time.monotonic()

    def _get(self, client: httpx.Client, path: str, params: dict) -> list[dict]:
        self._throttle()
        response = fetch_with_retry(client, "GET", path, params=params, backoff_base=15.0)
        if response.status_code == 401:
            raise ValueError(
                "Госплан отклонил ключ API (401) — проверьте ключ в «Настройки → Доступы к "
                "площадкам» или удалите его, чтобы работать на бесплатном тарифе"
            )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list):
            raise ValueError(f"Госплан вернул неожиданный ответ: {str(data)[:200]}")
        return data

    def _summary(self, law: str, item: dict) -> TenderSummary | None:
        number = str(item.get("purchase_number") or "").strip()
        if not number:
            return None
        is_223 = law == "fz223"
        deadline_key = "submission_close_at" if is_223 else "collecting_finished_at"
        published_at = _parse_datetime(item.get("published_at"))
        okpd2 = item.get("okpd2") or []
        purchase_type = item.get("purchase_type") or ""
        method = _PURCHASE_TYPES.get(purchase_type)
        law_label = "223-ФЗ" if is_223 else "44-ФЗ"
        return TenderSummary(
            external_id=number,
            registry_number=number,
            title=(item.get("object_info") or "").strip() or "(без наименования)",
            source_url=(_EIS_223_URL if is_223 else _EIS_SEARCH_URL).format(number=number),
            procurement_method=f"{method} ({law_label})" if method else law_label,
            status=_STAGE_TO_STATUS.get(item.get("stage")),
            price=_parse_price(item.get("max_price")),
            currency=item.get("currency_code") or "RUB",
            # `submission_close_at` (223-ФЗ) — «настенное» время заказчика без пояса, а не UTC,
            # как считалось до 20.10.2026: 32616389457 «09:00 (МСК+4)» лежала как 12:00 МСК.
            # Пояса заказчика в ответе нет — берём Москву (точно для большинства заказчиков,
            # для прочих — ошибка на сдвиг пояса вместо сдвига плюс три часа); точное время
            # ставит карточка ЕИС (`eis_card_dates.refine_deadlines`).
            application_end=_parse_datetime(
                item.get(deadline_key), naive_tz=_MSK if is_223 else timezone.utc
            ),
            publish_date=published_at.date() if published_at else None,
            okpd2_code=okpd2_service.pick_relevant(okpd2),
            region_code=_region_code(item.get("region")),
        )

    def _queries(self) -> list[dict]:
        return [{"classifier": code} for code in self.classifiers] + [
            {"object_info": word} for word in self.words
        ]

    def list_new_tenders(self, since: datetime | None) -> PollOutcome:
        outcome = PollOutcome()
        seen: dict[str, TenderSummary] = {}
        # Обновлённые с прошлого опроса, а не только опубликованные: у закупки меняются
        # этап и срок подачи. Сутки запаса — на расхождение часов и опрос, прерванный
        # на середине.
        window = (
            {"updated_after": (since - timedelta(days=1)).isoformat()}
            if since is not None
            else {"published_forpast": FIRST_POLL_DEPTH}
        )

        with self._client() as client:
            for law in LAWS:
                for query in self._queries():
                    label = f"{law} {next(iter(query.values()))}"
                    try:
                        skip = 0
                        while skip <= MAX_SKIP:
                            params = {
                                **query,
                                **window,
                                "limit": PAGE_SIZE,
                                "skip": skip,
                                "sort": "published_at_desc",
                            }
                            items = self._get(client, f"/{law}/purchases", params)
                            for item in items:
                                summary = self._summary(law, item)
                                if summary is not None:
                                    self._collect(seen, summary)
                            if len(items) < PAGE_SIZE:
                                break
                            skip += PAGE_SIZE
                    except Exception as exc:  # noqa: BLE001 - сбой одного запроса не обнуляет остальные
                        outcome.errors.append(
                            PollError(None, f"Госплан ({self.tariff} тариф), {label}: {exc}")
                        )

        outcome.tenders = list(seen.values())
        return outcome

    def list_history(
        self, date_from: date, *, since: datetime | None = None, on_step=None
    ) -> PollOutcome:
        """Закупки, размещённые с `date_from` по сегодня (09.12.2026, раздел 176: данные — за
        два прошлых года и текущий). Сначала — обычный опрос с `since`, чтобы свежие закупки не
        ждали истории; затем по месяцам `published_after`/`published_before`. Окно, упёршееся
        в предел глубины API (`MAX_SKIP`), делится пополам, пока не уложится. `on_step` —
        после каждого месяца, для хода задачи."""

        outcome = self.list_new_tenders(since)
        seen: dict[str, TenderSummary] = {summary.external_id: summary for summary in outcome.tenders}
        start = datetime.combine(date_from, datetime.min.time(), tzinfo=timezone.utc)
        end = datetime.now(timezone.utc) + timedelta(days=1)
        with self._client() as client:
            month = start
            while month < end:
                following = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
                for law in LAWS:
                    for query in self._queries():
                        label = f"{law} {next(iter(query.values()))}, {month:%m.%Y}"
                        try:
                            self._history_window(client, law, query, month, min(following, end), seen)
                        except Exception as exc:  # noqa: BLE001 - сбой одного окна не обнуляет остальные
                            outcome.errors.append(
                                PollError(None, f"Госплан ({self.tariff} тариф), история {label}: {exc}")
                            )
                if on_step is not None:
                    on_step(f"{month:%m.%Y}")
                month = following

        outcome.tenders = list(seen.values())
        return outcome

    def _history_window(
        self,
        client: httpx.Client,
        law: str,
        query: dict,
        start: datetime,
        end: datetime,
        seen: dict[str, TenderSummary],
    ) -> None:
        skip = 0
        while True:
            params = {
                **query,
                "published_after": start.strftime("%Y-%m-%dT%H:%M:%S"),
                "published_before": end.strftime("%Y-%m-%dT%H:%M:%S"),
                "limit": PAGE_SIZE,
                "skip": skip,
                "sort": "published_at_desc",
            }
            items = self._get(client, f"/{law}/purchases", params)
            for item in items:
                summary = self._summary(law, item)
                if summary is not None:
                    self._collect(seen, summary)
            if len(items) < PAGE_SIZE:
                return
            skip += PAGE_SIZE
            if skip > MAX_SKIP:
                break
        # Окно глубже предела API — пополам (собранное не теряется: `seen` дедуплицирует).
        if end - start <= timedelta(hours=1):
            raise ValueError(f"за час с {start:%d.%m.%Y %H:%M} больше {MAX_SKIP + PAGE_SIZE} закупок")
        middle = start + (end - start) / 2
        self._history_window(client, law, query, start, middle, seen)
        self._history_window(client, law, query, middle, end, seen)

    def get_tender_details(self, external_id: str) -> TenderDetails:
        """Строка закупки из самого Госплана (15.12.2026, раздел 196) — в том же виде, в каком
        её дал опрос; Госплан закупку ещё не знает — выдача ЕИС, как раньше."""

        details = self.purchase_details(external_id)
        if details is not None:
            return details
        from app.adapters.eis import EisAdapter

        return EisAdapter().get_tender_details(external_id)

    def purchase_details(self, number: str) -> TenderDetails | None:
        """Закупка по реестровому номеру (`/fz44/purchases/{n}`, `/fz223/purchases/{n}`); `None` —
        номер не ЕИС или Госплан его не знает."""

        number = str(number or "").strip()
        if not number.isdigit() or len(number) not in (11, 19):
            return None
        law = "fz223" if len(number) == 11 else "fz44"
        with self._client() as client:
            data = self._get_object(client, f"/{law}/purchases/{number}")
        summary = self._summary(law, data) if data else None
        return TenderDetails(**summary.__dict__) if summary is not None else None

    def _get_object(self, client: httpx.Client, path: str, *, expect: type = dict):
        """Один объект API; `None` — Госплан такого не знает (404). Ответ помнится пять минут
        (`_CACHE_TTL`): его просят и перечень документов, и карточка одной проверки."""

        key = (self.base_url, path)
        now = time.monotonic()
        with _PACE_LOCK:
            cached = _CACHE.get(key)
        if cached is not None and now - cached[0] < _CACHE_TTL:
            return cached[1]
        data = self._fetch_object(client, path, expect=expect)
        with _PACE_LOCK:
            moment = time.monotonic()
            for stale in [k for k, (at, _) in _CACHE.items() if moment - at >= _CACHE_TTL]:
                _CACHE.pop(stale, None)
            if len(_CACHE) >= _CACHE_LIMIT:
                for stale in sorted(_CACHE, key=lambda k: _CACHE[k][0])[: _CACHE_LIMIT // 4]:
                    _CACHE.pop(stale, None)
            _CACHE[key] = (moment, data)
        return data

    def _fetch_object(self, client: httpx.Client, path: str, *, expect: type = dict):
        self._throttle()
        response = fetch_with_retry(client, "GET", path, backoff_base=15.0)
        if response.status_code == 404:
            return None
        if response.status_code == 401:
            raise ValueError("Госплан отклонил ключ API (401) — проверьте ключ в «Настройки → Доступы к площадкам»")
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, expect):
            raise ValueError(f"Госплан вернул неожиданный ответ: {str(data)[:200]}")
        return data

    def document_refs(self, number: str) -> list[DocumentRef] | None:
        """Перечень файлов закупки ЕИС со ссылками на хранилище ЕИС (раздел 195). `None` —
        закупки в Госплане нет (новая, ещё не выкачана)."""

        from app.adapters.eis_file_list import gosplan_223_attachments, gosplan_44_attachments, gosplan_44_protocols
        from app.adapters.eis_open_data import latest_notice_44

        with self._client() as client:
            if len(number) == 11:
                data = self._get_object(client, f"/fz223/purchases/{number}")
                # Без документов извещения (`docs`) Госплан знает закупку только по реестру —
                # это «не знаю», а не «файлов нет».
                return gosplan_223_attachments(data) if data and data.get("docs") else None
            # Извещение — из ответа о закупке (его же берёт карточка, раздел 196: один запрос на
            # двоих, `_CACHE`); нет его там — отдельный раздел `/notification`.
            summary = self._get_object(client, f"/fz44/purchases/{number}")
            data = latest_notice_44(summary) if summary else None
            if data is None:
                data = self._get_object(client, f"/fz44/purchases/{number}/notification")
            if not data or not data.get("source"):
                return None
            # Файлы протоколов — печатные формы площадки в хранилище ЕИС (16.12.2026, раздел 199):
            # их читает разбор итогов, а вкладка «Документы» ЕИС показывала их и раньше.
            return [*gosplan_44_attachments(data), *gosplan_44_protocols(summary)]

    def eis_card(self, number: str):
        """Карточка закупки ЕИС из открытых данных (раздел 196, `eis_open_data`). `None` —
        Госплан закупку ещё не знает (извещения выкачиваются в течение двух часов).

        Карточка собирается целиком или не собирается: не ответил хоть один нужный раздел —
        исключение. Карточка без протоколов из-за сбоя выглядела бы для отслеживания как
        «протоколов нет», а следующая — как «опубликованы протоколы»."""

        from app.adapters import eis_open_data

        with self._client() as client:
            if len(number) == 11:
                data = self._get_object(client, f"/fz223/purchases/{number}")
                if not data or not data.get("docs"):
                    return None
                # Договоры заключают после итогов: раньше этапа «Закупка завершена» их нет.
                contracts = (
                    self._get(client, "/fz223/contracts", {"purchase_number": number, "limit": PAGE_SIZE})
                    if data.get("stage") == 3
                    else None
                )
                return eis_open_data.card_223(data, contracts)
            if len(number) != 19:
                return None
            # Ответ о закупке 44-ФЗ несёт и извещение, и протоколы (`docs`; сверено 15.12.2026 на
            # 0818500000826003930 — совпадают с `/notification` и `/protocols` байт в байт),
            # поэтому отдельно спрашиваются только разъяснения и договоры.
            summary = self._get_object(client, f"/fz44/purchases/{number}")
            if not summary:
                return None
            notification = None
            if eis_open_data.latest_notice_44(summary) is None:
                notification = self._get_object(client, f"/fz44/purchases/{number}/notification")
                if not notification or not notification.get("source"):
                    return None
            # Разъяснения — список документов (пустой, если их нет).
            clarifications = self._get_object(client, f"/fz44/purchases/{number}/clarifications", expect=list)
            # Договоры заключают после итогов: раньше этапа «Определение поставщика завершено» их нет.
            contracts = (
                self._get(client, "/fz44/contracts", {"purchase_number": number, "limit": PAGE_SIZE})
                if summary.get("stage") == 3
                else None
            )
            return eis_open_data.card_44(summary, notification, None, clarifications, contracts)

    def winner_contract(self, number: str, ours: frozenset[str] | set[str] = frozenset()) -> dict | None:
        """Договор по закупке ЕИС — для раздела «Завершённые» и Bitrix24 (16.12.2026, раздел 199):
        реестр договоров ЕИС закрыт проверкой браузера, а в открытых данных договоры есть.

        Договоров несколько (лоты, рамочные) — берётся наш, если мы среди поставщиков (у 44-ФЗ
        ИНН поставщиков есть уже в списке), иначе первый по времени размещения, у которого
        поставщик указан; карточек — не больше `_WINNER_CARDS` (у 44-ФЗ карточка весит мегабайты).
        У 223-ФЗ поставщика в открытых данных не бывает — смотрится одна карточка.

        Поставщика ни у одного нет — возвращается первый договор без поставщика (19.12.2026, раздел
        231): факт заключения, номер, дата, цена и срок исполнения нужны и без него (сделка 2092).
        `None` — договора нет (ещё не заключён)."""

        from app.adapters import eis_open_data

        number = str(number or "").strip()
        if not number.isdigit() or len(number) not in (11, 19):
            return None
        law = "223" if len(number) == 11 else "44"
        without_supplier: dict | None = None
        with self._client() as client:
            items = eis_open_data.live_contracts(
                self._get(client, f"/fz{law}/contracts", {"purchase_number": number, "limit": PAGE_SIZE})
            )
            items = [item for item in items if str(item.get("purchase_number") or number) == number]
            mine = [item for item in items if set(map(str, item.get("suppliers") or [])) & set(ours)]
            limit = _WINNER_CARDS if law == "44" else 1
            for item in [*mine, *(item for item in items if item not in mine)][:limit]:
                # Без `_CACHE`: карточку договора больше никто не спросит, а весит она мегабайты.
                card = self._fetch_object(client, f"/fz{law}/contracts/{item['reg_num']}")
                found = eis_open_data.contract_winner(item, card, law=law)
                if found.get("supplier"):
                    return found
                without_supplier = without_supplier or found
        return without_supplier

    def customer_history(
        self, inn: str, *, since: date, until: date, classifier: str | None
    ) -> list[dict]:
        """Закупки заказчика за период из открытых данных ЕИС (19.12.2026, раздел 231).

        Раньше история заказчика (п. 7 перечня Bitrix24, внешний запрос по ИНН и ОКПД2) читалась
        поиском и карточками на сайте ЕИС, а они с 11.12.2026 закрыты «Проверкой браузера»
        (раздел 195): запрос падал, и Bitrix24 получал ошибку без пояснения. Госплан ищет закупки
        по ИНН заказчика (`customer`, только 10 цифр — организация) и началу кода ОКПД2
        (`classifier`), а договоры заказчика за тот же период дают итоговую цену и, у 44-ФЗ, ИНН
        поставщика. Один ответ — до `PAGE_SIZE` закупок по каждому закону; упёрлись в предел —
        в строке `truncated`. Исключение — Госплан не ответил."""

        inn = str(inn or "").strip()
        if not inn.isdigit() or len(inn) != 10:
            raise ValueError("Открытые данные ЕИС ищут заказчика только по ИНН организации (10 цифр)")
        after = datetime(since.year, since.month, since.day).strftime("%Y-%m-%dT%H:%M:%S")
        before = (datetime(until.year, until.month, until.day) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")
        out: list[dict] = []
        with self._client() as client:
            for law in ("223", "44"):
                params: dict = {"customer": inn, "published_after": after, "published_before": before,
                                "limit": PAGE_SIZE, "sort": "published_at_desc"}
                if classifier:
                    params["classifier"] = classifier
                purchases = self._get(client, f"/fz{law}/purchases", params)
                if not purchases:
                    continue
                contract_params: dict = {"customer": inn, "published_after": after, "limit": PAGE_SIZE}
                if classifier:
                    contract_params["classifier"] = classifier
                by_purchase: dict[str, list[dict]] = {}
                for contract in _live_contracts(self._get(client, f"/fz{law}/contracts", contract_params)):
                    by_purchase.setdefault(str(contract.get("purchase_number") or ""), []).append(contract)
                for item in purchases:
                    row = _history_row(item, law, by_purchase.get(str(item.get("purchase_number") or ""), []))
                    if row is not None:
                        row["truncated"] = len(purchases) >= PAGE_SIZE
                        out.append(row)
        return out

    def complaints(self, number: str) -> list[dict] | None:
        """Жалобы по закупке 44-ФЗ из открытых данных ЕИС (раздел 231): реестр жалоб на сайте ЕИС
        закрыт проверкой браузера. `None` — источника нет: жалобы по 223-ФЗ в открытых данных ЕИС
        не публикуются. Исключение — Госплан не ответил."""

        number = str(number or "").strip()
        if not number.isdigit() or len(number) != 19:
            return None
        with self._client() as client:
            items = self._get(client, f"/fz44/purchases/{number}/complaints", {"limit": PAGE_SIZE})
        return [entry for item in items if (entry := _complaint_entry(item, number)) is not None]

    def download_documents(
        self, external_id: str, source_url: str | None = None
    ) -> list[DocumentRef]:
        from app.adapters.eis import EisAdapter

        return EisAdapter().download_documents(external_id, source_url)



# --- история заказчика и жалобы из открытых данных (19.12.2026, раздел 231) -----------------------

# Этап закупки (`stage`) — подписью, как на сайте ЕИС.
_STAGE_LABELS = {1: "Подача заявок", 2: "Работа комиссии", 3: "Закупка завершена", 4: "Закупка отменена"}


def _live_contracts(items: list[dict]) -> list[dict]:
    from app.adapters import eis_open_data

    return eis_open_data.live_contracts(items)


def _history_row(item: dict, law: str, contracts: list[dict]) -> dict | None:
    """Закупка заказчика строкой истории: поля прежней истории с сайта ЕИС (`eis_registry_service`),
    итог — по договорам этой закупки: сумма цен договоров и ИНН поставщика (у 44-ФЗ он есть уже
    в списке договоров; у 223-ФЗ поставщика в открытых данных нет)."""

    number = str(item.get("purchase_number") or "").strip()
    if not number:
        return None
    try:
        stage = int(item.get("stage"))
    except (TypeError, ValueError):
        stage = None
    codes = [str(code) for code in item.get("okpd2") or [] if code]
    published = _parse_datetime(item.get("published_at"))
    price = _parse_price(item.get("max_price"))
    prices = [_parse_price(contract.get("price")) for contract in contracts]
    suppliers = list(dict.fromkeys(str(inn) for contract in contracts for inn in contract.get("suppliers") or [] if inn))
    return {
        "number": number,
        "law": law,
        "title": (item.get("object_info") or "").strip() or None,
        "status": _STAGE_LABELS.get(stage),
        "stage": stage,
        "price": float(price) if price is not None else None,
        "published": published.astimezone(_MSK).date().isoformat() if published else None,
        "url": (_EIS_223_URL if law == "223" else _EIS_SEARCH_URL).format(number=number),
        "okpd2": "; ".join(dict.fromkeys(codes)) or None,
        "final_price": float(sum(prices, Decimal("0"))) if contracts and all(p is not None for p in prices) else None,
        "winner": None,
        "winner_inn": suppliers[0] if len(suppliers) == 1 else None,
        "contract_numbers": [str(contract.get("reg_num")) for contract in contracts if contract.get("reg_num")],
        "source": "EIS_OPEN_DATA",
    }


# Состояние жалобы 44-ФЗ в открытых данных — код `state` (0–4). Что значит каждый код, Госплан не
# описывает, а проверить на живых ответах 19.12.2026 не удалось (бесплатный контур отвечал 429).
# Поэтому код хранится как есть (`state_code`), а подпись состояния не выдумывается: «статус не
# указан» отправляет строку «Обжалование, приостановка…» на проверку человеку — это безопаснее,
# чем по догадке назвать жалобу рассмотренной.


def _first(node: dict, *keys: str):
    for key in keys:
        value = node.get(key)
        if value not in (None, "", [], {}):
            return value
    return None


def _complaint_entry(item: dict, number: str) -> dict | None:
    """Жалоба из открытых данных в виде записи реестра жалоб (`eis_registries.parse_complaint_entry`):
    номер, состояние, даты, заявитель и орган контроля, если они есть в ответе."""

    if not isinstance(item, dict):
        return None
    reg = _first(item, "reg_number", "complaint_number", "number")
    if not reg:
        return None
    try:
        state = int(item.get("state"))
    except (TypeError, ValueError):
        state = None
    published = _parse_datetime(_first(item, "published_at", "doc_created_at"))
    applicant = _first(item, "applicant", "applicant_name", "complainant")
    body = _first(item, "control_authority", "kno", "control_body")
    url = f"https://zakupki.gov.ru/epz/complaint/card/complaint-information.html?complaintNumber={reg}"
    return {
        "number": str(reg),
        "status": _first(item, "status"),
        "state_code": state,
        "outcome": _first(item, "result", "decision"),
        "prescription": None,
        "control_body": body if isinstance(body, str) else (_first(body, "fullName", "name") if isinstance(body, dict) else None),
        "subject": None,
        "applicant": applicant if isinstance(applicant, str) else (_first(applicant, "fullName", "name") if isinstance(applicant, dict) else None),
        "received": None,
        "placed": published.astimezone(_MSK).date().isoformat() if published else None,
        "decision_number": None,
        "decision_date": None,
        "url": url,
        "text": f"Жалоба № {reg} по закупке № {number}",
        "source": "EIS_OPEN_DATA",
    }
