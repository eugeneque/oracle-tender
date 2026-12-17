"""Канал «Тендерплан» (решение 30.09.2026): разбор выдачи и отдельность каналов.

Без сети: форма ответа взята из OpenAPI Тендерплана (tenderplan.ru/api/doc/, 30.09.2026).
"""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select

from app.adapters.tenderplan import TenderplanAdapter, tenderplan_id
from app.models.source import FEED_PATTERN, SEPARATE_FEED_SOURCE_TYPES, Source
from app.models.tender import Tender
from app.services.tender_service import feed_condition_for, poll_source
from tests.test_sources import _StubRegistryAdapter, _unique_registry_number

ITEM_44 = {
    "_id": "66f9a1c2e4b0a1b2c3d4e5f6",
    "number": "0711200005826000190",
    "orderName": "Поставка счетчиков электрической энергии",
    "type": 1,
    "placingWay": 3,
    "status": 1,
    "maxPrice": 80426,
    "currency": "RUB",
    "publicationDateTime": 1790596220000,
    "submissionCloseDateTime": 1791259200000,
    "customers": [{"guid": "x", "name": "ГБУЗ «Больница»", "region": "16", "inn": "1603000000"}],
    "region": 16,
}

ITEM_COMMERCIAL = {
    "_id": "518651_1",
    "number": "7966374",
    "orderName": "Счетчики учёта электроэнергии",
    "type": 17,
    "placingWay": 0,
    "status": 2,
    "maxPrice": 120000.5,
    "customers": [],
    "region": 47,
}


def _adapter() -> TenderplanAdapter:
    adapter = TenderplanAdapter(api_key="token")
    adapter._placing_ways = {0: "Иной способ", 3: "Открытый аукцион в электронной форме"}
    adapter._types = {1: "44-ФЗ", 17: "ТЭК-Торг"}
    return adapter


def test_eis_tender_is_stored_under_registry_number():
    """Закупка ЕИС — под реестровым номером: карточка и документы берутся адаптером ЕИС."""

    summary = _adapter()._summary(ITEM_44)

    assert summary.external_id == summary.registry_number == "0711200005826000190"
    assert tenderplan_id(summary.external_id) is None
    assert summary.title == "Поставка счетчиков электрической энергии"
    assert summary.price == Decimal("80426.00")
    assert summary.status == "collecting_bids"
    assert summary.procurement_method == "Открытый аукцион в электронной форме (44-ФЗ)"
    assert summary.customer_name == "ГБУЗ «Больница»"
    assert summary.customer_inn == "1603000000"
    assert summary.application_end == datetime.fromtimestamp(1791259200, tz=timezone.utc)
    assert summary.region_code == "16"
    assert "zakupki.gov.ru" in summary.source_url


def test_commercial_tender_keeps_tenderplan_id():
    """У коммерческой площадки номера ЕИС нет — документы берутся из API Тендерплана."""

    summary = _adapter()._summary(ITEM_COMMERCIAL)

    assert summary.external_id == "tp-518651_1"
    assert tenderplan_id(summary.external_id) == "518651_1"
    assert summary.registry_number == "7966374"
    assert summary.status == "evaluation"
    assert summary.procurement_method == "Иной способ (ТЭК-Торг)"
    assert summary.region_code == "47"
    assert summary.customer_name is None


def test_currency_code_is_upper_case():
    """17.12.2026, боевой: Тендерплан отдаёт «rub», и у 35 тыс. закупок НДС не считался («Валюта закупки
    не RUB»), а в списке вместо «₽» стояло «rub». Код валюты приводится при разборе любой площадки."""

    from app.services.price_vat_service import vat22

    assert _adapter()._summary({**ITEM_44, "currency": "rub"}).currency == "RUB"
    assert _adapter()._summary({**ITEM_44, "currency": "eur"}).currency == "EUR"
    assert _adapter()._summary({**ITEM_44, "currency": None}).currency == "RUB"
    reason = vat22(Tender(currency=_adapter()._summary({**ITEM_44, "currency": "rub"}).currency, price_vat=None))[
        "review_reason"
    ]
    assert reason != "Валюта закупки не RUB — автоматический расчёт НДС не выполняется"


def test_token_goes_to_bearer_header():
    adapter = TenderplanAdapter()

    class _Credential:
        password = " pat-token "
        username = "user"

    adapter.use_credentials([_Credential()])
    assert adapter._client().headers["Authorization"] == "Bearer pat-token"


