import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WinnerSource:
    """Откуда взят победитель: договор в реестре ЕИС — факт, итоговый протокол — раньше
    договора, но это ещё не подпись."""

    CONTRACT = "contract"
    PROTOCOL = "protocol"


class TenderWinner(Base):
    """Итог завершённой закупки: кто победил (01.12.2026, раздел 148 ARCHITECTURE.md).

    Одна строка на закупку — у основной записи группы (`tender_twins`), как разбор и протоколы:
    у записей ЕИС, площадки и Госплана одна процедура и один победитель. Строка заводится и без
    победителя — в ней счётчик попыток и срок следующей проверки, чтобы планировщик не опрашивал
    ЕИС по одной и той же закупке каждый час. Заполняет `tender_winner_service`."""

    __tablename__ = "tender_winners"

    tender_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenders.id", ondelete="CASCADE"), primary_key=True
    )
    winner_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    winner_inn: Mapped[str | None] = mapped_column(String(12), nullable=True)
    winner_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    # Победитель — одно из наших юрлиц (ИНН из «Моей компании»).
    is_ours: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    # Откуда взят договор (`source`) и откуда — наименование победителя (`winner_source`): у 223-ФЗ
    # договор есть в открытых данных ЕИС, а поставщика в нём нет — победителя даёт итоговый
    # протокол (19.12.2026, раздел 231).
    source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    winner_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    contract_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    contract_status: Mapped[str | None] = mapped_column(String(60), nullable=True)
    execution_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    contract_number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    concluded_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    found_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
