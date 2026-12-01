import uuid
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CustomerInnLookup(Base):
    """Итог поиска ИНН заказчика на rusprofile.ru по наименованию и месту (01.12.2026, раздел 143).

    Один заказчик объявляет десятки закупок, поэтому результат хранится по заказчику, а не по
    закупке: повторный поиск того же наименования в том же месте сайт не нагружает. Ненайденное
    и неоднозначное тоже запоминается — до срока повторной попытки (`checked_at`)."""

    __tablename__ = "customer_inn_lookups"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Нормализованное наименование + почтовый индекс или код региона: одноимённые школы и
    # больницы разных городов — разные заказчики.
    lookup_key: Mapped[str] = mapped_column(String(700), nullable=False, unique=True)
    customer_name: Mapped[str] = mapped_column(Text, nullable=False)
    # found | not_found | ambiguous | error
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    inn: Mapped[str | None] = mapped_column(String(12), nullable=True)
    card_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    candidates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