def test_tenderplan_without_token_explains_itself(monkeypatch):
    adapter = TenderplanAdapter()
    monkeypatch.setattr(adapter, "use_credentials", lambda credentials: None)

    outcome = adapter.list_new_tenders(None)

    assert outcome.tenders == []
    assert "токен" in outcome.errors[0].message


def test_feeds_cover_new_channels():
    assert "tenderplan" in SEPARATE_FEED_SOURCE_TYPES
    assert "tenderplan" in FEED_PATTERN
    # Селдон убран 08.10.2026 — канал с таким именем больше не принимается.
    assert "seldon" not in SEPARATE_FEED_SOURCE_TYPES
    assert "seldon" not in FEED_PATTERN


def test_each_external_feed_is_separate(monkeypatch):
    """Одна закупка из ЕИС, Госплана и Тендерплана — три строки, по одной в своём канале."""

    import app.services.tender_service as tender_service_module
    from app.db.session import SessionLocal
    from app.models.tender import Tender

    registry_number = _unique_registry_number()
    db = SessionLocal()
    try:
        sources = [
            Source(
                key=f"stub_{type_}_{uuid.uuid4().hex[:8]}",
                name=f"Тестовый {type_}",
                url="https://example.test",
                type=type_,
                adapter_key="stub",
                adapter_status="implemented",
            )
            for type_ in ("eis", "gosplan", "tenderplan")
        ]
        db.add_all(sources)
        db.commit()

        monkeypatch.setattr(
            tender_service_module,
            "get_adapter",
            lambda key, **kwargs: _StubRegistryAdapter(registry_number, title="Поставка ПУ"),
        )
        results = [poll_source(db, source) for source in sources]

        def count(feed):
            return db.scalar(
                select(func.count())
                .select_from(Tender)
                .where(Tender.registry_number == registry_number, feed_condition_for(feed))
            )

        assert [result.created for result in results] == [1, 1, 1]
        assert count("standard") == 1
        assert count("gosplan") == 1
        assert count("tenderplan") == 1
    finally:
        db.close()


class _FakeTenderplan(TenderplanAdapter):
    """Отвечает вместо API: ключи аккаунта и по одной странице выдачи на каждый путь."""

    def __init__(self, keys):
        super().__init__(api_key="token", classifiers=("26.51.63",), words=())
        self.keys = keys
        self.paths: list[str] = []

    def _load_dictionaries(self, client):
        pass

    def _request(self, client, method, path, **kwargs):
        self.paths.append(path)
        if path == "/api/keys/getall":
            if isinstance(self.keys, Exception):
                raise self.keys
            return self.keys
        page = (kwargs.get("params") or {}).get("page", 0)
        if page > 0:
            return {"tenders": []}
        if path == "/api/tenders/v2/getlist":
            return {"tenders": [ITEM_44]}
        return {"count": 1, "tenders": [ITEM_COMMERCIAL]}


def test_account_keys_drive_collection():
    """Ключи в аккаунте есть — берётся выдача по ним, свой поиск не нужен."""

    adapter = _FakeTenderplan(keys=[{"_id": "k1", "name": "sova"}])
    outcome = adapter.list_new_tenders(None)

    assert [t.external_id for t in outcome.tenders] == ["0711200005826000190"]
    assert "/api/search/v2/list" not in adapter.paths
    assert outcome.errors == []


def test_without_keys_adapter_searches_itself():
    adapter = _FakeTenderplan(keys=[])
    outcome = adapter.list_new_tenders(None)

    assert [t.external_id for t in outcome.tenders] == ["tp-518651_1"]
    assert "/api/tenders/v2/getlist" not in adapter.paths


