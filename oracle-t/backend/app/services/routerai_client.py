"""Клиент Claude и DeepSeek через RouterAI — OpenAI-совместимый шлюз (`/chat/completions`).

Второй провайдер ИИ-модуля (18.09.2026). Как и `yandex_ai_client`, модуль не знает, *что*
извлекается, только *как* вызвать модель и получить JSON по схеме; выбор между двумя
клиентами делает `app/services/ai_client.py`.

Пишем на `httpx` без пакета `openai`: нужен один эндпоинт с одним форматом тела, а SDK
тянул бы зависимость ради двух строк и скрыл бы точный текст ошибки шлюза, который здесь
важнее всего (ключ, лимит, недоступная модель — всё приходит в теле ответа).

Structured output: `response_format = json_schema` со `strict: true`. Проверено на живом
шлюзе 18.09.2026 — вложенные модели (`$defs`) и типизация полей приходят как надо; в режиме
`json_object` числа возвращались строками. Схема pydantic перед отправкой приводится к
требованиям strict-режима (`_strict_schema`).
"""

from __future__ import annotations

import json
import time
from typing import Any, TypeVar

import httpx
import pydantic
from loguru import logger
from sqlalchemy.orm import Session

from app.db.network_gate import before_network
from app.services.ai_provider_service import (
    PROVIDER_DEEPSEEK,
    PROVIDER_LABELS,
    PROVIDER_QWEN,
    AiQuotaExceededError,
    AiResponseTruncatedError,
    AiUnavailableError,
    get_model_limits,
    get_routerai_credentials,
)
from app.services.ai_usage_service import record_call, usage_from_openai

DEFAULT_TIMEOUT_SECONDS = 180.0
# Потолок длины ответа — из настроек модели (`ai_provider_service.get_model_limits`, 14.10.2026):
# у Claude с окном в миллион хватает 16 тыс., у модели с окном 32 тыс. столько не помещается.

RETRY_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 3.0

# Признаки денежного отказа в теле ответа. 429 бывает и временным (частота запросов) — его
# повтор лечит, поэтому 429 считается денежным только с одним из этих слов; 402 — всегда.
_QUOTA_MARKERS = ("spending limit", "limit exceeded", "insufficient", "balance", "credit", "quota")

# Дополнительные поля тела запроса по провайдеру (29.09.2026). DeepSeek V4 Pro по умолчанию
# «размышляет»: на куске документации в 14 тыс. знаков ~7 тыс. токенов рассуждений, 126 с
# на ответ (без них — 38 с), и при тайм-ауте 180 с часть кусков уходила на повтор — шаг
# «анализ документов» шёл 10+ минут. `effort: low` шлюз не соблюдает, помогает только
# `enabled: false`. Извлечение по схеме рассуждений не требует.
_PROVIDER_EXTRA_BODY: dict[str, dict[str, Any]] = {
    PROVIDER_DEEPSEEK: {"reasoning": {"enabled": False}},
    # Qwen3.8 27B (20.10.2026) тоже умеет «гибкое мышление» — по той же причине выключено.
    PROVIDER_QWEN: {"reasoning": {"enabled": False}},
}
# Ответ дольше этого пишется в журнал — чтобы «долго идёт разбор» было видно без замеров.
SLOW_CALL_SECONDS = 60.0

ResponseT = TypeVar("ResponseT", bound=pydantic.BaseModel)


class RouterAiError(RuntimeError):
    """Шлюз ответил ошибкой. Текст — из тела ответа: там причина (неверный ключ, нет средств,
    модель недоступна), а код статуса сам по себе мало что говорит."""


class RouterAiUnavailableError(RouterAiError, AiUnavailableError):
    """Ключ отклонён (HTTP 401/403) — см. `AiUnavailableError`."""


class RouterAiQuotaError(RouterAiError, AiQuotaExceededError):
    """Лимит расходов ключа или баланс исчерпан — повторять запрос бессмысленно."""


class RouterAiResponseTruncatedError(RouterAiError, AiResponseTruncatedError):
    """JSON оборван по `finish_reason=length`; счётчики и хвост ответа остаются в сообщении."""


def _strict_schema(schema: Any) -> Any:
    """Приводит JSON Schema pydantic к strict-режиму OpenAI-совместимых API: у каждого объекта
    `additionalProperties: false`, служебные `title` убраны (шлюз их не понимает и в лучшем
    случае игнорирует). Поля у нас и так все обязательные — это требование ещё Yandex."""

    if isinstance(schema, dict):
        cleaned = {key: _strict_schema(value) for key, value in schema.items() if key != "title"}
        if cleaned.get("type") == "object":
            cleaned["additionalProperties"] = False
        return cleaned
    if isinstance(schema, list):
        return [_strict_schema(item) for item in schema]
    return schema


