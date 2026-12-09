"""Payment Processing Orchestrator for Person 3.

Coordinates the end-to-end payment lifecycle across all four modules:
- Person 1 (WalletService)        : balance check, hold, capture, release
- Person 2 (BusinessRulesProtocol): service validation, fee calculation, fraud/limits
- Person 3 (this module)          : idempotency, State Pattern transitions, timeouts,
                                    Unknown re-queries, callback deduplication, Observer events
- Person 4 (BillerAdapterProtocol): biller submission, status queries, notifications
"""

from decimal import Decimal
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.contracts.interfaces import (
    BillerAdapterProtocol,
    BillerOutcomeStatus,
    BillerPaymentResultDTO,
    BusinessRulesProtocol,
    PaymentEvent,
)
from app.modules.payments.events import PaymentEventBus
from app.modules.payments.exceptions import (
    IdempotencyConflictError,
    InvalidStateTransitionError,
    PaymentNotFoundError,
)
from app.modules.payments.models import Payment, PaymentTransition, RefundRequest
from app.modules.payments.schemas import PaymentCreateRequest, RefundRequestCreate
from app.modules.payments.state_machine import (
    PaymentStatus,
    get_state,
    validate_transition,
)
from app.modules.wallet.exceptions import AccountBlockedError, InsufficientFundsError
from app.modules.wallet.service import WalletService