class _HistoryTenderplan(_FakeTenderplan):
    """Поиск для истории: в актуальных — свежая закупка, в архиве — свежая и старше начала
    периода. `capped` — набор без регионов «упирается» в предел страниц (каждая страница полная
    и свежая), а по региону отдаёт одну закупку."""

    def __init__(self, keys, *, capped: bool = False):
        super().__init__(keys)
        self.capped = capped
        self.calls: list[tuple[str, dict, dict | None]] = []
        now = datetime.now(timezone.utc)
        self.fresh_ms = int((now - timedelta(days=10)).timestamp() * 1000)
        self.old_ms = int((now - timedelta(days=900)).timestamp() * 1000)

    def _request(self, client, method, path, **kwargs):
        params = dict(kwargs.get("params") or {})
        body = kwargs.get("json")
        self.calls.append((path, params, body))
        if path == "/api/keys/getall":
            return self.keys
        if path == "/api/tools/regions/list":
            return [{"_id": 1, "name": "Адыгея"}, {"_id": 77, "name": "Москва"}]
        page = params.get("page", 0)
        if path == "/api/tenders/v2/getlist":
            return {"tenders": [ITEM_COMMERCIAL] if page == 0 else []}
        key = (body or {}).get("key") or {}
        result_set = params.get("set")
        if self.capped and not key.get("regions"):
            return {
                "count": 10_000,
                "tenders": [
                    {**ITEM_COMMERCIAL, "_id": f"{result_set}-{page}-{n}", "publicationDateTime": self.fresh_ms}
                    for n in range(50)
                ],
            }
        if page > 0:
            return {"tenders": []}
        suffix = f"-r{key['regions'][0]}" if key.get("regions") else ""
        if result_set == "closed":
            return {
                "count": 2,
                "tenders": [
                    {**ITEM_COMMERCIAL, "_id": f"fresh{suffix}", "publicationDateTime": self.fresh_ms},
                    {**ITEM_COMMERCIAL, "_id": f"old{suffix}", "publicationDateTime": self.old_ms},
                ],
            }
        return {"count": 1, "tenders": [{**ITEM_COMMERCIAL, "_id": f"act{suffix}", "publicationDateTime": self.fresh_ms}]}

    def searches(self):
        return [(params, body) for path, params, body in self.calls if path == "/api/search/v2/list"]


def test_history_searches_by_key_conditions_in_actual_and_archive():
    """Раздел 171 (09.12.2026): выдача по ключам Тендерплана заполнена задним числом только с
    10.03.2026, поэтому история — поиском по условиям ключа: актуальные и архив, от новых к
    старым; служебные поля ключа в поиск не уходят, закупки старше периода не сохраняются."""

    from datetime import date

    key = {"_id": "k1", "name": "ВВ", "firmId": "f", "createdAt": 1, "words": [{"word": "КРУ"}], "regions": []}
    adapter = _HistoryTenderplan(keys=[key])
    steps = []
    outcome = adapter.list_history(date.today() - timedelta(days=60), on_step=steps.append)

    ids = {t.external_id for t in outcome.tenders}
    # tp-518651_1 — из обычной выдачи по ключам: она идёт первой, свежее не ждёт истории.
    assert ids == {"tp-act", "tp-fresh", "tp-518651_1"}
    searches = adapter.searches()
    assert {params["set"] for params, _ in searches} == {"actual", "closed"}
    assert all(params["submissionStartDateTime"] == -1 for params, _ in searches)
    assert all(set(body["key"]) == {"words", "regions"} for _, body in searches)
    assert [path for path, _, _ in adapter.calls].count("/api/tenders/v2/getlist") == 2  # стр. 0 и пустая 1
    assert len(steps) == 2 and "архив" in steps[1]
    assert not outcome.errors


def test_history_splits_capped_key_by_region(monkeypatch):
    """Поиск отдаёт не больше 10 000 закупок — упёрлись раньше начала периода, тот же ключ
    проходится по регионам."""

    from datetime import date

    from app.adapters import tenderplan

    monkeypatch.setattr(tenderplan, "SEARCH_PAGE_LIMIT", 3)
    adapter = _HistoryTenderplan(keys=[{"_id": "k1", "words": [{"word": "КРУ"}]}], capped=True)
    outcome = adapter.list_history(date.today() - timedelta(days=60))

    ids = {t.external_id for t in outcome.tenders}
    assert {"tp-act-r1", "tp-act-r77", "tp-fresh-r1", "tp-fresh-r77"} <= ids
    assert "tp-old-r1" not in ids
    regional = [body["key"]["regions"] for _, body in adapter.searches() if body["key"].get("regions")]
    assert sorted(map(tuple, regional)) == [(1,), (1,), (77,), (77,)]
    # Предел виден по одной последней странице — весь ключ впустую не листается.
    whole = [params["page"] for params, body in adapter.searches() if not body["key"].get("regions")]
    assert whole == [2, 2]
    assert not outcome.errors


