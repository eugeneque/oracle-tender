import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class ActivityCounter(BaseModel):
    """Число хода процесса для виджета «Сейчас идёт» (09.12.2026): «Сохранено 18 700»."""

    key: str
    label: str
    value: int


class ActivityItem(BaseModel):
    """Строка центра уведомлений в шапке: процесс, его ход и итог.

    `scope`: `mine` — запущенное этим пользователем (по нему звучит сигнал об окончании),
    `system` — общий процесс: плановый опрос, обход сайтов, чужой опрос площадок.

    `kind = "answer_review"` (раздел 197) — не процесс, а решение администратора по ответу
    менеджера: `status` success — принят, error — отклонён, cancelled — заменён; `answers_waiting` —
    администратору: ответы менеджеров ждут проверки (status queued)."""

    id: str
    scope: Literal["mine", "system"]
    kind: str
    title: str
    subtitle: str | None = None
    status: Literal["queued", "running", "success", "error", "cancelled"]
    # Доля выполненного 0…1; пусто — ход неизвестен, интерфейс крутит индикатор без шкалы.
    progress: float | None = None
    message: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    link: str | None = None
    # Задача `background_jobs`, которую можно отменить из центра уведомлений.
    job_id: uuid.UUID | None = None
    owner_name: str | None = None
    # Ход идущего процесса числами и где он сейчас (09.12.2026): опрос площадок — «Площадка
    # 1 из 1», «Тендерплан · история: …», сохранено/новых/обновлено. Пусто — только `message`.
    detail: str | None = None
    step: str | None = None
    counters: list[ActivityCounter] = []
    # Кто принял решение (раздел 197: ответ менеджера проверен) — аватар в строке уведомления.
    actor_id: uuid.UUID | None = None
    actor_has_avatar: bool = False


class ActivityFeed(BaseModel):
    items: list[ActivityItem]
