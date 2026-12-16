"""Business logic for Person 1 (Accounts & Wallet).

Key architectural rules enforced here:
1. Append-only Ledger: balances are computed from `ledger_entries` (never overwritten).
2. Two-bucket model: `AVAILABLE` vs `HELD` funds.
3. Concurrency safety: `_get_wallet_for_update()` uses row-level locking
   (`SELECT ... FOR UPDATE` on PostgreSQL) + a Python lock for SQLite tests
   so concurrent payments can NEVER drive a wallet balance negative.
4. Exactly-once hold resolution: a hold for a `payment_id` can be captured or
   released at most once.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import threading
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.contracts.interfaces import (
    AccountStatus,
    CustomerAccountDTO,
    VerificationLevel,
    WalletBalanceDTO,
)
from app.core.config import settings
from app.modules.wallet.exceptions import (
    AccountBlockedError,
    AgentNotFoundError,
    CardDeclinedError,
    CustomerNotFoundError,
    DuplicateCustomerError,
    HoldAlreadyProcessedError,
    HoldNotFoundError,
    InsufficientFundsError,
    InvalidAmountError,
    WalletNotFoundError,
)
from app.modules.wallet.models import Agent, AuditLog, LedgerEntry, User, Wallet
from app.modules.wallet.schemas import AgentCreateRequest, CustomerCreateRequest

# Process-level lock used alongside DB row locks (ensures concurrency safety even in SQLite tests)
_WALLET_LOCK = threading.Lock()


class WalletService:
    """Implements WalletServiceProtocol for Person 3 (Payments) and Person 2 (Rules)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # -----------------------------------------------------------------------
    # Account & Balance Queries / Helpers
    # -----------------------------------------------------------------------

    def create_customer(self, payload: CustomerCreateRequest) -> tuple[User, Wallet]:
        """Register a new customer and automatically open an EGP wallet."""
        if self.db.scalar(select(User.customer_id).where(User.mobile_number == payload.mobile_number)):
            raise DuplicateCustomerError("mobile_number is already registered")
        if self.db.scalar(select(User.customer_id).where(User.email == str(payload.email))):
            raise DuplicateCustomerError("email is already registered")
        if self.db.scalar(select(User.customer_id).where(User.national_id == payload.national_id)):
            raise DuplicateCustomerError("national_id is already registered")

        daily_limit = (
            settings.verified_daily_limit
            if payload.verification_level == VerificationLevel.FULL
            else settings.basic_daily_limit
        )
        password_hash = hashlib.sha256(payload.password.encode("utf-8")).hexdigest()
        user = User(
            full_name=payload.full_name,
            mobile_number=payload.mobile_number,
            email=str(payload.email),
            national_id=payload.national_id,
            password_hash=password_hash,
            push_token=payload.push_token,
            verification_level=payload.verification_level.value,
            status=AccountStatus.ACTIVE.value,
            daily_payment_limit=daily_limit,
        )
        self.db.add(user)
        try:
            self.db.flush()  # Populate user.customer_id before creating the wallet
        except IntegrityError as exc:
            self.db.rollback()
            raise DuplicateCustomerError("Customer identifier is already registered") from exc

        wallet = Wallet(
            owner_id=user.customer_id,
            owner_type="CUSTOMER",
            currency="EGP",
            status="ACTIVE",
        )
        self.db.add(wallet)
        self.db.flush()
        self._record_audit(
            actor_id=user.customer_id,
            actor_role="CUSTOMER",
            action_type="CUSTOMER_CREATED",
            target_entity="wallet",
            target_entity_ref=wallet.wallet_id,
            reason="New customer registration and wallet creation",
        )
        self.db.commit()
        self.db.refresh(user)
        self.db.refresh(wallet)
        return user, wallet

    def upgrade_to_verified(self, customer_id: str, actor_id: str = "support") -> CustomerAccountDTO:
        """Upgrade a customer to verified level and raise their daily payment limit (FR-2)."""
        user = self.db.get(User, customer_id)
        if not user:
            raise CustomerNotFoundError(f"Customer {customer_id} not found")
        if user.verification_level != VerificationLevel.FULL.value:
            user.verification_level = VerificationLevel.FULL.value
            user.daily_payment_limit = settings.verified_daily_limit
            self._record_audit(
                actor_id=actor_id,
                actor_role="SUPPORT",
                action_type="CUSTOMER_VERIFIED",
                target_entity="user",
                target_entity_ref=user.customer_id,
                reason="Customer upgraded to verified level",
            )
            self.db.commit()
            self.db.refresh(user)
        return self.get_customer_account(customer_id)

    def block_customer(self, customer_id: str, reason: str, actor_id: str = "support") -> CustomerAccountDTO:
        """Manually block a customer account with an audit reason (FR-21)."""
        user = self.db.get(User, customer_id)
        if not user:
            raise CustomerNotFoundError(f"Customer {customer_id} not found")
        if user.status != AccountStatus.BLOCKED.value:
            user.status = AccountStatus.BLOCKED.value
            user.block_reason = reason
            self._record_audit(
                actor_id=actor_id,
                actor_role="SUPPORT",
                action_type="CUSTOMER_BLOCKED",
                target_entity="user",
                target_entity_ref=user.customer_id,
                reason=reason,
            )
            self.db.commit()
            self.db.refresh(user)
        return self.get_customer_account(customer_id)

    def unblock_customer(self, customer_id: str, reason: str, actor_id: str = "support") -> CustomerAccountDTO:
        """Unblock a customer account and restore active status (FR-21)."""
        user = self.db.get(User, customer_id)
        if not user:
            raise CustomerNotFoundError(f"Customer {customer_id} not found")
        if user.status != AccountStatus.ACTIVE.value or user.blocked_until is not None:
            user.status = AccountStatus.ACTIVE.value
            user.blocked_until = None
            user.block_reason = None
            self._record_audit(
                actor_id=actor_id,
                actor_role="SUPPORT",
                action_type="CUSTOMER_UNBLOCKED",
                target_entity="user",
                target_entity_ref=user.customer_id,
                reason=reason,
            )
            self.db.commit()
            self.db.refresh(user)
        return self.get_customer_account(customer_id)

    def apply_temporary_block(self, customer_id: str, minutes: int, reason: str) -> None:
        """Temporarily block a customer account due to velocity limit exceedance (FR-19)."""
        user = self.db.get(User, customer_id)
        if not user:
            raise CustomerNotFoundError(f"Customer {customer_id} not found")
        user.status = AccountStatus.BLOCKED.value
        user.blocked_until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
        user.block_reason = reason
        self._record_audit(
            actor_id="SYSTEM",
            actor_role="FRAUD_ENGINE",
            action_type="VELOCITY_TEMP_BLOCK",
            target_entity="user",
            target_entity_ref=user.customer_id,
            reason=reason,
        )
        self.db.commit()

    def create_agent(self, payload: AgentCreateRequest) -> tuple[Agent, Wallet]:
        """Register an existing user as an agent and open their agent commission wallet."""
        user = self.db.get(User, payload.customer_id)
        if not user:
            raise CustomerNotFoundError(f"Customer {payload.customer_id} not found")
        agent = Agent(
            customer_id=payload.customer_id,
            terminal_id=payload.terminal_id,
            shop_name=payload.shop_name,
            commission_rate=settings.agent_commission_rate,
        )
        self.db.add(agent)
        self.db.flush()
        wallet = Wallet(
            owner_id=agent.agent_id,
            owner_type="AGENT",
            currency="EGP",
            status="ACTIVE",
        )
        self.db.add(wallet)
        self.db.commit()
        self.db.refresh(agent)
        self.db.refresh(wallet)
        return agent, wallet

    def get_customer_account(self, customer_id: str) -> CustomerAccountDTO:
        """Return customer status, verification level, and daily limit (for P2 & P3)."""
        user = self.db.get(User, customer_id)
        if not user:
            raise CustomerNotFoundError(f"Customer {customer_id} not found")
        return CustomerAccountDTO(
            customer_id=user.customer_id,
            full_name=user.full_name,
            verification_level=VerificationLevel(user.verification_level),
            status=AccountStatus(user.status),
            daily_payment_limit=Decimal(user.daily_payment_limit),
            blocked_until=user.blocked_until,
            mobile_number=user.mobile_number,
            email=user.email,
            push_token=user.push_token,
        )

    def get_wallet_by_owner(self, owner_id: str) -> Wallet:
        """Look up the wallet belonging to a customer or agent."""
        wallet = self.db.scalar(select(Wallet).where(Wallet.owner_id == owner_id))
        if not wallet:
            raise WalletNotFoundError(f"Wallet for owner {owner_id} not found")
        return wallet

    def _get_wallet_for_update(self, wallet_id: str) -> Wallet:
        """Fetch and lock a wallet row inside the current DB transaction."""
        stmt = select(Wallet).where(Wallet.wallet_id == wallet_id).with_for_update()
        wallet = self.db.scalar(stmt)
        if not wallet:
            raise WalletNotFoundError(f"Wallet {wallet_id} not found")
        if wallet.status != "ACTIVE":
            raise AccountBlockedError(f"Wallet {wallet_id} is not active ({wallet.status})")
        if wallet.owner_type == "CUSTOMER":
            user = self.db.get(User, wallet.owner_id)
            if user and user.status != AccountStatus.ACTIVE.value:
                blocked_until = user.blocked_until
                if blocked_until is not None and blocked_until.tzinfo is None:
                    blocked_until = blocked_until.replace(tzinfo=timezone.utc)
                if blocked_until is None or blocked_until > datetime.now(timezone.utc):
                    raise AccountBlockedError(f"Customer account {user.customer_id} is {user.status}")
        return wallet

    def _compute_bucket_balance(self, wallet_id: str, bucket: str) -> Decimal:
        """Sum all append-only ledger entries for a given bucket (AVAILABLE or HELD)."""
        stmt = select(func.coalesce(func.sum(LedgerEntry.amount), Decimal("0.00"))).where(
            LedgerEntry.wallet_id == wallet_id,
            LedgerEntry.balance_bucket == bucket,
        )
        total = self.db.scalar(stmt)
        return Decimal(total or "0.00").quantize(Decimal("0.01"))

    def get_balance(self, wallet_id: str) -> WalletBalanceDTO:
        """Return current AVAILABLE and HELD balances computed from the ledger."""
        wallet = self.db.get(Wallet, wallet_id)
        if not wallet:
            raise WalletNotFoundError(f"Wallet {wallet_id} not found")
        return WalletBalanceDTO(
            wallet_id=wallet.wallet_id,
            available_balance=self._compute_bucket_balance(wallet_id, "AVAILABLE"),
            held_balance=self._compute_bucket_balance(wallet_id, "HELD"),
            currency=wallet.currency,
        )

    def get_ledger_entries(self, wallet_id: str) -> list[LedgerEntry]:
        """Return all ledger entries for a wallet ordered newest first (US-04)."""
        wallet = self.db.get(Wallet, wallet_id)
        if not wallet:
            raise WalletNotFoundError(f"Wallet {wallet_id} not found")
        stmt = (
            select(LedgerEntry)
            .where(LedgerEntry.wallet_id == wallet_id)
            .order_by(LedgerEntry.created_at.desc(), LedgerEntry.entry_id.desc())
        )
        return list(self.db.scalars(stmt).all())

    def _has_entry(self, wallet_id: str, payment_id: str, entry_types: tuple[str, ...]) -> bool:
        """Check if a ledger entry already exists for (wallet_id, payment_id, entry_types)."""
        stmt = select(LedgerEntry.entry_id).where(
            LedgerEntry.wallet_id == wallet_id,
            LedgerEntry.related_reference == payment_id,
            LedgerEntry.entry_type.in_(entry_types),
        )
        return self.db.scalar(stmt) is not None

    def _record_audit(
        self,
        actor_id: str,
        actor_role: str,
        action_type: str,
        target_entity: str,
        target_entity_ref: str,
        reason: str,
        amount: Decimal | None = None,
    ) -> None:
        """Append an immutable audit log record."""
        self.db.add(
            AuditLog(
                actor_id=actor_id,
                actor_role=actor_role,
                action_type=action_type,
                target_entity=target_entity,
                target_entity_ref=target_entity_ref,
                amount=amount,
                reason=reason,
                correlation_id=str(uuid.uuid4()),
            )
        )

    # -----------------------------------------------------------------------
    # Money-Movement Operations (Append-Only Ledger)
    # -----------------------------------------------------------------------

    def top_up(
        self,
        wallet_id: str,
        amount: Decimal,
        reference: str = "",
        description: str | None = None,
        source: str = "card",
        card_token: str | None = None,
        agent_id: str | None = None,
    ) -> WalletBalanceDTO:
        with _WALLET_LOCK:
            if amount <= 0:
                raise InvalidAmountError()
            if source == "card" and card_token and (card_token == "tok_declined" or card_token.endswith("0002")):
                raise CardDeclinedError("Simulated card was declined")
            if source == "agent_cash":
                if not agent_id or not self.db.get(Agent, agent_id):
                    raise AgentNotFoundError(f"Agent {agent_id} not found for cash top-up")

            wallet = self._get_wallet_for_update(wallet_id)
            entry_type = "TOP_UP_AGENT_CASH" if source == "agent_cash" else "TOP_UP"
            entry_desc = description or (
                f"Agent cash top-up by {agent_id}" if source == "agent_cash" else "Wallet top-up"
            )
            entry = LedgerEntry(
                wallet_id=wallet.wallet_id,
                amount=amount,
                balance_bucket="AVAILABLE",
                entry_type=entry_type,
                related_reference=reference or f"TOPUP-{uuid.uuid4().hex[:8]}",
                description=entry_desc,
            )
            self.db.add(entry)
            self._record_audit(
                actor_id=agent_id if source == "agent_cash" and agent_id else wallet.owner_id,
                actor_role="AGENT" if source == "agent_cash" else wallet.owner_type,
                action_type="WALLET_TOP_UP",
                target_entity="wallet",
                target_entity_ref=wallet.wallet_id,
                amount=amount,
                reason=entry_desc,
            )
            self.db.commit()
        return self.get_balance(wallet_id)


    def hold_funds(self, wallet_id: str, amount: Decimal, payment_id: str) -> None:
        with _WALLET_LOCK:
            if amount <= 0:
                raise InvalidAmountError()
            wallet = self._get_wallet_for_update(wallet_id)
            if self._has_entry(wallet_id, payment_id, ("HOLD_DEBIT",)):
                raise HoldAlreadyProcessedError()
            if self._compute_bucket_balance(wallet_id, "AVAILABLE") < amount:
                raise InsufficientFundsError()
            availEntry = LedgerEntry(
                wallet_id=wallet.wallet_id,
                amount=-amount,
                balance_bucket="AVAILABLE",
                entry_type="HOLD_DEBIT",
                related_reference=payment_id
            )
            holdEntry = LedgerEntry(
                wallet_id=wallet.wallet_id,
                amount=amount,
                balance_bucket="HELD",
                entry_type="HOLD_CREDIT",
                related_reference=payment_id
            )
            self.db.add_all([availEntry, holdEntry])
            self._record_audit(
                actor_id=wallet.owner_id,
                actor_role=wallet.owner_type,
                action_type="FUNDS_HELD",
                target_entity="wallet",
                target_entity_ref=wallet.wallet_id,
                amount=amount,
                reason=f"Hold funds for payment {payment_id}",
            )
            self.db.commit()

    def capture_hold(self, wallet_id: str, amount: Decimal, payment_id: str) -> None:
        with _WALLET_LOCK:
            if amount <= 0:
                raise InvalidAmountError()
            wallet = self._get_wallet_for_update(wallet_id)
            if not self._has_entry(wallet_id, payment_id, ("HOLD_CREDIT",)):
                raise HoldNotFoundError()
            if self._has_entry(wallet_id, payment_id,("CAPTURE", "RELEASE_DEBIT")):
                raise HoldAlreadyProcessedError()
            captureEntry = LedgerEntry(
                wallet_id=wallet.wallet_id,
                amount=-amount,
                balance_bucket="HELD",
                entry_type="CAPTURE",
                related_reference=payment_id
            )
            self.db.add(captureEntry)
            self._record_audit(
                actor_id=wallet.owner_id,
                actor_role=wallet.owner_type,
                action_type="HOLD_CAPTURED",
                target_entity="wallet",
                target_entity_ref=wallet.wallet_id,
                amount=amount,
                reason=f"Capture funds for payment {payment_id}",
                )
            self.db.commit()

    def release_hold(self, wallet_id: str, amount: Decimal, payment_id: str) -> None:
        with _WALLET_LOCK:
            if amount <= 0:
                raise InvalidAmountError()
            wallet = self._get_wallet_for_update(wallet_id)
            if not self._has_entry(wallet_id, payment_id, ("HOLD_CREDIT",)):
                raise HoldNotFoundError()
            if self._has_entry(wallet_id, payment_id, ("CAPTURE", "RELEASE_DEBIT")):
                raise HoldAlreadyProcessedError()
            captureEntry = LedgerEntry(
                wallet_id=wallet.wallet_id,
                amount=amount,
                balance_bucket="AVAILABLE",
                entry_type="RELEASE_CREDIT",
                related_reference=payment_id
            )
            holdEntry = LedgerEntry(
                wallet_id=wallet.wallet_id,
                amount=-amount,
                balance_bucket="HELD",
                entry_type="RELEASE_DEBIT",
                related_reference=payment_id
            )
            self.db.add_all([captureEntry, holdEntry])
            self._record_audit(
                actor_id=wallet.owner_id,
                actor_role=wallet.owner_type,
                action_type="HOLD_RELEASED",
                target_entity="wallet",
                target_entity_ref=wallet.wallet_id,
                amount=amount,
                reason=f"Release funds for payment {payment_id}",
            )
            self.db.commit()

    def refund(self, wallet_id: str, amount: Decimal, payment_id: str, reason: str) -> None:
        with _WALLET_LOCK:
            if amount <= 0:
                raise InvalidAmountError()
            wallet = self._get_wallet_for_update(wallet_id)
            refundEntry = LedgerEntry(
                wallet_id=wallet.wallet_id,
                amount=amount,
                balance_bucket="AVAILABLE",
                entry_type="REFUND",
                related_reference=payment_id,
                description=reason
            )
            self.db.add(refundEntry)
            self._record_audit(
                actor_id=wallet.owner_id,
                actor_role=wallet.owner_type,
                action_type="PAYMENT_REFUNDED",
                target_entity="wallet",
                target_entity_ref=wallet.wallet_id,
                amount=amount,
                reason=reason
            )
            self.db.commit()

    def credit_commission(self, agent_id: str, amount: Decimal, payment_id: str) -> None:
        """Credit an agent's commission on completed agent-assisted payment (FR-17)."""
        with _WALLET_LOCK:
            if amount <= 0:
                return
            agent = self.db.get(Agent, agent_id)
            if not agent:
                raise AgentNotFoundError(f"Agent {agent_id} not found")
            wallet = self.db.scalar(
                select(Wallet).where(Wallet.owner_id == agent.agent_id).with_for_update()
            )
            if not wallet:
                wallet = Wallet(
                    owner_id=agent.agent_id,
                    owner_type="AGENT",
                    currency="EGP",
                    status="ACTIVE",
                )
                self.db.add(wallet)
                self.db.flush()
            if self._has_entry(wallet.wallet_id, payment_id, ("COMMISSION",)):
                return
            self.db.add(
                LedgerEntry(
                    wallet_id=wallet.wallet_id,
                    amount=amount,
                    balance_bucket="AVAILABLE",
                    entry_type="COMMISSION",
                    related_reference=payment_id,
                    description=f"Agent commission for payment {payment_id}",
                )
            )
            self._record_audit(
                actor_id=agent.agent_id,
                actor_role="AGENT",
                action_type="AGENT_COMMISSION_CREDITED",
                target_entity="wallet",
                target_entity_ref=wallet.wallet_id,
                amount=amount,
                reason=f"Commission credited for completed payment {payment_id}",
            )
            self.db.commit()


@dataclass(frozen=True)
class CustomerContactRecord:
    """Contact DTO matching Person 4's CustomerContactLookup protocol."""

    customer_id: str
    phone_number: str | None = None
    push_token: str | None = None
    email: str | None = None


class WalletCustomerContactLookup:
    """Person 1 adapter providing customer phone, push token, and email to Person 4 Notifications."""

    def __init__(self, db: Session | None = None) -> None:
        self._db = db

    async def get_customer_contact(self, customer_id: str) -> CustomerContactRecord | None:
        if self._db is not None:
            user = self._db.get(User, customer_id)
            if not user:
                return None
            return CustomerContactRecord(
                customer_id=user.customer_id,
                phone_number=user.mobile_number,
                push_token=user.push_token,
                email=user.email,
            )

        from app.db.session import get_session_local

        with get_session_local()() as session:
            user = session.get(User, customer_id)
            if not user:
                return None
            return CustomerContactRecord(
                customer_id=user.customer_id,
                phone_number=user.mobile_number,
                push_token=user.push_token,
                email=user.email,
            )
