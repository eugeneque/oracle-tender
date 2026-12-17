"""От чьего имени сейчас идёт обращение к модели (персональный выбор провайдера, 18.09.2026).

Выбор модели — у каждого пользователя свой (`users.ai_provider`), а `run_structured` зовут
из глубины сервисов, куда пользователь не передаётся: `_classify`, `_ask_model`,
`read_characteristics` знают только о тендере и тексте. Протаскивать `actor` через десяток
сигнатур ради одного поля — много шума, поэтому пользователь кладётся в контекст один раз
на входе: middleware (`app/middleware/ai_context.py`) — для HTTP-запросов, `run_job` — для
фоновых задач, у которых есть автор. `ai_provider_service.get_active_provider` читает его
отсюда.

Именно `ContextVar`, а не глобальная переменная: запросы обрабатываются параллельно в пуле
потоков, а контекст у каждого запроса и каждой задачи свой. Ставить значение нужно в
middleware, а не в зависимости FastAPI: sync-зависимость выполняется в отдельном потоке с
копией контекста, и её `set` до обработчика не доходит (проверено на Starlette 0.41).
"""

from __future__ import annotations

import contextvars
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

_current_user_id: contextvars.ContextVar[uuid.UUID | None] = contextvars.ContextVar(
    "ai_current_user_id", default=None
)


def current_user_id() -> uuid.UUID | None:
    return _current_user_id.get()


@contextmanager
def acting_as(user_id: uuid.UUID | None) -> Iterator[None]:
    """На время блока обращения к модели идут с настройками этого пользователя
    (`None` — системная модель по умолчанию, как у задач по расписанию)."""

    token = _current_user_id.set(user_id)
    try:
        yield
    finally:
        _current_user_id.reset(token)


# --- остановка задачи при отключении модели (29.09.2026) ------------------------------

_job_started_at: contextvars.ContextVar[datetime | None] = contextvars.ContextVar(
    "ai_job_started_at", default=None
)


_job_id: contextvars.ContextVar[uuid.UUID | None] = contextvars.ContextVar(
    "ai_job_id", default=None
)


class JobCancelled(BaseException):
    """Фоновая задача остановлена: модель, через которую она шла, выключил администратор,
    или пользователь убрал задачу из очереди (29.09.2026).

    Именно `BaseException`, как `asyncio.CancelledError`: сервисы разбора изолируют сбой
    каждого фрагмента через `except Exception` и продолжают со следующим — обычная ошибка
    превратилась бы в «фрагментов разобрано 0 из 16» и сохранённый пустой результат, а
    задача должна прекратиться целиком. Ловит её только `run_job`."""


def job_started_at() -> datetime | None:
    """Когда началась выполняемая сейчас фоновая задача; вне задачи — `None`."""

    return _job_started_at.get()


def current_job_id() -> uuid.UUID | None:
    """Какая фоновая задача выполняется сейчас; вне задачи — `None`."""

    return _job_id.get()


@contextmanager
def running_job(started_at: datetime, job_id: uuid.UUID | None = None) -> Iterator[None]:
    token = _job_started_at.set(started_at)
    id_token = _job_id.set(job_id)
    try:
        yield
    finally:
        _job_id.reset(id_token)
        _job_started_at.reset(token)


# --- принудительная модель (30.10.2026) -----------------------------------------------

_forced_provider: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ai_forced_provider", default=None
)


def forced_provider() -> str | None:
    """Модель, закреплённая за выполняемой задачей мимо личного выбора и умолчания."""

    return _forced_provider.get()


@contextmanager
def forcing_provider(provider: str | None) -> Iterator[None]:
    """Все обращения к модели внутри блока идут в этого провайдера (`None` — как обычно).

    Нужно авторазбору (раздел 81 ARCHITECTURE.md): он идёт строго через YandexGPT, пока тот
    бесплатен, и не должен ни уйти в системную DeepSeek, ни молча подмениться платной
    моделью, если Yandex выключат, — тогда запрос честно откажет."""

    token = _forced_provider.set(provider)
    try:
        yield
    finally:
        _forced_provider.reset(token)


# --- о какой закупке обращение (17.12.2026, раздел 225) -------------------------------

_tender_id: contextvars.ContextVar[uuid.UUID | None] = contextvars.ContextVar(
    "ai_tender_id", default=None
)


def current_tender_id() -> uuid.UUID | None:
    """Закупка, о которой сейчас спрашивают модель; вне `about_tender` — `None`."""

    return _tender_id.get()


@contextmanager
def about_tender(tender_id: uuid.UUID | None) -> Iterator[None]:
    """Учёт расхода (`ai_usage_records.tender_id`) относит обращения внутри блока к этой
    закупке. Нужно там, где закупку не даёт фоновая задача: проверка отслеживания (разбор
    протоколов) и ИИ-отбор по расписанию — раньше их расход в отчёте «по закупкам» был
    ничейным (на боевом — 10 % расхода за месяц)."""

    token = _tender_id.set(tender_id)
    try:
        yield
    finally:
        _tender_id.reset(token)
