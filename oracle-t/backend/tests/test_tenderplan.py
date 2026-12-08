"""Канал «Тендерплан» (решение 30.09.2026): разбор выдачи и отдельность каналов.

Без сети: форма ответа взята из OpenAPI Тендерплана (tenderplan.ru/api/doc/, 30.09.2026).
"""

import uuid
from datetime import datetime, timezone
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
    """Выдача по ключам за окно: отдаёт по закупке на окно и запоминает параметры запросов."""

    def __init__(self, keys):
        super().__init__(keys)
        self.calls: list[tuple[str, dict, dict | None]] = []

    def _request(self, client, method, path, **kwargs):
        params = dict(kwargs.get("params") or {})
        self.calls.append((path, params, kwargs.get("json")))
        if path == "/api/keys/getall":
            return self.keys
        if params.get("page", 0) > 0:
            return {"tenders": []}
        if path == "/api/tenders/v2/getlist":
            start = params["fromPublicationDateTime"]
            return {"tenders": [{**ITEM_COMMERCIAL, "_id": f"w{start}", "publicationDateTime": start}]}
        # Архив без ключей: две закупки — свежая и старше начала периода.
        if params.get("set") == "closed":
            return {
                "count": 2,
                "tenders": [
                    {**ITEM_COMMERCIAL, "_id": "fresh", "publicationDateTime": self.fresh_ms},
                    {**ITEM_COMMERCIAL, "_id": "old", "publicationDateTime": self.old_ms},
                ],
            }
        return {"count": 1, "tenders": [ITEM_COMMERCIAL]}


def test_history_walks_keys_month_by_month():
    """Догрузка истории (08.12.2026): окна по месяцу с обеими границами даты публикации — один
    запрос за год упёрся бы в предел страниц."""

    from datetime import date, timedelta

    adapter = _HistoryTenderplan(keys=[{"_id": "k1"}])
    windows = []
    date_from = date.today() - timedelta(days=100)
    outcome = adapter.list_history(date_from, on_window=lambda a, b, n: windows.append((a, b, n)))

    getlist = [params for path, params, _ in adapter.calls if path == "/api/tenders/v2/getlist" and params["page"] == 0]
    assert len(getlist) == 4  # 100 дней — четыре окна по 31 дню
    assert all("toPublicationDateTime" in params for params in getlist)
    # Окна стыкуются: конец одного — начало следующего.
    for prev, nxt in zip(getlist, getlist[1:]):
        assert prev["toPublicationDateTime"] == nxt["fromPublicationDateTime"]
    first = datetime.fromtimestamp(getlist[0]["fromPublicationDateTime"] / 1000, tz=timezone.utc)
    assert first.date() == date_from
    assert windows[0][0] == date_from and windows[-1][1] == date.today()
    assert len(outcome.tenders) == 4
    assert "/api/search/v2/list" not in [path for path, _, _ in adapter.calls]


def test_history_without_keys_reads_archive_until_period_start():
    """Без ключей — свой поиск по актуальным и по архиву; архив обрывается на закупках старше
    начала периода, а сами они не сохраняются."""

    from datetime import date, timedelta

    adapter = _HistoryTenderplan(keys=[])
    now = datetime.now(timezone.utc)
    adapter.fresh_ms = int((now - timedelta(days=10)).timestamp() * 1000)
    adapter.old_ms = int((now - timedelta(days=400)).timestamp() * 1000)
    outcome = adapter.list_history(date.today() - timedelta(days=60))

    ids = {t.external_id for t in outcome.tenders}
    assert "tp-fresh" in ids and "tp-old" not in ids
    closed = [params for path, params, _ in adapter.calls if params.get("set") == "closed"]
    assert closed and all(params["submissionStartDateTime"] == -1 for params in closed)
    # Страница архива оказалась не целиком старой — но выдача кончилась на ней (count = 2).
    assert len(closed) == 1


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
        windows = []
        first = poll_source(db, source, on_window=lambda a, b, n: windows.append(a))
        db.refresh(source)
        target = tender_service.history_target()
        assert source.history_from == target
        assert windows[0] == target and len(windows) >= 12
        assert first.created >= 12

        adapter.calls.clear()
        poll_source(db, source)
        getlist = [params for path, params, _ in adapter.calls if path == "/api/tenders/v2/getlist"]
        assert getlist and all("toPublicationDateTime" not in params for params in getlist)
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
