"""Внешний REST API для получения данных о тендерах (раздел 5.10 ТЗ, Этап 13).

Отдельный роутер и отдельная аутентификация — по ключу в заголовке `X-API-Key`, а не по
пользовательскому JWT: интеграции нужен постоянный доступ без входа по паролю и без
восьмичасового срока жизни токена.

Ответы намеренно «плоские» и самодостаточные: интеграция на стороне Bitrix24 не должна
ходить в наш справочник регионов, чтобы расшифровать код, или считать процент победителя по
матрице. Всё, что нужно для создания лида, приходит одним объектом — включая уже собранный
маппинг на поля CRM (`/leads`).

Реальных вызовов к Bitrix24 здесь нет: ТЗ выносит их во вторую очередь. Это именно
источник данных для будущей интеграции.
"""

import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.analysis import ComplianceMatrixEntry, Requirement, WinPercentage
from app.models.api_client import ApiClient
from app.models.manufacturer import Manufacturer
from app.models.tender import Tender
from app.schemas.integration import (
    IntegrationCustomerHistoryOut,
    IntegrationLeadPage,
    IntegrationTenderDetailOut,
    IntegrationTenderPage,
)
from app.services import bitrix_service
from app.services.tender_service import TenderFilters, apply_tender_filters

router = APIRouter(prefix="/integration/v1", tags=["integration"])

MAX_PAGE_SIZE = 500


def require_api_client(
    db: Session = Depends(get_db),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> ApiClient:
    from app.services.api_client_service import authenticate

    client = authenticate(db, x_api_key)
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный или отозванный ключ доступа. Ключ передаётся в заголовке X-API-Key.",
        )
    return client


def parse_updated_since(value: str | None) -> datetime | None:
    """Разбирает момент времени из query-параметра.

    Принимается не `datetime`, а строка, потому что смещение часового пояса в ISO 8601
    пишется через `+` («2026-09-01T12:00:00+03:00»), а `+` в query-строке означает пробел.
    Клиент, забывший про URL-кодирование, получал бы 422 с невнятным «invalid datetime» —
    ошибка, на поиск которой уходит вечер. Восстанавливаем пробел обратно в `+` (в корректной
    дате пробела быть не может) и принимаем суффикс `Z`.
    """

    if value is None or not value.strip():
        return None

    normalized = value.strip().replace(" ", "+")
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"

    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Параметр updated_since должен быть моментом времени в формате ISO 8601, "
                "например 2026-09-01T12:00:00Z"
            ),
        ) from exc

    # Наивное время считаем UTC: сравнение с `updated_at` (timestamptz) иначе упадёт.
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _filters(
    updated_since: datetime | None,
    only_relevant: bool,
    min_win_percentage: float | None,
) -> TenderFilters:
    """Фильтры выборки для интеграции.

    `updated_since` — главный параметр: интеграция забирает изменения порциями, а не всю
    базу каждый раз. Остальные два отражают типичный сценарий CRM — заводить лиды только по
    тем закупкам, которые действительно интересны.
    """

    # Внешней CRM — только стандартный канал: закупки Госплана повторяют ЕИС, и лид
    # заводился бы дважды.
    filters = TenderFilters(feed="standard")
    if only_relevant:
        filters.relevance_statuses = ["new", "confirmed"]
    if min_win_percentage is not None:
        filters.win_percentage_min = Decimal(str(min_win_percentage))
    return filters


