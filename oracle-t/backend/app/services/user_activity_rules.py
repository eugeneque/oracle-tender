"""Что считать действием пользователя и как его назвать (10.12.2026, раздел 181 ARCHITECTURE.md).

Лента «Последние действия», сетка активности и тепловая карта на «Пользователях» читают таблицу
`user_actions`, а пишет её `AuditLogMiddleware` по правилам отсюда: метод + адрес запроса →
ключ действия, область и закупка, к которой оно относится. Модуль — чистые функции без базы:
его же зовёт миграция 0142, переводя историю из журнала `logs`.

Считаются изменения (POST/PUT/PATCH/DELETE) и скачивания файлов (GET выгрузок и документов) —
то, что человек сделал руками. Чтение страниц не считается: фронт опрашивает API по таймеру,
и открытая вкладка выглядела бы как работа. Служебные запросы без смысла для человека
(`monitoring/seen`, предпросмотр профиля) пропускаются.

Подписи — здесь, а не в базе: в таблице лежит ключ, и переименование не требует правки данных.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Области — строки «Аналитики активности»: по ним считается, чем человек занимается.
KIND_LABELS: dict[str, str] = {
    "login": "Вход",
    "analysis": "Разбор ИИ",
    "ai_review": "Правка ответов ИИ",
    "tenders": "Закупки",
    "export": "Выгрузки",
    "catalog": "Каталог продукции",
    "analytics": "Аналитика",
    "settings": "Настройки",
    "other": "Прочее",
}

_UUID = r"[0-9a-fA-F-]{36}"
_ID = r"[^/]+"
_T = rf"/tenders/(?P<tender>{_UUID})"


@dataclass(frozen=True)
class Rule:
    methods: frozenset[str]
    pattern: re.Pattern[str]
    key: str
    label: str
    kind: str


def _r(methods: str, path: str, key: str, label: str, kind: str) -> Rule:
    return Rule(frozenset(methods.split("|")), re.compile(rf"^{path}$"), key, label, kind)


# Порядок важен: первое совпадение. Частные адреса — выше общих.
RULES: list[Rule] = [
    # — Разбор ИИ: всё, что запускает модель по закупке.
    _r("POST", rf"{_T}/analyze", "tender.analyze", "Анализ документов", "analysis"),
    _r("POST", rf"{_T}/evaluate", "tender.evaluate", "Расчёт соответствия", "analysis"),
    _r("POST", rf"{_T}/review", "tender.review", "Полный разбор закупки", "analysis"),
    _r("POST", rf"{_T}/ai-score", "tender.ai_score", "AI-оценка", "analysis"),
    # «Извлечь условия» на вкладке «Дополнительно»: модель вынимает из документации девять разделов
    # (сроки, оплата, требования к участнику…). Подпись «Разделы «Дополнительно»» без глагола в отчёте
    # не читалась как действие (вопрос коллеги, 14.12.2026).
    _r("POST", rf"{_T}/extra-sections", "tender.extra_sections", "Извлечение условий («Дополнительно»)", "analysis"),
    _r("POST", rf"{_T}/delivery-terms/extract", "tender.delivery_terms", "Условия поставки", "analysis"),
    _r("POST", rf"{_T}/contract-conditions/extract", "tender.contract_conditions", "Условия договора", "analysis"),
    _r("POST", rf"{_T}/protocol-results/extract", "tender.protocol_results", "Итоги из протоколов", "analysis"),
    _r("POST", r"/relevance/ai-check", "relevance.ai_check", "ИИ-отбор закупок", "analysis"),
    _r("POST", r"/analytics/ai-summary", "analytics.ai_summary", "Сводка аналитики ИИ", "analysis"),
    # — Правка ответов модели.
    _r("POST", rf"{_T}/compliance/reviews", "ai_review.verdict", "Исправлен вердикт матрицы", "ai_review"),
    _r("DELETE", rf"{_T}/compliance/reviews/{_ID}", "ai_review.verdict_undo", "Отменено исправление вердикта", "ai_review"),
    _r("POST", rf"{_T}/ai-score/feedback", "ai_review.feedback", "Замечание к заключению ИИ", "ai_review"),
    _r("PATCH", rf"{_T}/ai-score/feedback/{_ID}", "ai_review.feedback_edit", "Правка замечания к заключению", "ai_review"),
    # Проверка ответов менеджеров администратором (раздел 197).
    _r("POST", rf"/ai-feedback/{_ID}/accept", "ai_review.answer_accept", "Принят ответ менеджера", "ai_review"),
    _r("POST", rf"/ai-feedback/{_ID}/reject", "ai_review.answer_reject", "Отклонён ответ менеджера", "ai_review"),
    _r("POST", rf"/ai-feedback/{_ID}/replace", "ai_review.answer_replace", "Свой ответ вместо ответа менеджера", "ai_review"),
    # — Выгрузки и скачивания (GET).
    _r("GET", r"/export/tenders\.xlsx", "export.tenders", "Тендеры в Excel", "export"),
    _r("GET", r"/export/bitrix24-leads\.csv", "export.bitrix_leads", "Лиды Битрикс24 в CSV", "export"),
    _r("GET", r"/ai-usage/export\.xlsx", "export.ai_usage", "Расход ИИ в Excel", "export"),
    _r("GET", r"/logs/export", "export.logs", "Журнал в файл", "export"),
    _r("GET", rf"/users/{_ID}/report\.pdf", "export.user_report", "Отчёт по пользователю в PDF", "export"),
    _r("GET", r"/meter-market/export\.xlsx", "export.meter_market", "«Рынок ПУ» в Excel", "export"),
    _r("GET", r"/meter-market/explain\.xlsx", "export.meter_market_explain", "Детализация «Рынка ПУ» в Excel", "export"),
    _r("GET", r"/meter-market/edits/export", "export.meter_market_edits", "Журнал правок в файл", "export"),
    _r("GET", rf"{_T}/documents/{_ID}/download", "export.tender_document", "Документ закупки", "export"),
    _r("GET", rf"/software-integrations/documents/{_ID}/file", "export.integration_document", "Документ интеграции", "export"),
    # — Закупки.
    _r("POST", r"/tenders/manual", "tender.manual", "Новая заявка", "tenders"),
    _r("PATCH", rf"{_T}/stage", "tender.stage", "Смена этапа", "tenders"),
    _r("PATCH", rf"{_T}/relevance", "tender.relevance", "Отметка релевантности", "tenders"),
    _r("PATCH", rf"{_T}/assignee", "tender.assignee", "Назначен ответственный", "tenders"),
    _r("PUT", rf"{_T}/bookmark", "tender.bookmark", "В избранное", "tenders"),
    _r("DELETE", rf"{_T}/bookmark", "tender.unbookmark", "Из избранного", "tenders"),
    _r("POST", rf"{_T}/comments", "tender.comment", "Комментарий", "tenders"),
    _r("PUT", rf"{_T}/tags", "tender.tags", "Метки", "tenders"),
    _r("POST", rf"{_T}/documents/upload", "tender.documents_upload", "Загружены документы", "tenders"),
    _r("PATCH", rf"{_T}/documents/{_ID}", "tender.document_edit", "Правка документа", "tenders"),
    _r("POST|DELETE", rf"{_T}/guarantees(/{_ID})?", "tender.guarantees", "Обеспечение", "tenders"),
    _r("PUT", rf"{_T}/monitoring", "tender.monitoring", "Наблюдение за изменениями", "tenders"),
    _r("POST", rf"{_T}/monitoring/check", "tender.monitoring_check", "Проверка изменений", "tenders"),
    _r("POST", rf"{_T}/monitoring/send", "tender.monitoring_send", "Отправка изменений", "tenders"),
    _r("POST", rf"{_T}/(winner|eis-registry)/refresh", "tender.result_refresh", "Обновление итогов", "tenders"),
    _r("POST", rf"{_T}/similar", "tender.similar", "Поиск похожих", "tenders"),
    # Общая правка карточки — форма «Классификация» в «Обзоре»: тип конкурса, регионы, ОКПД2, ИНН.
    # Кнопки «Релевантна/Не релевантна» до 14.12.2026 тоже шли сюда и в отчёте выглядели «Правкой
    # закупки»; теперь у них свой адрес, а старые записи перенесла миграция 0147.
    _r("PATCH", rf"{_T}", "tender.edit", "Правка классификации закупки", "tenders"),
    _r("POST", rf"/integrations/bitrix24/(deals|tenders)/(?P<tender>{_UUID})", "tender.bitrix", "Отправка в Битрикс24", "tenders"),
    _r("POST", r"/sources/poll|/sources/[^/]+/poll", "sources.poll", "Синхронизация площадок", "tenders"),
    # — Каталог продукции: правки автозаполнения (`catalog.edit.*`) отдельно от запусков.
    _r("PUT", r"/products/[^/]+/characteristics", "catalog.edit.characteristics", "Правка характеристик", "catalog"),
    _r("POST", r"/characteristics/[^/]+/verify", "catalog.edit.verify", "Подтверждена характеристика", "catalog"),
    _r("PATCH", r"/products/[^/]+", "catalog.edit.product", "Правка продукта", "catalog"),
    _r("PUT|DELETE", r"/products/[^/]+/registry-records/[^/]+", "catalog.edit.registry", "Правка записи реестра", "catalog"),
    _r("PATCH", r"/si-types/[^/]+", "catalog.edit.si_type", "Правка типа СИ", "catalog"),
    _r("PATCH", r"/manufacturers/[^/]+", "catalog.edit.manufacturer", "Правка производителя", "catalog"),
    _r("PUT", r"/software-integrations/[^/]+", "catalog.edit.integration", "Правка интеграции в ПО", "catalog"),
    _r("POST", r"/catalog/autofill|/manufacturers/[^/]+/autofill|/software-integrations/autofill", "catalog.autofill", "Автозаполнение", "catalog"),
    _r("POST", r"/catalog/import|/catalog/registries/[^/]+/upload|/products/[^/]+/manual-upload", "catalog.import", "Загрузка в каталог", "catalog"),
    _r("POST", r"/manufacturers|/manufacturers/[^/]+/products|/software-integrations", "catalog.create", "Новая запись каталога", "catalog"),
    _r("POST|PUT|PATCH|DELETE", r"/(catalog|manufacturers|products|characteristics|si-types|software-integrations)(/.*)?|/matrix-recalc", "catalog.other", "Обновление каталога", "catalog"),
    # — Аналитика («Рынок ПУ»): правки разметки (`analytics.edit.*`) отдельно от запусков.
    _r("PUT", r"/meter-market/variants/[^/]+(/interface|/smart)?", "analytics.edit.variant", "Правка написания", "analytics"),
    _r("PATCH", r"/meter-market/modifications/[^/]+", "analytics.edit.modification", "Правка модификации", "analytics"),
    _r("POST", r"/meter-market/modifications/[^/]+/attributes/[^/]+/(confirm|reject)", "analytics.edit.attribute", "Проверка значения автозаполнения", "analytics"),
    _r("POST", r"/meter-market/proposals/decide", "analytics.edit.proposals", "Решение по предложениям", "analytics"),
    _r("POST", r"/meter-market/twins/(align|dismiss)", "analytics.edit.twins", "Разбор расхождений", "analytics"),
    _r("POST|PUT|DELETE", r"/meter-market/(types/[^/]+/)?code-entries(/[^/]+)?", "analytics.edit.codes", "Правка расшифровки кодов", "analytics"),
    _r("PATCH", r"/meter-market/types/[^/]+", "analytics.edit.type", "Правка типа ПУ", "analytics"),
    _r("POST", r"/meter-market/types/[^/]+/(smart|modifications)", "analytics.edit.type", "Правка типа ПУ", "analytics"),
    _r("POST", r"/meter-market/(remap|types/markup|types/[^/]+/markup|manufacturers/[^/]+/markup)", "analytics.markup", "Переразметка ИИ", "analytics"),
    _r("POST", r"/meter-market/import", "analytics.import", "Загрузка справочника", "analytics"),
    _r("POST|PUT|PATCH|DELETE", r"/meter-market(/.*)?", "analytics.other", "Обновление «Рынка ПУ»", "analytics"),
    # — Настройки и администрирование.
    _r("POST|PUT|DELETE", r"/relevance/(profiles|terms)(/[^/]+)?|/relevance/recalculate|/relevance/terms/[^/]+", "settings.relevance", "Профили отбора", "settings"),
    _r("PATCH", r"/relevance/terms/[^/]+", "settings.relevance", "Профили отбора", "settings"),
    _r("POST|PATCH|DELETE", r"/users(/[^/]+)?(/(block|unblock|password))?", "settings.users", "Пользователи", "settings"),
    _r("POST|PUT|PATCH|DELETE", r"/(company-profile|company-profiles|company-participations)(/.*)?", "settings.company", "Моя компания", "settings"),
    _r("POST|PUT|PATCH|DELETE", r"/integrations(/.*)?", "settings.integrations", "Интеграции и модели ИИ", "settings"),
    _r("POST|PUT|PATCH|DELETE", r"/(tags|notifications|source-credentials|dictionaries)(/.*)?", "settings.other", "Настройки", "settings"),
    _r("POST", r"/system/update/.*", "settings.update", "Обновление системы", "settings"),
    _r("PATCH|PUT|DELETE", r"/auth/me(/.*)?", "settings.account", "Своя учётная запись", "settings"),
    _r("POST", r"/jobs/[^/]+/cancel", "jobs.cancel", "Остановка задачи", "other"),
]

# Не действия: служебные отметки и предпросмотры, вход/выход (вход пишет эндпоинт — у запроса
# ещё нет токена).
_SKIP = [
    re.compile(rf"^{_T}/monitoring/seen$"),
    # Просмотр карточки — свой счётчик (`tender_views`), не действие.
    re.compile(rf"^{_T}/views$"),
    re.compile(r"^/relevance/profiles/preview$"),
    re.compile(r"^/auth/(login|logout)$"),
    re.compile(r"^/catalog/(documents/check|fgis/lookup)$"),
]

ACTION_LABELS: dict[str, str] = {rule.key: rule.label for rule in RULES}
ACTION_LABELS["auth.login"] = "Вход в систему"
ACTION_LABELS["other"] = "Прочее действие"
ACTION_KINDS: dict[str, str] = {rule.key: rule.kind for rule in RULES}
ACTION_KINDS["auth.login"] = "login"
ACTION_KINDS["other"] = "other"


@dataclass(frozen=True)
class Classified:
    key: str
    kind: str
    tender_id: str | None
    details: str | None


def classify(method: str, path: str) -> Classified | None:
    """Метод и путь запроса → действие или `None` (не считается действием)."""

    method = method.upper()
    path = path.rstrip("/") or "/"
    if path.startswith("/api/"):
        path = path[4:]
    if any(pattern.match(path) for pattern in _SKIP):
        return None
    for rule in RULES:
        if method not in rule.methods:
            continue
        match = rule.pattern.match(path)
        if match:
            tender = match.groupdict().get("tender")
            return Classified(rule.key, rule.kind, tender.lower() if tender else None, None)
    if method == "GET":
        return None
    # Изменение по адресу, которого нет в правилах, — честно «прочее», с адресом в подробностях.
    return Classified("other", "other", None, f"{method} {path}")