def test_history_goes_by_region_when_last_page_times_out(monkeypatch):
    """Последняя страница большого ключа не ответила — сразу по регионам, без ошибки."""

    from datetime import date

    import httpx

    from app.adapters import tenderplan

    monkeypatch.setattr(tenderplan, "SEARCH_PAGE_LIMIT", 3)
    adapter = _HistoryTenderplan(keys=[{"_id": "k1", "words": [{"word": "КРУ"}]}])
    plain = adapter._request

    def slow_last_page(client, method, path, **kwargs):
        body = kwargs.get("json") or {}
        if path == "/api/search/v2/list" and kwargs["params"]["page"] == 2 and not body["key"].get("regions"):
            raise httpx.ReadTimeout("The read operation timed out")
        return plain(client, method, path, **kwargs)

    adapter._request = slow_last_page
    outcome = adapter.list_history(date.today() - timedelta(days=60))

    assert {"tp-act-r1", "tp-act-r77", "tp-fresh-r77"} <= {t.external_id for t in outcome.tenders}
    assert not outcome.errors


def test_history_stops_when_search_is_down():
    """Поиск лёг целиком (09.12.2026: 500 и таймауты на любом ключе) — после двух ключей подряд
    история откладывается, а свежая выдача по ключам всё равно собрана."""

    from datetime import date

    import httpx

    keys = [{"_id": f"k{n}", "name": f"Ключ {n}", "words": [{"word": "КРУ"}]} for n in range(5)]
    adapter = _HistoryTenderplan(keys=keys)
    plain = adapter._request

    def search_down(client, method, path, **kwargs):
        if path == "/api/search/v2/list":
            adapter.calls.append((path, dict(kwargs.get("params") or {}), kwargs.get("json")))
            raise httpx.HTTPStatusError("HTTP 500", request=None, response=None)
        return plain(client, method, path, **kwargs)

    adapter._request = search_down
    outcome = adapter.list_history(date.today() - timedelta(days=60))

    assert "tp-518651_1" in {t.external_id for t in outcome.tenders}
    assert outcome.errors and "следующем опросе" in outcome.errors[-1].message
    # Два шага по одной пробной странице и одной странице первого региона, не все 10 шагов.
    assert len(adapter.searches()) <= 4


def test_history_without_keys_uses_own_queries():
    """Без ключей аккаунта — свой поиск по словам профиля, тоже с архивом."""

    from datetime import date

    adapter = _HistoryTenderplan(keys=[])
    outcome = adapter.list_history(date.today() - timedelta(days=60))

    assert {"tp-act", "tp-fresh"} <= {t.external_id for t in outcome.tenders}
    assert "closed" in {params["set"] for params, _ in adapter.searches()}


def test_poll_backfills_history_once_then_goes_incremental(monkeypatch):
    """Раздел 171: сбор сам покрывает период с `history_target()` — без кнопок. Первый опрос
    проходит историю по месяцам и запоминает `history_from`; следующий — обычный, от прошлого."""

    from app.db.session import SessionLocal
    from app.services import tender_service

    db = SessionLocal()
    source = Source(
        key=f"tp_hist_{uuid.uuid4().hex[:6]}",
        name="Тендерплан (история)",
        url="https://tenderplan.ru",
        type="tenderplan",
        adapter_key="tenderplan",
    )
    db.add(source)
    db.commit()
    try:
        adapter = _HistoryTenderplan(keys=[{"_id": "k1"}])
        monkeypatch.setattr(tender_service, "get_adapter", lambda *a, **k: adapter)
        monkeypatch.setattr(
            "app.services.credentials_service.get_credentials_for_source", lambda *a, **k: []
        )
        steps = []
        first = poll_source(db, source, on_step=steps.append)
        db.refresh(source)
        assert source.history_from == tender_service.history_target()
        assert steps and first.created >= 2

        adapter.calls.clear()
        poll_source(db, source)
        assert [path for path, _, _ in adapter.calls if path == "/api/tenders/v2/getlist"]
        assert not adapter.searches()
    finally:
        db.rollback()
        db.execute(Tender.__table__.delete().where(Tender.source_id == source.id))
        db.delete(source)
        db.commit()
        db.close()


def test_failed_history_is_retried(monkeypatch):
    """Без токена история не засчитывается — следующий опрос попробует снова."""

    from app.db.session import SessionLocal
    from app.services import tender_service

    db = SessionLocal()
    source = Source(
        key=f"tp_hist_{uuid.uuid4().hex[:6]}",
        name="Тендерплан (без токена)",
        url="https://tenderplan.ru",
        type="tenderplan",
        adapter_key="tenderplan",
    )
    db.add(source)
    db.commit()
    try:
        adapter = TenderplanAdapter(api_key=None)
        adapter._ensure_token = lambda: (_ for _ in ()).throw(
            __import__("app.adapters.tenderplan", fromlist=["x"]).TenderplanNoTokenError("нет токена")
        )
        monkeypatch.setattr(tender_service, "get_adapter", lambda *a, **k: adapter)
        monkeypatch.setattr(
            "app.services.credentials_service.get_credentials_for_source", lambda *a, **k: []
        )
        result = poll_source(db, source)
        db.refresh(source)
        assert result.errors == 1 and result.first_error == "нет токена"
        assert source.history_from is None
    finally:
        db.delete(source)
        db.commit()
        db.close()


