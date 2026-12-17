"""Переключатель ИИ-провайдера (18.09.2026): YandexGPT ↔ DeepSeek / Qwen через RouterAI.

Живой шлюз в тестах не зовём — проверяется логика вокруг: кто вправе переключать, что
нельзя включить ненастроенного провайдера, что ключ не утекает наружу, и что диспетчер
`ai_client.run_structured` действительно отправляет запрос выбранному клиенту, а не обоим.
"""

import uuid

import pydantic

from app.models.user import User
from app.services import ai_client, ai_provider_service


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_regular_user_token(client, admin_token, role: str = "user") -> str:
    username = f"aiprov_{uuid.uuid4().hex[:8]}"
    resp = client.post(
        "/users",
        json={"username": username, "password": "SomePass123", "full_name": "T", "role": role},
        headers=_auth_headers(admin_token),
    )
    assert resp.status_code == 201, resp.text
    login = client.post("/auth/login", json={"username": username, "password": "SomePass123"})
    return login.json()["access_token"]


def _reset(client, headers) -> None:
    # Обе таблицы — синглтоны, тестовая БД между запусками не пересоздаётся.
    client.patch("/integrations/yandex-ai-studio", json={"api_key": "", "folder_id": ""}, headers=headers)
    client.patch("/integrations/routerai", json={"api_key": "", "deepseek_model": "", "qwen_model": "", "base_url": ""}, headers=headers)


def test_status_visible_to_any_user_but_switch_is_admin_only(client, admin_token):
    headers = _auth_headers(admin_token)
    user_headers = _auth_headers(_create_regular_user_token(client, admin_token))

    assert client.get("/integrations/ai-provider").status_code == 401
    status = client.get("/integrations/ai-provider", headers=user_headers)
    assert status.status_code == 200, status.text
    assert status.json()["active_provider"] in {"yandex", "deepseek", "qwen"}
    assert "api_key" not in status.text

    assert (
        client.put("/integrations/ai-provider", json={"active_provider": "qwen"}, headers=user_headers)
        .status_code
        == 403
    )
    assert client.get("/integrations/routerai", headers=user_headers).status_code == 403
    assert client.get("/integrations/routerai", headers=headers).status_code == 200


def test_cannot_switch_to_unconfigured_provider(client, admin_token):
    headers = _auth_headers(admin_token)
    _reset(client, headers)

    resp = client.put("/integrations/ai-provider", json={"active_provider": "qwen"}, headers=headers)
    assert resp.status_code == 400, resp.text
    assert "Qwen" in resp.json()["detail"]

    resp = client.put("/integrations/ai-provider", json={"active_provider": "gpt"}, headers=headers)
    assert resp.status_code == 422


