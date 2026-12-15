import uuid
from datetime import datetime, date, timezone
from decimal import Decimal
from sqlalchemy import String, Boolean, Integer, Numeric, DateTime, Date, Text, ForeignKey
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _uuid() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Biller(Base):
    __tablename__ = "billers"

    biller_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    biller_code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    biller_name: Mapped[str] = mapped_column(String(100), nullable=False)
    adapter_type: Mapped[str] = mapped_column(String(50), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    services: Mapped[list["BillerService"]] = relationship(back_populates="biller")


class BillerService(Base):
    __tablename__ = "biller_services"

    service_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    biller_id: Mapped[str] = mapped_column(ForeignKey("billers.biller_id"), nullable=False)
    service_code: Mapped[str] = mapped_column(String(50), nullable=False)
    service_name: Mapped[str] = mapped_column(String(100), nullable=False)
    required_input_field: Mapped[str] = mapped_column(String(50), nullable=False)
    min_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    max_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    supports_live_inquiry: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    biller: Mapped["Biller"] = relationship(back_populates="services")


class FeeRule(Base):
    __tablename__ = "fee_rules"

    fee_rule_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    biller_id: Mapped[str | None] = mapped_column(ForeignKey("billers.biller_id"), nullable=True)
    service_id: Mapped[str | None] = mapped_column(ForeignKey("biller_services.service_id"), nullable=True)
    fee_type: Mapped[str] = mapped_column(String(20), nullable=False)  # FIXED, PERCENTAGE, TIERED
    fixed_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    percentage_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    min_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    tier_threshold: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    tier1_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    tier2_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Promotion(Base):
    __tablename__ = "promotions"

    promotion_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    biller_id: Mapped[str] = mapped_column(ForeignKey("billers.biller_id"), nullable=False)
    promo_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0.00"), nullable=False)
    start_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timezone: Mapped[str] = mapped_column(String(50), default="Africa/Cairo", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class SystemLimit(Base):
    __tablename__ = "system_limits"

    limit_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    config_key: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    config_value: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class SettlementFile(Base):
    __tablename__ = "settlement_files"

    file_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    biller_id: Mapped[str] = mapped_column(ForeignKey("billers.biller_id"), nullable=False)
    file_name: Mapped[str] = mapped_column(String(150), nullable=False)
    settlement_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_records: Mapped[int] = mapped_column(Integer, nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="PROCESSED", nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ReconciliationRecord(Base):
    __tablename__ = "reconciliation_records"

    reconciliation_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    settlement_file_id: Mapped[str] = mapped_column(ForeignKey("settlement_files.file_id"), nullable=False)
    biller_id: Mapped[str] = mapped_column(ForeignKey("billers.biller_id"), nullable=False)
    payment_reference: Mapped[str | None] = mapped_column(String(50), nullable=True)
    biller_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    discrepancy_type: Mapped[str] = mapped_column(String(50), nullable=False)
    paylink_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    biller_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="OPEN", nullable=False)
    resolution_action: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)