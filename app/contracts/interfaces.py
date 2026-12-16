"""Shared cross-module contracts (interfaces & DTOs).

These contracts allow Person 1 (Wallet), Person 2 (Business Rules),
Person 3 (Payments), and Person 4 (Biller Integrations & Notifications)
to develop and test in parallel without blocking each other.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Protocol


# ---------------------------------------------------------------------------
# Shared Enums & Money Conventions
# ---------------------------------------------------------------------------

class VerificationLevel(str, Enum):
    UNVERIFIED = "UNVERIFIED"
    BASIC = "BASIC"
    FULL = "FULL"


class AccountStatus(str, Enum):
    ACTIVE = "ACTIVE"
    BLOCKED = "BLOCKED"
    SUSPENDED = "SUSPENDED"


class BillerOutcomeStatus(str, Enum):
    """Normalized outcome returned by any Biller Adapter (Person 4)."""

    CONFIRMED = "CONFIRMED"  # Biller definitively accepted the payment
    PENDING = "PENDING"      # Async biller (e.g. TopUpNet) accepted and will callback later
    REFUSED = "REFUSED"      # Biller definitively rejected the payment
    TIMEOUT = "TIMEOUT"      # No answer within 10s -> payment becomes Unknown


# ---------------------------------------------------------------------------
# DTOs exchanged between modules
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WalletBalanceDTO:
    wallet_id: str
    available_balance: Decimal
    held_balance: Decimal
    currency: str = "EGP"


@dataclass(frozen=True)
class CustomerAccountDTO:
    customer_id: str
    full_name: str
    verification_level: VerificationLevel
    status: AccountStatus
    daily_payment_limit: Decimal
    blocked_until: datetime | None = None
    mobile_number: str = ""
    email: str = ""
    push_token: str | None = None


@dataclass(frozen=True)
class FeeCalculationDTO:
    bill_amount: Decimal
    service_fee: Decimal
    total_amount: Decimal
    agent_commission: Decimal = Decimal("0.00")


@dataclass(frozen=True)
class FraudCheckResultDTO:
    approved: bool
    reason: str | None = None
    rejection_code: str | None = None
    trigger_temp_block: bool = False
    block_duration_minutes: int = 10


@dataclass(frozen=True)
class BillerPaymentResultDTO:
    status: BillerOutcomeStatus
    biller_reference: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class PaymentEvent:
    """Domain event emitted by Person 3 (Observer Pattern) for Person 4 & Audit."""

    event_type: str  # e.g. "payment.completed", "payment.failed", "payment.unknown"
    payment_id: str
    payment_reference: str
    customer_id: str
    amount: Decimal
    status: str
    biller_code: str = ""
    biller_name: str = ""
    bill_amount: Decimal = Decimal("0.00")
    service_fee: Decimal = Decimal("0.00")
    failure_reason: str | None = None
    refunded: bool = False
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


# ---------------------------------------------------------------------------
# Module Interfaces (Protocols)
# ---------------------------------------------------------------------------

class WalletServiceProtocol(Protocol):
    """Contract provided by Person 1 (Accounts & Wallet) to Person 3 & Person 2."""

    def get_balance(self, wallet_id: str) -> WalletBalanceDTO: ...

    def hold_funds(self, wallet_id: str, amount: Decimal, payment_id: str) -> None: ...

    def capture_hold(self, wallet_id: str, amount: Decimal, payment_id: str) -> None: ...

    def release_hold(self, wallet_id: str, amount: Decimal, payment_id: str) -> None: ...

    def refund(self, wallet_id: str, amount: Decimal, payment_id: str, reason: str) -> None: ...

    def credit_commission(self, agent_id: str, amount: Decimal, payment_id: str) -> None: ...

    def apply_temporary_block(self, customer_id: str, minutes: int, reason: str) -> None: ...

    def get_customer_account(self, customer_id: str) -> CustomerAccountDTO: ...


class BusinessRulesProtocol(Protocol):
    """Contract provided by Person 2 (Biller Catalog, Fees & Fraud) to Person 3."""

    def validate_service_and_calculate_fee(
        self,
        service_id: str,
        bill_amount: Decimal,
        target_input: str,
        agent_id: str | None = None,
    ) -> FeeCalculationDTO: ...

    def run_fraud_and_limit_checks(
        self,
        customer: CustomerAccountDTO,
        total_amount: Decimal,
        *,
        service_id: str = "",
        bill_amount: Decimal | None = None,
        today_spent: Decimal = Decimal("0.00"),
        recent_attempts_60s: int = 0,
    ) -> FraudCheckResultDTO: ...


class BillerAdapterProtocol(Protocol):
    """Contract provided by Person 4 (Biller Integrations) to Person 3."""

    def submit_payment(
        self,
        service_id: str,
        payment_reference: str,
        target_input: str,
        bill_amount: Decimal,
    ) -> BillerPaymentResultDTO: ...

    def query_payment_status(
        self,
        service_id: str,
        payment_reference: str,
    ) -> BillerPaymentResultDTO: ...


class PaymentEventListener(Protocol):
    """Observer interface implemented by Notification / Audit listeners."""

    def handle(self, event: PaymentEvent) -> None: ...