def test_lots_of_one_procedure_get_numbers_and_stay_in_all_feed(monkeypatch):
    """Лоты процедуры не из ЕИС (10.12.2026, RAD260047485 — шесть трансформаторов РусГидро):
    Тендерплан отдаёт их отдельными закупками с общим номером. Каждый лот — своя строка с
    номером «RAD… (N)» по порядку Тендерплана, даже если история принесла их вразнобой, и в
    канале «Все» они не склеиваются в одну."""

    import app.services.tender_service as tender_service_module
    from app.adapters.base import PollOutcome, SourceAdapter
    from app.db.session import SessionLocal

    number = f"RAD{uuid.uuid4().int % 10**9:09d}"
    adapter = _adapter()
    lots = [
        adapter._summary({**ITEM_COMMERCIAL, "_id": f"6935aa00000000000000000{index}",
                          "number": number, "orderName": f"Трансформатор, лот {index}"})
        for index in (1, 2, 3)
    ]

    class _Lots(SourceAdapter):
        source_key = "stub_lots"

        def __init__(self, batch):
            self.batch = batch

        def list_new_tenders(self, since):
            return PollOutcome(tenders=self.batch, errors=[])

        def get_tender_details(self, external_id):
            raise NotImplementedError

        def download_documents(self, external_id, target_dir):
            raise NotImplementedError

    db = SessionLocal()
    source = Source(
        key=f"stub_tp_{uuid.uuid4().hex[:8]}",
        name=f"Тестовый Тендерплан {uuid.uuid4().hex[:6]}",
        url="https://example.test",
        type="tenderplan",
        adapter_key="stub",
        adapter_status="implemented",
    )
    db.add(source)
    db.commit()
    try:
        # Сначала третий лот, потом первые два — как при истории от новых к старым.
        for batch in ([lots[2]], [lots[0], lots[1]]):
            monkeypatch.setattr(tender_service_module, "get_adapter", lambda key, b=batch, **kw: _Lots(b))
            poll_source(db, source)

        rows = db.scalars(
            select(Tender).where(Tender.source_id == source.id).order_by(Tender.lot_no)
        ).all()
        assert [(row.title, row.lot_no) for row in rows] == [
            ("Трансформатор, лот 1", 1),
            ("Трансформатор, лот 2", 2),
            ("Трансформатор, лот 3", 3),
        ]
        assert [row.display_number for row in rows] == [f"{number} ({i})" for i in (1, 2, 3)]
        in_all = db.scalar(
            select(func.count()).select_from(Tender).where(
                Tender.registry_number == number, feed_condition_for("all")
            )
        )
        assert in_all == 3

        # Excel — тот же номер с лотом, по строке на лот (колонка «Номер закупки»).
        from io import BytesIO

        from openpyxl import load_workbook

        from app.services.export_service import build_tenders_workbook
        from app.services.tender_service import TenderFilters

        content, count = build_tenders_workbook(
            db, TenderFilters(feed="all", search=number), sort_by="title", descending=False
        )
        sheet = load_workbook(BytesIO(content)).active
        header_row = next(
            row for row in sheet.iter_rows() if any(cell.value == "Номер закупки" for cell in row)
        )
        column = next(cell.column for cell in header_row if cell.value == "Номер закупки")
        numbers = [
            sheet.cell(row=row, column=column).value
            for row in range(header_row[0].row + 1, sheet.max_row + 1)
            if sheet.cell(row=row, column=column).value
        ]
        assert count == 3
        assert numbers == [f"{number} ({i})" for i in (1, 2, 3)]
    finally:
        db.rollback()
        db.execute(Tender.__table__.delete().where(Tender.source_id == source.id))
        db.delete(source)
        db.commit()
        db.close()


def test_single_record_has_no_lot_number():
    from app.models.tender import Tender as TenderModel

    row = TenderModel(external_id="tp-1", registry_number="RAD1", title="x")
    assert row.display_number == "RAD1"
    row.lot_no = 4
    assert row.display_number == "RAD1 (4)"
    assert TenderModel(external_id="tp-2", title="x").display_number == "tp-2"