@router.get("/tenders", response_model=IntegrationTenderPage)
def list_tenders_for_integration(
    updated_since: str | None = Query(
        default=None,
        description=(
            "Только тендеры, изменённые после указанного момента (ISO 8601, например "
            "2026-09-01T12:00:00Z)"
        ),
    ),
    only_relevant: bool = Query(default=True, description="Исключить отклонённые вручную"),
    min_win_percentage: float | None = Query(default=None, ge=0, le=100),
    limit: int = Query(default=100, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _client: ApiClient = Depends(require_api_client),
) -> IntegrationTenderPage:
    """Список тендеров для внешней системы."""

    since = parse_updated_since(updated_since)
    query = apply_tender_filters(
        select(Tender), _filters(since, only_relevant, min_win_percentage)
    )
    if since is not None:
        query = query.where(Tender.updated_at > since)

    total = len(db.scalars(query).all())
    rows = db.scalars(
        query.order_by(Tender.updated_at.desc()).limit(limit).offset(offset)
    ).all()

    return IntegrationTenderPage(
        items=[_tender_payload(db, tender) for tender in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/customer-history", response_model=IntegrationCustomerHistoryOut)
def get_customer_history_for_integration(
    customer_inn: str = Query(description="ИНН заказчика: 10 или 12 цифр"),
    okpd2: str = Query(description="Код ОКПД2, например 26.51.63.130"),
    as_of: date | None = Query(default=None, description="Дата проверки; история за предшествующий год"),
    title: str | None = Query(default=None, max_length=300, description="Предмет ожидаемой закупки для приоритизации"),
    db: Session = Depends(get_db),
    _client: ApiClient = Depends(require_api_client),
) -> IntegrationCustomerHistoryOut:
    """Завершённые закупки заказчика по ОКПД2 за год — по запросу Bitrix24 до публикации."""

    digits = re.sub(r"\D", "", customer_inn or "")
    if digits != (customer_inn or "").strip() or len(digits) not in (10, 12):
        raise HTTPException(status_code=422, detail="customer_inn должен содержать 10 или 12 цифр без пробелов и букв.")
    if not re.fullmatch(r"\d{2}(?:\.\d{2}){1,4}(?:\.\d{1,3})?", okpd2 or ""):
        raise HTTPException(status_code=422, detail="okpd2 должен быть кодом вида 26.51.63.130.")
    if len(digits) == 12:
        raise HTTPException(
            status_code=422,
            detail="История по ИНН индивидуального предпринимателя недоступна: открытые данные ЕИС ищут "
                   "заказчика только по ИНН организации (10 цифр).",
        )
    from app.adapters.eis_registries import EisRegistryError
    from app.services import eis_registry_service

    checked_for = as_of or date.today()
    try:
        result = eis_registry_service.customer_history_for(
            db,
            customer_inn=digits,
            okpd2_code=okpd2,
            title=title or "",
            as_of=checked_for,
            fetch_qualification_documents=True,
            completed_only=True,
        )
    except (eis_registry_service.CustomerHistoryUnavailable, EisRegistryError, httpx.HTTPError) as exc:
        # Источник не ответил — 503 с причиной, а не пустая история (раздел 231).
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Не удалось получить историю заказчика из ЕИС: {exc}",
        ) from exc
    return IntegrationCustomerHistoryOut(
        customer_inn=digits,
        okpd2=okpd2,
        as_of=checked_for,
        checked_at=result["checked_at"],
        items=result["items"],
        warnings=result["warnings"],
        complete=result.get("complete", True),
        incomplete_reasons=result.get("incomplete_reasons", []),
        sources=result.get("sources", []),
    )


@router.get("/tenders/{tender_id}", response_model=IntegrationTenderDetailOut)
def get_tender_for_integration(
    tender_id: uuid.UUID,
    db: Session = Depends(get_db),
    _client: ApiClient = Depends(require_api_client),
) -> IntegrationTenderDetailOut:
    """Полная карточка: тендер, требования и оценки соответствия по производителям."""

    tender = db.get(Tender, tender_id)
    if tender is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Тендер не найден")

    requirements = db.scalars(
        select(Requirement).where(Requirement.tender_id == tender.id).order_by(Requirement.created_at)
    ).all()

    percentages = db.execute(
        select(WinPercentage, Manufacturer)
        .join(Manufacturer, Manufacturer.id == WinPercentage.manufacturer_id)
        .where(WinPercentage.tender_id == tender.id, WinPercentage.is_current.is_(True))
        .order_by(Manufacturer.is_mirtek.desc(), WinPercentage.percentage.desc())
    ).all()

    entries_count = len(
        db.scalars(
            select(ComplianceMatrixEntry.id).where(ComplianceMatrixEntry.tender_id == tender.id)
        ).all()
    )

    return IntegrationTenderDetailOut(
        **_tender_payload(db, tender).model_dump(),
        requirements=[
            {
                "id": requirement.id,
                "text": requirement.text,
                "criticality": requirement.criticality,
                "category": requirement.category,
                "verified_by_user": requirement.verified_by_user,
            }
            for requirement in requirements
        ],
        win_percentages=[
            {
                "manufacturer": manufacturer.name,
                "is_mirtek": manufacturer.is_mirtek,
                "percentage": float(percentage.percentage),
                "requirements_total": percentage.requirements_total,
                "requirements_scored": percentage.requirements_scored,
            }
            for percentage, manufacturer in percentages
        ],
        compliance_entries_count=entries_count,
    )


@router.get("/leads", response_model=IntegrationLeadPage)
def list_leads_for_integration(
    updated_since: str | None = Query(default=None),
    only_relevant: bool = Query(default=True),
    min_win_percentage: float | None = Query(default=None, ge=0, le=100),
    limit: int = Query(default=100, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
    _client: ApiClient = Depends(require_api_client),
) -> IntegrationLeadPage:
    """Те же тендеры, уже разложенные по полям лида Bitrix24.

    Отдельный эндпоинт, а не параметр формата у `/tenders`: маппинг на CRM — это решение о
    том, что считать названием лида, стадией и ответственным, и держать его на стороне
    интеграции значило бы дублировать его в каждой системе, которая к нам подключится.
    """

    since = parse_updated_since(updated_since)
    query = apply_tender_filters(
        select(Tender), _filters(since, only_relevant, min_win_percentage)
    )
    if since is not None:
        query = query.where(Tender.updated_at > since)

    rows = db.scalars(query.order_by(Tender.updated_at.desc()).limit(limit)).all()

    return IntegrationLeadPage(
        items=[bitrix_service.build_lead(db, tender) for tender in rows],
        fields=[{"key": key, "title": title} for key, title in bitrix_service.LEAD_FIELDS],
        total=len(rows),
    )


def _tender_payload(db: Session, tender: Tender):
    from app.schemas.integration import IntegrationTenderOut

    win_percentage = db.execute(
        select(WinPercentage.percentage)
        .join(Manufacturer, Manufacturer.id == WinPercentage.manufacturer_id)
        .where(
            WinPercentage.tender_id == tender.id,
            Manufacturer.is_mirtek.is_(True),
            WinPercentage.is_current.is_(True),
        )
    ).scalar_one_or_none()

    return IntegrationTenderOut(
        id=tender.id,
        external_id=tender.external_id,
        title=tender.title,
        source=tender.source.name if tender.source else "",
        source_key=tender.source.key if tender.source else "",
        source_url=tender.source_url,
        customer_name=tender.customer_name,
        organizer_name=tender.organizer_name,
        procurement_method=tender.procurement_method,
        status=tender.status,
        relevance_status=tender.relevance_status,
        price=float(tender.price) if tender.price is not None else None,
        currency=tender.currency,
        publish_date=tender.publish_date,
        application_start=tender.application_start,
        application_end=tender.application_end,
        okpd2_code=tender.okpd2_code,
        tender_type=tender.tender_type,
        region_organizer_code=tender.region_organizer_code,
        region_delivery_code=tender.region_delivery_code,
        federal_district_code=tender.federal_district_code,
        ai_comment=tender.ai_comment,
        win_percentage=float(win_percentage) if win_percentage is not None else None,
        created_at=tender.created_at,
        updated_at=tender.updated_at,
    )


@router.get("/health")
def integration_health(_client: ApiClient = Depends(require_api_client)) -> dict:
    """Проверка ключа: интеграции нужен способ убедиться, что доступ жив, не выгружая данные."""

    return {
        "status": "ok",
        "server_time": datetime.now(timezone.utc).isoformat(),
        # Подсказка о типичном шаге инкрементальной выборки: сутки назад — безопасное окно
        # для первого запроса после простоя.
        "suggested_updated_since": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
    }
