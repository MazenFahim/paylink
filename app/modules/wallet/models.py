"""SQLAlchemy ORM models for Person 1 (Accounts & Wallet).

Matches Phase 1 ER diagram (`er_diagram.puml`):
- users          : Customer accounts, verification level, status, daily limit
- agents         : Shop/terminal agents linked 1-to-1 to a user
- wallets        : Digital wallet owned by a customer or agent
- ledger_entries : Append-only money-movement log (AVAILABLE & HELD buckets)
- audit_logs     : Append-only security & money-movement audit trail
"""

from datetime import datetime, timezone
from decimal import Decimal
import uuid

from sqlalchemy import DateTime, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    """Customer account table (maps to `users` in ER diagram)."""

    __tablename__ = "users"

    customer_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    full_name: Mapped[str] = mapped_column(String(100), nullable=False)
    mobile_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    national_id: Mapped[str] = mapped_column(String(14), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    push_token: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # UNVERIFIED | BASIC | FULL
    verification_level: Mapped[str] = mapped_column(String(20), default="BASIC", nullable=False)
    # ACTIVE | BLOCKED | SUSPENDED
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", nullable=False)
    daily_payment_limit: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("5000.00"), nullable=False
    )

    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    block_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    agent: Mapped["Agent | None"] = relationship(back_populates="user", uselist=False)


class Agent(Base):
    """Agent profile linked to a user (maps to `agents` in ER diagram)."""

    __tablename__ = "agents"

    agent_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.customer_id"), unique=True, nullable=False
    )
    terminal_id: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    commission_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), default=Decimal("0.0100"), nullable=False
    )
    shop_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)

    user: Mapped["User"] = relationship(back_populates="agent")


class Wallet(Base):
    """Digital wallet owned by a CUSTOMER or AGENT (maps to `wallets` in ER diagram).

    Notice we do NOT store a mutable `balance` column directly!
    Balances are derived from the append-only `ledger_entries` table so every
    piaster is traceable and auditable.
    """

    __tablename__ = "wallets"

    wallet_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    owner_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # CUSTOMER | AGENT
    owner_type: Mapped[str] = mapped_column(String(20), default="CUSTOMER", nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="EGP", nullable=False)
    # ACTIVE | FROZEN
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)

    ledger_entries: Mapped[list["LedgerEntry"]] = relationship(
        back_populates="wallet", cascade="all, delete-orphan"
    )


class LedgerEntry(Base):
    """Append-only money-movement ledger (maps to `ledger_entries` in ER diagram).

    Two balance buckets:
    - AVAILABLE : Spendable balance (increases on TOP_UP / RELEASE / REFUND, decreases on HOLD)
    - HELD      : Reserved funds during an active payment (increases on HOLD, decreases on CAPTURE / RELEASE)

    Never UPDATE or DELETE rows in this table!
    """

    __tablename__ = "ledger_entries"

    entry_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    wallet_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("wallets.wallet_id"), nullable=False, index=True
    )
    # Signed decimal: positive = credit, negative = debit
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # AVAILABLE | HELD
    balance_bucket: Mapped[str] = mapped_column(String(20), nullable=False)
    # TOP_UP | HOLD_DEBIT | HOLD_CREDIT | CAPTURE | RELEASE_DEBIT | RELEASE_CREDIT | REFUND | COMMISSION
    entry_type: Mapped[str] = mapped_column(String(30), nullable=False)
    # Links this movement back to a payment_id or top-up reference
    related_reference: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)

    wallet: Mapped["Wallet"] = relationship(back_populates="ledger_entries")


class AuditLog(Base):
    """Append-only audit trail for money movements and account changes."""

    __tablename__ = "audit_logs"

    audit_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    actor_id: Mapped[str] = mapped_column(String(50), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(30), nullable=False)
    action_type: Mapped[str] = mapped_column(String(50), nullable=False)
    target_entity: Mapped[str] = mapped_column(String(50), nullable=False)
    target_entity_ref: Mapped[str] = mapped_column(String(100), nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    before_state: Mapped[str | None] = mapped_column(String(50), nullable=True)
    after_state: Mapped[str | None] = mapped_column(String(50), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
