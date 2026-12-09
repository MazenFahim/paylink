"""SQLAlchemy ORM models for Person 3 (Payment Processing).

Matches Phase 1 ER diagram (`er_diagram.puml`):
- payments            : Core payment record + idempotency key + status + biller ref
- payment_transitions : Append-only log of every state transition
- refund_requests     : Separate dispute/refund workflow for Completed payments
"""

from datetime import datetime, timezone
from decimal import Decimal
import uuid

from sqlalchemy import DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Payment(Base):
    """Payment aggregate root (maps to `payments` in ER diagram)."""

    __tablename__ = "payments"
    __table_args__ = (
        # Prevents duplicate payments for the same customer + idempotency key
        UniqueConstraint("customer_id", "idempotency_key", name="uq_customer_idempotency_key"),
    )

    payment_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    payment_reference: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.customer_id"), nullable=False, index=True
    )
    agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agents.agent_id"), nullable=True
    )
    service_id: Mapped[str] = mapped_column(String(36), nullable=False)

    bill_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    service_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    target_input: Mapped[str] = mapped_column(String(100), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False, index=True)

    # Initiated | FundsHeld | SentToBiller | Unknown | Failed | Completed | Rejected | Refunded
    status: Mapped[str] = mapped_column(String(20), default="Initiated", nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    biller_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    inquiry_id: Mapped[str | None] = mapped_column(String(50), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    transitions: Mapped[list["PaymentTransition"]] = relationship(
        back_populates="payment", cascade="all, delete-orphan"
    )


class PaymentTransition(Base):
    """Append-only state transition history for audit & debugging."""

    __tablename__ = "payment_transitions"

    transition_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    payment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("payments.payment_id"), nullable=False, index=True
    )
    from_state: Mapped[str] = mapped_column(String(20), nullable=False)
    to_state: Mapped[str] = mapped_column(String(20), nullable=False)
    reason_event: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)

    payment: Mapped["Payment"] = relationship(back_populates="transitions")


class RefundRequest(Base):
    """Dispute/refund request for an already-Completed payment (does NOT mutate Payment.status)."""

    __tablename__ = "refund_requests"

    refund_request_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    payment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("payments.payment_id"), unique=True, nullable=False
    )
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.customer_id"), nullable=False
    )
    request_reason: Mapped[str] = mapped_column(Text, nullable=False)
    # PENDING | APPROVED | REJECTED
    status: Mapped[str] = mapped_column(String(20), default="PENDING", nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
