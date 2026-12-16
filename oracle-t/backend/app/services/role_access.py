"""Что роли «Менеджер» можно менять (15.12.2026, раздел 197 ARCHITECTURE.md).

Менеджер — помощник тендерного специалиста: смотрит закупки, разбирает их ИИ, отвечает на
заключение (ответ уходит на проверку администратору), ставит теги, ведёт личные профили отбора,
выгружает в Excel и — разобранную закупку — в Bitrix24. «Каталог продукции» и «Моя компания»
ему открыты только на просмотр: их данные идут в запросы к модели фактами, и правка там была бы
обходом проверки ответов. Этапы, отметки «Релевантна/Неактуальна», исправление вердиктов
матрицы — дело специалиста.

Список разрешённых изменений, а не запретов: новый эндпоинт менеджеру закрыт, пока его сюда не
добавят. Проверку делает `deps.get_current_user` — она общая для всех эндпоинтов с входом, и
забыть её на новом роутере нельзя. Чтение (GET) закрыто только у разделов, которых у менеджера
нет вовсе; остальное и так защищено ролями эндпоинтов.
"""

from __future__ import annotations

import re

_UUID = r"[0-9a-fA-F-]{36}"
_T = rf"/tenders/{_UUID}"


def _rule(methods: str, path: str) -> tuple[frozenset[str], re.Pattern[str]]:
    return frozenset(methods.split("|")), re.compile(rf"^{path}$")


MANAGER_WRITES = [
    # Своя учётная запись: имя, пароль, аватар, личный выбор модели. Выход.
    _rule("POST", r"/auth/logout"),
    _rule("PATCH", r"/auth/me"),
    _rule("PUT|DELETE", r"/auth/me/avatar"),
    _rule("PUT", r"/auth/me/ai-provider"),
    # Личное: избранное, отметка «изменения просмотрены», просмотр карточки.
    _rule("PUT|DELETE", rf"{_T}/bookmark"),
    _rule("POST", rf"{_T}/monitoring/seen"),
    _rule("POST", rf"{_T}/views"),
    # Теги закупки и новый тег из выбора.
    _rule("PUT", rf"{_T}/tags"),
    _rule("POST", r"/tags"),
    # Разбор ИИ: документация, соответствие, заключение и разделы «Дополнительно».
    _rule(
        "POST",
        rf"{_T}/(analyze|evaluate|review|ai-score|extra-sections|"
        r"delivery-terms/extract|contract-conditions/extract|protocol-results/extract)",
    ),
    # Ответ на заключение — на проверку администратору (`ai_feedback_service.create`).
    _rule("POST", rf"{_T}/ai-score/feedback"),
    # Выгрузка в Bitrix24 — только разобранной закупки (`bitrix_ai_service.upload_from_card`).
    _rule("POST", rf"/integrations/bitrix24/tenders/{_UUID}"),
    # Личные профили отбора; общие правит только администратор (`relevance._ensure_may_set_default`).
    _rule("POST", r"/relevance/profiles(/preview)?"),
    _rule("PUT|DELETE", rf"/relevance/profiles/{_UUID}"),
]

# Разделы, которых у менеджера нет: закрыты и на чтение.
MANAGER_CLOSED_READS = [re.compile(r"^/logs(/.*)?$")]

DENIED_WRITE = "Роль «Менеджер» может только просматривать этот раздел"
DENIED_READ = "Раздел недоступен роли «Менеджер»"


def manager_denial(method: str, path: str) -> str | None:
    """Почему менеджеру нельзя этот запрос; `None` — можно."""

    method = method.upper()
    path = path.rstrip("/") or "/"
    if path.startswith("/api/"):
        path = path[4:]
    if method in ("GET", "HEAD", "OPTIONS"):
        return DENIED_READ if any(p.match(path) for p in MANAGER_CLOSED_READS) else None
    for methods, pattern in MANAGER_WRITES:
        if method in methods and pattern.match(path):
            return None
    return DENIED_WRITE


# Тендерный специалист (16.12.2026, раздел 203): закрыты системные блоки. Пользователи, обновление,
# модели ИИ и расход токенов закрыты на эндпоинтах (`require_admin`), «Аналитика» —
# `require_analytics`; здесь — то, что на эндпоинтах открыто всем ролям со входом: «Логирование».
# Очереди и отмена разборов (`/jobs…`) — не «Логирование», ими пользуется карточка закупки.
SPECIALIST_CLOSED = [re.compile(r"^/logs(/.*)?$")]

DENIED_SPECIALIST = "Раздел недоступен роли «Тендерный специалист»"


def specialist_denial(path: str) -> str | None:
    """Почему тендерному специалисту нельзя этот адрес; `None` — можно."""

    path = path.rstrip("/") or "/"
    if path.startswith("/api/"):
        path = path[4:]
    return DENIED_SPECIALIST if any(p.match(path) for p in SPECIALIST_CLOSED) else None
