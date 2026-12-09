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

from decimal import Decimal
import hashlib
import threading
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.contracts.interfaces import (
    AccountStatus,
    CustomerAccountDTO,
    VerificationLevel,
    WalletBalanceDTO,
)
from app.modules.wallet.exceptions import (
    AccountBlockedError,
    CustomerNotFoundError,
    HoldAlreadyProcessedError,
    HoldNotFoundError,
    InsufficientFundsError,
    InvalidAmountError,
    WalletNotFoundError,
)
from app.modules.wallet.models import AuditLog, LedgerEntry, User, Wallet
from app.modules.wallet.schemas import CustomerCreateRequest

# Process-level lock used alongside DB row locks (ensures concurrency safety even in SQLite tests)
_WALLET_LOCK = threading.Lock()


class WalletService:
    """Implements WalletServiceProtocol for Person 3 (Payments) and Person 2 (Rules)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # -----------------------------------------------------------------------
    # Helpers & Examples (Done for you!)
    # -----------------------------------------------------------------------

    def create_customer(self, payload: CustomerCreateRequest) -> tuple[User, Wallet]:
        """Register a new customer and automatically open an EGP wallet."""
        password_hash = hashlib.sha256(payload.password.encode("utf-8")).hexdigest()
        user = User(
            full_name=payload.full_name,
            mobile_number=payload.mobile_number,
            email=str(payload.email),
            national_id=payload.national_id,
            password_hash=password_hash,
            verification_level=payload.verification_level.value,
            status=AccountStatus.ACTIVE.value,
        )
        self.db.add(user)
        self.db.flush()  # Populate user.customer_id before creating the wallet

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
        """Return all ledger entries for a wallet ordered chronologically."""
        wallet = self.db.get(Wallet, wallet_id)
        if not wallet:
            raise WalletNotFoundError(f"Wallet {wallet_id} not found")
        stmt = (
            select(LedgerEntry)
            .where(LedgerEntry.wallet_id == wallet_id)
            .order_by(LedgerEntry.created_at.asc())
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
    # YOUR TASK 2: Implement the 5 money-movement methods below!
    # -----------------------------------------------------------------------

    def top_up(
        self,
        wallet_id: str,
        amount: Decimal,
        reference: str = "",
        description: str | None = None,
    ) -> WalletBalanceDTO:
        with _WALLET_LOCK:
            if amount <= 0:
                raise InvalidAmountError()
            wallet = self._get_wallet_for_update(wallet_id)
            entry = LedgerEntry(
                wallet_id=wallet.wallet_id,
                amount=amount,
                balance_bucket="AVAILABLE",
                entry_type="TOP_UP",
                related_reference=reference or f"TOPUP-{uuid.uuid4().hex[:8]}",
                description=description or "Wallet top-up",
            )
            self.db.add(entry)
            self._record_audit(
                actor_id=wallet.owner_id,
                actor_role=wallet.owner_type,
                action_type="WALLET_TOP_UP",
                target_entity="wallet",
                target_entity_ref=wallet.wallet_id,
                amount=amount,
                reason=description or "Wallet top-up",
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