class PaymentService:
    """Central payment orchestrator enforcing idempotency, state rules, and safe holds."""

    def __init__(
        self,
        db: Session,
        wallet_service: WalletService,
        business_rules: BusinessRulesProtocol,
        biller_adapter: BillerAdapterProtocol,
        event_bus: PaymentEventBus | None = None,
    ) -> None:
        self.db = db
        self.wallet_service = wallet_service
        self.business_rules = business_rules
        self.biller_adapter = biller_adapter
        self.event_bus = event_bus or PaymentEventBus()

    # -----------------------------------------------------------------------
    # Internal Helpers
    # -----------------------------------------------------------------------

    def _transition(self, payment: Payment, target: PaymentStatus, reason_event: str) -> None:
        """Validate and persist a single state transition via the State Pattern."""
        previous = payment.status
        validated_target = validate_transition(previous, target)
        payment.status = validated_target.value
        self.db.add(
            PaymentTransition(
                payment_id=payment.payment_id,
                from_state=previous,
                to_state=validated_target.value,
                reason_event=reason_event,
            )
        )
        self.db.commit()
        self.db.refresh(payment)

    def _emit_event(self, payment: Payment, event_type: str) -> None:
        """Publish a domain event through the Observer bus (failures never roll back payments)."""
        self.event_bus.publish(
            PaymentEvent(
                event_type=event_type,
                payment_id=payment.payment_id,
                payment_reference=payment.payment_reference,
                customer_id=payment.customer_id,
                amount=Decimal(payment.total_amount),
                status=payment.status,
            )
        )

    def _apply_biller_outcome(
        self,
        payment: Payment,
        wallet_id: str,
        outcome: BillerPaymentResultDTO,
        source: str,
    ) -> Payment:
        """Apply a normalized biller result (CONFIRMED / REFUSED / TIMEOUT) to a payment."""
        total = Decimal(payment.total_amount)

        if outcome.status == BillerOutcomeStatus.CONFIRMED:
            # Confirmed success: permanently capture the held funds and mark Completed
            self.wallet_service.capture_hold(wallet_id, total, payment.payment_id)
            payment.biller_reference = outcome.biller_reference
            self._transition(payment, PaymentStatus.COMPLETED, f"Biller confirmed via {source}")
            self._emit_event(payment, "payment.completed")
            return payment

        if outcome.status == BillerOutcomeStatus.REFUSED:
            # Confirmed refusal: mark Failed, then release the hold and mark Refunded
            payment.failure_reason = outcome.reason or "Biller refused payment"
            self._transition(payment, PaymentStatus.FAILED, f"Biller refused via {source}")
            self.wallet_service.release_hold(wallet_id, total, payment.payment_id)
            self._transition(payment, PaymentStatus.REFUNDED, "Held funds released to wallet")
            self._emit_event(payment, "payment.refunded")
            return payment

        # TIMEOUT: Keep funds HELD and move to Unknown (never auto-release on timeout!)
        payment.failure_reason = outcome.reason or "Biller timed out"
        if payment.status != PaymentStatus.UNKNOWN.value:
            self._transition(payment, PaymentStatus.UNKNOWN, f"Biller timeout via {source}")
            self._emit_event(payment, "payment.unknown")
        else:
            self.db.commit()
            self.db.refresh(payment)
        return payment

    # -----------------------------------------------------------------------
    # Public Orchestration Workflows
    # -----------------------------------------------------------------------

    def create_and_process_payment(self, payload: PaymentCreateRequest) -> Payment:
        """Submit and orchestrate a bill payment end-to-end with strict idempotency."""
        # 1. Idempotency check: prevent double charges if the same request is retried
        existing = self.db.scalar(
            select(Payment).where(
                Payment.customer_id == payload.customer_id,
                Payment.idempotency_key == payload.idempotency_key,
            )
        )
        if existing is not None:
            if (
                existing.service_id != payload.service_id
                or Decimal(existing.bill_amount) != payload.bill_amount
                or existing.target_input != payload.target_input
            ):
                raise IdempotencyConflictError(
                    "Idempotency key was already used with different payment parameters"
                )
            return existing

        # 2. Ask Person 2 (Business Rules) to validate service input and calculate fees
        fee_info = self.business_rules.validate_service_and_calculate_fee(
            service_id=payload.service_id,
            bill_amount=payload.bill_amount,
            target_input=payload.target_input,
            agent_id=payload.agent_id,
        )

        # 3. Create payment record in Initiated state
        payment = Payment(
            payment_reference=f"PAY-{uuid.uuid4().hex[:10].upper()}",
            customer_id=payload.customer_id,
            agent_id=payload.agent_id,
            service_id=payload.service_id,
            bill_amount=fee_info.bill_amount,
            service_fee=fee_info.service_fee,
            total_amount=fee_info.total_amount,
            target_input=payload.target_input,
            idempotency_key=payload.idempotency_key,
            inquiry_id=payload.inquiry_id,
            status=PaymentStatus.INITIATED.value,
        )
        self.db.add(payment)
        self.db.commit()
        self.db.refresh(payment)

        # 4. Run Person 2 fraud and daily limit checks using Person 1 account info
        customer = self.wallet_service.get_customer_account(payload.customer_id)
        fraud_result = self.business_rules.run_fraud_and_limit_checks(
            customer=customer,
            total_amount=fee_info.total_amount,
        )
        if not fraud_result.approved:
            payment.rejection_reason = fraud_result.reason or "Rejected by fraud/limit rules"
            self._transition(payment, PaymentStatus.REJECTED, payment.rejection_reason)
            self._emit_event(payment, "payment.rejected")
            return payment

        # 5. Ask Person 1 (Wallet) to hold the total amount (bill + service fee)
        wallet = self.wallet_service.get_wallet_by_owner(payload.customer_id)
        try:
            self.wallet_service.hold_funds(
                wallet_id=wallet.wallet_id,
                amount=fee_info.total_amount,
                payment_id=payment.payment_id,
            )
        except (InsufficientFundsError, AccountBlockedError) as exc:
            payment.rejection_reason = str(exc) or "Insufficient funds or blocked wallet"
            self._transition(payment, PaymentStatus.REJECTED, payment.rejection_reason)
            self._emit_event(payment, "payment.rejected")
            return payment

        self._transition(payment, PaymentStatus.FUNDS_HELD, "Wallet hold placed")

        # 6. Dispatch to Person 4 (Biller Adapter) and apply the normalized outcome
        self._transition(payment, PaymentStatus.SENT_TO_BILLER, "Dispatched to biller adapter")
        outcome = self.biller_adapter.submit_payment(
            service_id=payment.service_id,
            payment_reference=payment.payment_reference,
            target_input=payment.target_input,
            bill_amount=Decimal(payment.bill_amount),
        )
        return self._apply_biller_outcome(payment, wallet.wallet_id, outcome, source="sync_submit")

    def retry_unknown_payment(self, payment_id: str) -> Payment:
        """Re-query the biller for an Unknown payment and resolve the hold once confirmed."""
        payment = self.get_payment(payment_id)
        if payment.status != PaymentStatus.UNKNOWN.value:
            raise InvalidStateTransitionError(
                f"Only Unknown payments can be re-queried (current status: {payment.status})"
            )

        payment.retry_count += 1
        wallet = self.wallet_service.get_wallet_by_owner(payment.customer_id)
        outcome = self.biller_adapter.query_payment_status(
            service_id=payment.service_id,
            payment_reference=payment.payment_reference,
        )
        return self._apply_biller_outcome(payment, wallet.wallet_id, outcome, source="status_retry")

    def handle_topupnet_callback(
        self,
        payment_reference: str,
        outcome: BillerPaymentResultDTO,
    ) -> Payment:
        """Process an asynchronous TopUpNet callback safely (duplicate callbacks are idempotent)."""
        payment = self.db.scalar(
            select(Payment).where(Payment.payment_reference == payment_reference)
        )
        if not payment:
            raise PaymentNotFoundError(f"Payment with reference {payment_reference} not found")

        # Idempotent callback handling: if already finalized, do not capture/release again
        if get_state(payment.status).is_final:
            return payment

        wallet = self.wallet_service.get_wallet_by_owner(payment.customer_id)
        return self._apply_biller_outcome(
            payment, wallet.wallet_id, outcome, source="topupnet_callback"
        )

    def get_payment(self, payment_id: str) -> Payment:
        """Fetch a single payment by its primary key."""
        payment = self.db.get(Payment, payment_id)
        if not payment:
            raise PaymentNotFoundError(f"Payment {payment_id} not found")
        return payment

    def get_payment_transitions(self, payment_id: str) -> list[PaymentTransition]:
        """Return chronological state transition history for a payment."""
        self.get_payment(payment_id)
        stmt = (
            select(PaymentTransition)
            .where(PaymentTransition.payment_id == payment_id)
            .order_by(PaymentTransition.created_at.asc())
        )
        return list(self.db.scalars(stmt).all())

    def create_refund_request(
        self,
        payment_id: str,
        payload: RefundRequestCreate,
    ) -> RefundRequest:
        """Open a dispute refund request for a Completed payment without mutating its final status."""
        payment = self.get_payment(payment_id)
        if payment.status != PaymentStatus.COMPLETED.value:
            raise InvalidStateTransitionError(
                "Refund requests can only be opened for Completed payments"
            )

        refund_req = RefundRequest(
            payment_id=payment.payment_id,
            customer_id=payload.customer_id,
            request_reason=payload.request_reason,
            status="PENDING",
        )
        self.db.add(refund_req)
        self.db.commit()
        self.db.refresh(refund_req)
        return refund_req