def test_switch_and_routerai_settings_roundtrip(client, admin_token):
    headers = _auth_headers(admin_token)
    _reset(client, headers)

    saved = client.patch(
        "/integrations/routerai",
        json={"api_key": "sk-secretkey-abcd", "qwen_model": "qwen/qwen3.8-27b-test"},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["is_configured"] is True
    assert body["api_key_masked"] == "••••••••abcd"
    assert "secret" not in saved.text
    assert body["qwen_model"] == "qwen/qwen3.8-27b-test"
    assert body["base_url"] == ai_provider_service.DEFAULT_ROUTERAI_BASE_URL

    # PATCH только модели не трогает ключ; пустая строка возвращает значение по умолчанию.
    again = client.patch("/integrations/routerai", json={"qwen_model": ""}, headers=headers).json()
    assert again["api_key_masked"] == "••••••••abcd"
    assert again["qwen_model"] == ai_provider_service.DEFAULT_QWEN_MODEL

    switched = client.put(
        "/integrations/ai-provider", json={"active_provider": "qwen"}, headers=headers
    )
    assert switched.status_code == 200, switched.text
    body = switched.json()
    assert body["active_provider"] == "qwen"
    assert body["label"] == "Qwen"
    assert body["model"] == ai_provider_service.DEFAULT_QWEN_MODEL
    assert body["is_configured"] is True
    assert body["source"] == "default"
    assert body["default_provider"] == "qwen"
    # Ключ RouterAI открывает сразу обе модели шлюза.
    assert body["configured_providers"] == ["deepseek", "qwen"]

    # Обратно на Yandex — только когда его данные заполнены.
    back = client.put("/integrations/ai-provider", json={"active_provider": "yandex"}, headers=headers)
    assert back.status_code == 400
    client.patch(
        "/integrations/yandex-ai-studio",
        json={"api_key": "AQVNkey", "folder_id": "b1gfolder"},
        headers=headers,
    )
    back = client.put("/integrations/ai-provider", json={"active_provider": "yandex"}, headers=headers)
    assert back.status_code == 200, back.text
    assert back.json()["active_provider"] == "yandex"
    assert back.json()["model"] is None


def test_test_connection_reports_missing_key_without_network(client, admin_token):
    headers = _auth_headers(admin_token)
    _reset(client, headers)
    resp = client.post("/integrations/routerai/test", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is False
    assert "не настроено" in resp.json()["message"]


class _Answer(pydantic.BaseModel):
    text: str


def test_personal_choice_overrides_default_only_for_that_user(client, admin_token):
    """Один пользователь работает с Qwen, другой — с моделью по умолчанию (Yandex)."""

    headers = _auth_headers(admin_token)
    _reset(client, headers)
    client.patch("/integrations/yandex-ai-studio", json={"api_key": "AQVNkey", "folder_id": "b1g"}, headers=headers)
    client.patch("/integrations/routerai", json={"api_key": "sk-abcd"}, headers=headers)
    client.put("/integrations/ai-provider", json={"active_provider": "yandex"}, headers=headers)
    client.put("/auth/me/ai-provider", json={"ai_provider": None}, headers=headers)

    user_headers = _auth_headers(_create_regular_user_token(client, admin_token))

    # Пользователь выбирает Qwen — у него меняется, у администратора нет.
    mine = client.put("/auth/me/ai-provider", json={"ai_provider": "qwen"}, headers=user_headers)
    assert mine.status_code == 200, mine.text
    assert mine.json()["active_provider"] == "qwen"
    assert mine.json()["source"] == "user"
    assert mine.json()["default_provider"] == "yandex"

    admin_view = client.get("/integrations/ai-provider", headers=headers).json()
    assert admin_view["active_provider"] == "yandex"
    assert admin_view["source"] == "default"

    # Смена модели по умолчанию личный выбор не трогает.
    client.put("/integrations/ai-provider", json={"active_provider": "qwen"}, headers=headers)
    client.put("/integrations/ai-provider", json={"active_provider": "yandex"}, headers=headers)
    assert client.get("/integrations/ai-provider", headers=user_headers).json()["source"] == "user"

    # Сброс — обратно к модели по умолчанию.
    reset = client.put("/auth/me/ai-provider", json={"ai_provider": None}, headers=user_headers)
    assert reset.json()["active_provider"] == "yandex"
    assert reset.json()["source"] == "default"
    assert client.get("/auth/me", headers=user_headers).json()["ai_provider"] is None

    # На ненастроенную модель — нельзя.
    client.patch("/integrations/routerai", json={"api_key": ""}, headers=headers)
    denied = client.put("/auth/me/ai-provider", json={"ai_provider": "qwen"}, headers=user_headers)
    assert denied.status_code == 400


def test_request_context_carries_the_user_into_the_dispatcher(client, admin_token, monkeypatch):
    """`run_structured` глубоко в сервисах не получает пользователя — он берётся из контекста,
    который выставляет middleware. Проверяем сквозь реальный HTTP-запрос: эндпоинт ИИ-сводки
    аналитики должен уйти к клиенту, выбранному именно этим пользователем."""

    from app.services import analytics_service

    headers = _auth_headers(admin_token)
    _reset(client, headers)
    client.patch("/integrations/yandex-ai-studio", json={"api_key": "AQVNkey", "folder_id": "b1g"}, headers=headers)
    client.patch("/integrations/routerai", json={"api_key": "sk-abcd"}, headers=headers)
    client.put("/integrations/ai-provider", json={"active_provider": "yandex"}, headers=headers)

    seen: list[str] = []

    def fake_run_structured(db, **kwargs):
        seen.append(ai_provider_service.get_active_provider(db))
        raise RuntimeError("stop here")

    monkeypatch.setattr(analytics_service, "run_structured", fake_run_structured)

    # «Аналитика» с 29.10.2026 — у аналитика и администратора, поэтому не обычный пользователь.
    user_headers = _auth_headers(_create_regular_user_token(client, admin_token, role="analyst"))
    client.put("/auth/me/ai-provider", json={"ai_provider": "qwen"}, headers=user_headers)

    for hdrs in (user_headers, headers):
        resp = client.post("/analytics/ai-summary", json={}, headers=hdrs)
        assert resp.status_code != 401, resp.text

    assert seen == ["qwen", "yandex"]


def test_job_context_uses_the_authors_choice(db_session):
    from app.services.ai_context import acting_as

    ai_provider_service._get_or_create(db_session).active_provider = "yandex"
    db_session.flush()
    author = db_session.query(User).first()
    author.ai_provider = "qwen"
    db_session.flush()
    # Ключа RouterAI в этой сессии может не быть — тогда личный выбор откатывается к
    # умолчанию; фиксируем ключ, чтобы проверять именно контекст.
    ai_provider_service._get_or_create(db_session).routerai_api_key = "sk-test"
    db_session.flush()

    assert ai_provider_service.get_active_provider(db_session) == "yandex"
    with acting_as(author.id):
        assert ai_provider_service.get_active_provider(db_session) == "qwen"
    assert ai_provider_service.get_active_provider(db_session) == "yandex"
    db_session.rollback()


def test_dispatcher_calls_only_the_active_client(db_session, monkeypatch):
    calls: list[str] = []

    def fake_yandex(db, **kwargs):
        calls.append("yandex")
        return _Answer(text="yandex")

    def fake_qwen(db, **kwargs):
        calls.append("qwen")
        return _Answer(text="qwen")

    monkeypatch.setattr(ai_client.yandex_ai_client, "run_structured", fake_yandex)
    monkeypatch.setattr(ai_client.routerai_client, "run_structured", fake_qwen)

    for provider in ("qwen", "yandex", "qwen"):
        monkeypatch.setattr(ai_client, "get_active_provider", lambda db, p=provider: p)
        answer = ai_client.run_structured(
            db_session, system_prompt="s", user_text="u", response_model=_Answer
        )
        assert answer.text == provider

    assert calls == ["qwen", "yandex", "qwen"]


def test_short_markup_falls_back_to_deepseek_after_qwen_length(db_session, monkeypatch):
    """Обрыв маленького CellAnswer не повторяется в Qwen: тот же запрос уходит в DeepSeek,
    а ограничение ответа применяется к обеим моделям."""

    class Answer(pydantic.BaseModel):
        text: str

    calls = []

    def fake_routerai(db, **kwargs):
        calls.append((kwargs["provider"], kwargs["max_output_tokens"]))
        if kwargs["provider"] == "qwen":
            raise ai_client.AiResponseTruncatedError("ответ оборван по лимиту токенов")
        return Answer(text="ok")

    monkeypatch.setattr(ai_client, "get_active_provider", lambda db: "qwen")
    monkeypatch.setattr(ai_client, "is_provider_enabled", lambda db, provider: True)
    monkeypatch.setattr(ai_client, "is_provider_configured", lambda db, provider: True)
    monkeypatch.setattr(ai_client, "_discard_if_disabled_meanwhile", lambda *args: None)
    monkeypatch.setattr(ai_client.routerai_client, "run_structured", fake_routerai)

    answer = ai_client.run_structured(
        db_session,
        system_prompt="s",
        user_text="u",
        response_model=Answer,
        max_output_tokens=2000,
        fallback_on_length=True,
    )
    assert answer.text == "ok"
    assert calls == [("qwen", 2000), ("deepseek", 2000)]


def test_strict_schema_closes_objects_and_drops_titles():
    from app.services.routerai_client import _strict_schema

    class Inner(pydantic.BaseModel):
        severity: str

    class Outer(pydantic.BaseModel):
        items: list[Inner]
        score: int

    schema = _strict_schema(Outer.model_json_schema())
    assert schema["additionalProperties"] is False
    assert "title" not in schema
    inner = schema["$defs"]["Inner"]
    assert inner["additionalProperties"] is False
    assert "title" not in inner
    assert schema["required"] == ["items", "score"]


def test_coerce_shape_unwraps_bare_list_and_stringified_field():
    """Модель через RouterAI на схеме с единственным полем-списком отдаёт то голый массив,
    то JSON-строку в поле (18.09.2026). Обе формы приводятся к схеме; на схемах с несколькими
    полями ничего не трогается."""

    from app.services.routerai_client import _coerce_shape

    class Item(pydantic.BaseModel):
        text: str

    class Wrapper(pydantic.BaseModel):
        items: list[Item]

    class Two(pydantic.BaseModel):
        summary: str
        participate: bool

    assert _coerce_shape('[{"text": "a"}]', Wrapper) == {"items": [{"text": "a"}]}
    assert _coerce_shape('{"items": "[{\\"text\\": \\"a\\"}]"}', Wrapper) == {"items": [{"text": "a"}]}
    assert _coerce_shape('{"items": [{"text": "a"}]}', Wrapper) == {"items": [{"text": "a"}]}
    assert _coerce_shape('{"summary": "s", "participate": true}', Two) == {
        "summary": "s",
        "participate": True,
    }
    # Строка в поле, которая не JSON, — отдаётся как есть, ошибку даст валидация.
    assert _coerce_shape('{"items": "не json"}', Wrapper) == {"items": "не json"}
    # Двойная обёртка Qwen (08.12.2026, ИИ-разметка «Приборов»): разворачивается, обычные элементы не трогаются.
    assert _coerce_shape('{"items": [{"items": [{"text": "a"}, {"text": "b"}]}]}', Wrapper) == {
        "items": [{"text": "a"}, {"text": "b"}]
    }
    assert _coerce_shape('[{"items": [{"text": "a"}]}]', Wrapper) == {"items": [{"text": "a"}]}
    assert _coerce_shape('{"items": [{"items": [], "text": "x"}]}', Wrapper) == {"items": [{"items": [], "text": "x"}]}
    # Объект в массиве из одного элемента (17.12.2026, Qwen 3.8: ProtocolsAnswer, RelevanceAnswer — ~500 отказов
    # за неделю на боевом): разворачивается, если все ключи — поля схемы.
    assert _coerce_shape('[{"summary": "s", "participate": true}]', Two) == {"summary": "s", "participate": True}
    assert Two.model_validate(_coerce_shape('[{"summary": "s", "participate": false}]', Two)).participate is False
    # Чужие ключи или несколько элементов — как есть: ошибку покажет валидация, а не тихая подмена.
    assert _coerce_shape('[{"summary": "s", "other": 1}]', Two) == [{"summary": "s", "other": 1}]
    assert _coerce_shape('[{"summary": "a"}, {"summary": "b"}]', Two) == [{"summary": "a"}, {"summary": "b"}]


def test_spending_limit_is_not_retried_and_says_what_to_do(monkeypatch):
    """28.09.2026: ключ RouterAI упёрся в месячный лимит, и каждый вызов трижды повторялся с
    паузами, а пользователь видел «модель не вернула ни одного раздела — попробуйте ещё раз».
    Денежный отказ — отдельная ошибка без повторов, с текстом шлюза и подсказкой."""

    import httpx

    from app.services import routerai_client

    calls: list[int] = []

    def fake_post(*args, **kwargs):
        calls.append(1)
        return httpx.Response(
            429,
            json={"error": {"message": "API key monthly spending limit exceeded: 1 509,84 руб. / 1 500,00 руб."}},
        )

    monkeypatch.setattr(routerai_client.httpx, "post", fake_post)
    monkeypatch.setattr(routerai_client, "get_routerai_credentials", lambda db, provider="qwen": ("k", "m", "https://x"))
    monkeypatch.setattr(routerai_client.time, "sleep", lambda seconds: None)

    class Answer(pydantic.BaseModel):
        text: str

    try:
        routerai_client.run_structured(None, system_prompt="s", user_text="u", response_model=Answer)
    except ai_client.AiQuotaExceededError as exc:
        message = str(exc)
    else:
        raise AssertionError("ожидался AiQuotaExceededError")

    assert calls == [1]
    assert "spending limit" in message
    assert "YandexGPT" in message


def test_plain_rate_limit_is_still_retried(monkeypatch):
    """429 без слов о деньгах — частота запросов, её лечит повтор."""

    import httpx

    from app.services import routerai_client

    calls: list[int] = []

    def fake_post(*args, **kwargs):
        calls.append(1)
        return httpx.Response(429, json={"error": {"message": "Too many requests"}})

    monkeypatch.setattr(routerai_client.httpx, "post", fake_post)
    monkeypatch.setattr(routerai_client, "get_routerai_credentials", lambda db, provider="qwen": ("k", "m", "https://x"))
    monkeypatch.setattr(routerai_client.time, "sleep", lambda seconds: None)

    class Answer(pydantic.BaseModel):
        text: str

    try:
        routerai_client.run_structured(None, system_prompt="s", user_text="u", response_model=Answer)
    except ai_client.AiQuotaExceededError:
        raise AssertionError("обычный 429 не денежный отказ")
    except routerai_client.RouterAiError:
        pass

    assert len(calls) == routerai_client.RETRY_ATTEMPTS


def test_rejected_key_is_not_retried_and_stops_extraction(monkeypatch):
    """401 — отклонённый ключ: без повторов, и разбор документа не перебирает остальные куски
    (14.10.2026: 1 485 обращений с отклонённым ключом за один проход каталога)."""

    import httpx

    from app.services import characteristic_extraction, routerai_client

    calls: list[int] = []

    def fake_post(*args, **kwargs):
        calls.append(1)
        return httpx.Response(401, json={"message": "401 Unauthorized", "code": 401})

    monkeypatch.setattr(routerai_client.httpx, "post", fake_post)
    monkeypatch.setattr(routerai_client, "get_routerai_credentials", lambda db, provider="qwen": ("k", "m", "https://x"))
    monkeypatch.setattr(routerai_client.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        characteristic_extraction,
        "run_structured",
        lambda db, **kwargs: routerai_client.run_structured(db, **kwargs),
    )
    monkeypatch.setattr(characteristic_extraction, "fit_chars", lambda db, desired, reserved: 1_000)

    try:
        characteristic_extraction.read_characteristics(None, text="x" * 5_000, document_source="fgis")
    except ai_client.AiUnavailableError as exc:
        assert "отклонил ключ" in str(exc)
    else:
        raise AssertionError("ожидался AiUnavailableError")
    assert calls == [1]


def test_deepseek_shares_routerai_key_but_has_own_model(client, admin_token, db_session, monkeypatch):
    """DeepSeek (28.09.2026) ходит через тот же RouterAI: ключ общий с Qwen, модель своя и
    настраивается отдельно; диспетчер отдаёт его тому же клиенту с другой моделью."""

    headers = _auth_headers(admin_token)
    _reset(client, headers)
    client.patch("/integrations/routerai", json={"api_key": "sk-secret-abcd"}, headers=headers)
    settings = client.patch(
        "/integrations/routerai", json={"deepseek_model": "deepseek/other"}, headers=headers
    ).json()
    assert settings["deepseek_model"] == "deepseek/other"
    assert settings["qwen_model"] == ai_provider_service.DEFAULT_QWEN_MODEL
    reset = client.patch("/integrations/routerai", json={"deepseek_model": ""}, headers=headers).json()
    assert reset["deepseek_model"] == ai_provider_service.DEFAULT_DEEPSEEK_MODEL

    switched = client.put(
        "/integrations/ai-provider", json={"active_provider": "deepseek"}, headers=headers
    )
    assert switched.status_code == 200, switched.text
    body = switched.json()
    assert body["active_provider"] == "deepseek"
    assert body["label"] == "DeepSeek"
    assert body["model"] == ai_provider_service.DEFAULT_DEEPSEEK_MODEL

    seen: list[tuple[str, str]] = []

    def fake_routerai(db, **kwargs):
        seen.append((kwargs["provider"], ai_provider_service.get_routerai_credentials(db, kwargs["provider"])[1]))
        return _Answer(text="ok")

    monkeypatch.setattr(ai_client.routerai_client, "run_structured", fake_routerai)
    monkeypatch.setattr(ai_client, "get_active_provider", lambda db: "deepseek")
    ai_client.run_structured(db_session, system_prompt="s", user_text="u", response_model=_Answer)
    assert seen == [("deepseek", ai_provider_service.DEFAULT_DEEPSEEK_MODEL)]
    assert ai_client.active_model(db_session) == ("deepseek", ai_provider_service.DEFAULT_DEEPSEEK_MODEL)


def test_description_boilerplate_is_cut_before_model():
    """Служебные разделы «Описания типа» модели не отдаются, таблица характеристик — да."""

    from app.services.fgis_description_ingest import strip_boilerplate

    text = (
        "Описание средства измерений\nСчетчик трехфазный.\n"
        "Программное обеспечение\nКонтрольная сумма 0xABCD\n"
        "Метрологические и технические характеристики\nНоминальная частота сети, Гц 50\n"
        "Лист № 5\nВсего листов 7\n"
        "Знак утверждения типа\nнаносится на корпус\n"
        "Нормативные документы, устанавливающие требования к средству измерений\nГОСТ 31818.11-2012\n"
        "Правообладатель\nООО «Ромашка»\nИзготовитель\nООО «Ромашка», г. Курган\n"
        "Испытательный центр\nФБУ «ЦСМ»\n"
    )
    result = strip_boilerplate(text)

    for kept in ("Счетчик трехфазный", "Гц 50", "ГОСТ 31818.11-2012", "г. Курган"):
        assert kept in result
    for dropped in ("0xABCD", "Лист № 5", "наносится на корпус", "ЦСМ", "Правообладатель"):
        assert dropped not in result