def _message_text(message: dict[str, Any]) -> str:
    """Текст ответа. OpenAI-формат допускает `content` строкой или списком частей — шлюзы
    отдают по-разному в зависимости от модели за ними."""

    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def _strip_fences(text: str) -> str:
    """Снимает ```json ... ``` — в strict-режиме модель их не ставит, но при откате шлюза на
    обычный режим ставит, и без этого ответ не распарсится."""

    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[1] if "\n" in stripped else ""
        if stripped.rstrip().endswith("```"):
            stripped = stripped.rstrip()[:-3]
    return stripped.strip()


def _chat_completion(
    *,
    api_key: str,
    model: str,
    base_url: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
    response_format: dict[str, Any] | None,
    timeout: float,
    extra_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        **(extra_body or {}),
    }
    if response_format is not None:
        body["response_format"] = response_format

    before_network()  # ответ модели — минуты; транзакцию задачи не держим (раздел 200)
    response = httpx.post(
        f"{base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json=body,
        timeout=timeout,
    )
    if response.status_code >= 400:
        detail = response.text[:500]
        try:
            payload = response.json()
            detail = json.dumps(payload.get("error", payload), ensure_ascii=False)[:500]
        except ValueError:
            pass
        if response.status_code == 402 or (
            response.status_code == 429
            and any(marker in detail.lower() for marker in _QUOTA_MARKERS)
        ):
            raise RouterAiQuotaError(
                f"RouterAI отказал: исчерпан лимит расходов ключа или баланс "
                f"(HTTP {response.status_code}: {detail}). Повтор не поможет — поднимите лимит "
                f"в кабинете RouterAI или переключитесь на YandexGPT"
            )
        if response.status_code in (401, 403):
            raise RouterAiUnavailableError(
                f"RouterAI отклонил ключ (HTTP {response.status_code}: {detail}). Повтор не "
                f"поможет — проверьте ключ на странице «Модели ИИ»"
            )
        raise RouterAiError(f"HTTP {response.status_code}: {detail}")
    return response.json()


def _coerce_shape(raw_text: str, response_model: type[pydantic.BaseModel]) -> object:
    """Приводит две типовые «почти правильные» формы ответа к схеме (18.09.2026).

    На схеме с единственным полем-списком (`RequirementsResult.requirements`) Claude через
    RouterAI в части ответов отдаёт голый массив вместо объекта-обёртки, а иногда — объект,
    в котором значение поля не массив, а JSON-строка с ним. Оба ответа содержательно верны,
    и терять кусок документации после трёх минутных повторов из-за формы обёртки нельзя.
    Всё остальное отдаётся как есть — валидация решит.

    08.12.2026: третья форма — двойная обёртка `{"items": [{"items": [...]}]}`. Qwen так отвечал на
    ИИ-разметке «Приборов» (`MarkupAnswer`): содержимое верное, но три повтора при temperature=0 давали
    ту же форму, и пачка из 8 написаний уходила в «Ошибок N» после минуты ожидания. Элементы, у которых
    нет ничего, кроме того же поля-списка, разворачиваются.

    17.12.2026: четвёртая форма — ответ-объект в массиве из одного элемента: `[{"is_relevant": true, …}]`.
    Qwen 3.8 так отвечал на схемах из нескольких полей, и по журналу боевого сервера за неделю это ~500
    отказов: итоги протоколов (`ProtocolsAnswer`), ИИ-отбор при опросе площадок (`RelevanceAnswer`),
    классификация документов, условия и разделы «Дополнительно». Повторы при temperature=0 давали ту же
    форму, и шаг пропадал целиком. Разворачивается, только если все ключи элемента — поля схемы: голый
    массив элементов схемы с одним полем-списком (`[{"text": …}]`) по-прежнему становится этим полем.
    """

    data = json.loads(raw_text)
    fields = response_model.model_fields
    if (
        isinstance(data, list)
        and len(data) == 1
        and isinstance(data[0], dict)
        and data[0]
        and set(data[0]) <= set(fields)
    ):
        data = data[0]
    if len(fields) != 1:
        return data
    (name, info), = fields.items()
    origin = getattr(info.annotation, "__origin__", None)
    if isinstance(data, list) and origin is list:
        data = {name: data}
    if isinstance(data, dict) and origin is list and isinstance(data.get(name), list):
        items = data[name]
        if items and all(isinstance(item, dict) and set(item) == {name} and isinstance(item[name], list) for item in items):
            return {**data, name: [inner for item in items for inner in item[name]]}
    if isinstance(data, dict) and isinstance(data.get(name), str) and origin is list:
        try:
            return {name: json.loads(data[name])}
        except ValueError:
            return data
    return data


def run_structured(
    db: Session,
    *,
    system_prompt: str,
    user_text: str,
    response_model: type[ResponseT],
    temperature: float = 0.0,
    provider: str = PROVIDER_DEEPSEEK,
    max_output_tokens: int | None = None,
) -> ResponseT:
    """Запрос к модели через RouterAI со structured output — контракт тот же, что у
    `yandex_ai_client.run_structured`: те же аргументы, тот же тип результата, те же повторы.
    `provider` выбирает модель (DeepSeek или Qwen, 20.10.2026) — ключ и шлюз у них общие."""

    api_key, model, base_url = get_routerai_credentials(db, provider)
    name = f"{PROVIDER_LABELS.get(provider, provider)} (RouterAI)"
    configured_limit = get_model_limits(db, provider).max_output_tokens
    max_tokens = min(configured_limit, max_output_tokens) if max_output_tokens is not None else configured_limit
    prompt_chars = len(system_prompt) + len(user_text)

    schema = _strict_schema(response_model.model_json_schema())
    response_format = {
        "type": "json_schema",
        "json_schema": {"name": response_model.__name__, "strict": True, "schema": schema},
    }
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_text},
    ]

    last_error: Exception | None = None
    raw_text = ""
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        started = time.monotonic()
        payload: dict[str, Any] | None = None
        raw_text = ""

        def _record(status: str, error: Exception | None = None) -> None:
            # Каждая попытка — отдельная запись: повтор оплачивается так же, как первый запрос.
            record_call(
                db,
                provider=provider,
                model=model,
                operation=response_model.__name__,
                prompt_chars=prompt_chars,
                completion_chars=len(raw_text),
                usage=usage_from_openai(payload),
                duration_s=time.monotonic() - started,
                status=status,
                attempt=attempt,
                attempts=RETRY_ATTEMPTS,
                error=str(error) if error else None,
            )

        try:
            payload = _chat_completion(
                api_key=api_key,
                model=model,
                base_url=base_url,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                timeout=DEFAULT_TIMEOUT_SECONDS,
                extra_body=_PROVIDER_EXTRA_BODY.get(provider),
            )
            elapsed = time.monotonic() - started
            if elapsed > SLOW_CALL_SECONDS:
                logger.info(
                    f"{name} отвечал {elapsed:.0f} с ({response_model.__name__}, "
                    f"использование: {payload.get('usage')})"
                )
            choice = payload["choices"][0]
            message = choice.get("message") or {}
            raw_text = _strip_fences(_message_text(message))
            if choice.get("finish_reason") == "length":
                reasoning = message.get("reasoning")
                reasoning_chars = len(reasoning) if isinstance(reasoning, str) else len(json.dumps(reasoning, ensure_ascii=False)) if reasoning else 0
                usage = json.dumps(payload.get("usage") or {}, ensure_ascii=False)
                raise RouterAiResponseTruncatedError(
                    f"ответ оборван по лимиту токенов; max_tokens={max_tokens}; usage={usage}; "
                    f"content_chars={len(raw_text)}; reasoning_chars={reasoning_chars}; "
                    f"конец ответа: {raw_text[-240:]!r}"
                )
            result = response_model.model_validate(_coerce_shape(raw_text, response_model))
            _record("success")
            return result
        except AiQuotaExceededError as exc:
            _record("quota", exc)
            raise
        except AiResponseTruncatedError as exc:
            # При temperature=0 повтор с теми же сообщениями и потолком снова сжигает токены;
            # вызывающий сервис решает, уменьшить ли задачу или переключить модель.
            _record("invalid", exc)
            raise
        except (pydantic.ValidationError, ValueError) as exc:
            _record("invalid", exc)
            last_error = exc
            logger.warning(
                f"{name} вернул ответ, не соответствующий схеме "
                f"{response_model.__name__} (попытка {attempt} из {RETRY_ATTEMPTS}): {exc}; "
                f"начало ответа: {raw_text[:300]!r}"
            )
        except Exception as exc:  # noqa: BLE001 - сетевые сбои и лимиты тоже лечатся повтором
            _record("invalid" if payload is not None else "error", exc)
            last_error = exc
            logger.warning(
                f"Обращение к {name} не удалось (попытка {attempt} из "
                f"{RETRY_ATTEMPTS}): {exc}"
            )

        if attempt < RETRY_ATTEMPTS:
            time.sleep(RETRY_BACKOFF_SECONDS * attempt)

    raise last_error if last_error else RuntimeError(f"Обращение к {name} не выполнено")


def ping(*, api_key: str, model: str, base_url: str) -> str:
    """Проверка подключения: короткий запрос с ответом в несколько токенов. Возвращает имя
    модели, которое назвал шлюз, — чтобы в результате проверки было видно, что путь до модели
    указан верно, а не просто «какой-то ключ подошёл»."""

    payload = _chat_completion(
        api_key=api_key,
        model=model,
        base_url=base_url,
        messages=[{"role": "user", "content": "Ответь одним словом: ок"}],
        temperature=0.0,
        max_tokens=8,
        response_format=None,
        timeout=60.0,
    )
    return str(payload.get("model") or model)
