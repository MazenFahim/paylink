"""Payment Processing Orchestrator for Person 3.

Coordinates the end-to-end payment lifecycle across all four modules:
- Person 1 (WalletService)        : balance check, hold, capture, release
- Person 2 (BusinessRulesProtocol): service validation, fee calculation, fraud/limits
- Person 3 (this module)          : idempotency, State Pattern transitions, timeouts,
                                    Unknown re-queries, callback deduplication, Observer events
- Person 4 (BillerAdapterProtocol): biller submission, status queries, notifications
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import logging
from typing import Any
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.contracts.interfaces import (
    BillerAdapterProtocol,
    BillerOutcomeStatus,
    BillerPaymentResultDTO,
    BusinessRulesProtocol,
    FeeCalculationDTO,
    PaymentEvent,
)
from app.core.config import settings
from app.modules.payments.events import PaymentEventBus
from app.modules.payments.exceptions import (
    IdempotencyConflictError,
    InvalidStateTransitionError,
    PaymentNotFoundError,
    UnauthorizedRefundActionError,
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

logger = logging.getLogger(__name__)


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
        biller_code = payment.service_id
        biller_name = payment.service_id
        resolver = getattr(self.business_rules, "resolve_service", None)
        if callable(resolver):
            resolved = resolver(payment.service_id)
            if resolved is not None and getattr(resolved, "biller", None) is not None:
                biller_code = resolved.biller.biller_code
                biller_name = resolved.biller.biller_name

        self.event_bus.publish(
            PaymentEvent(
                event_type=event_type,
                payment_id=payment.payment_id,
                payment_reference=payment.payment_reference,
                customer_id=payment.customer_id,
                amount=Decimal(payment.total_amount),
                status=payment.status,
                biller_code=biller_code,
                biller_name=biller_name,
                bill_amount=Decimal(payment.bill_amount),
                service_fee=Decimal(payment.service_fee),
                failure_reason=payment.failure_reason or payment.rejection_reason,
                refunded=payment.status == PaymentStatus.REFUNDED.value,
            )
        )

    def _compute_today_spent(self, customer_id: str) -> Decimal:
        """Sum bill amounts for today's Africa/Cairo calendar day in active/completed states (Q9)."""
        cairo_tz = ZoneInfo("Africa/Cairo")
        now_cairo = datetime.now(cairo_tz)
        start_cairo = now_cairo.replace(hour=0, minute=0, second=0, microsecond=0)
        start_utc = start_cairo.astimezone(timezone.utc)
        counting_states = (
            PaymentStatus.FUNDS_HELD.value,
            PaymentStatus.SENT_TO_BILLER.value,
            PaymentStatus.UNKNOWN.value,
            PaymentStatus.COMPLETED.value,
        )
        rows = self.db.scalars(
            select(Payment).where(
                Payment.customer_id == customer_id,
                Payment.status.in_(counting_states),
            )
        ).all()
        total = Decimal("0.00")
        for row in rows:
            created = row.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if created >= start_utc:
                total += Decimal(row.bill_amount)
        return total

    def _count_recent_attempts(
        self,
        customer_id: str,
        *,
        exclude_payment_id: str | None = None,
        window_seconds: int = 60,
    ) -> int:
        """Count prior distinct payment attempts for velocity check within a rolling 60s window (Q30)."""
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=window_seconds)
        rows = self.db.scalars(
            select(Payment).where(Payment.customer_id == customer_id)
        ).all()
        count = 0
        for row in rows:
            if exclude_payment_id and row.payment_id == exclude_payment_id:
                continue
            created = row.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if created >= cutoff:
                count += 1
        return count

    def _apply_biller_outcome(
        self,
        payment: Payment,
        wallet_id: str,
        outcome: BillerPaymentResultDTO,
        source: str,
    ) -> Payment:
        """Apply a normalized biller result (CONFIRMED / PENDING / REFUSED / TIMEOUT) to a payment."""
        total = Decimal(payment.total_amount)

        if outcome.status == BillerOutcomeStatus.CONFIRMED:
            # Confirmed success: permanently capture the held funds and mark Completed
            self.wallet_service.capture_hold(wallet_id, total, payment.payment_id)
            payment.biller_reference = outcome.biller_reference
            self._transition(payment, PaymentStatus.COMPLETED, f"Biller confirmed via {source}")

            # Credit 40% agent commission strictly upon completion (FR-17)
            if payment.agent_id:
                commission = (
                    Decimal(payment.service_fee) * settings.agent_commission_rate
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if commission > 0:
                    self.wallet_service.credit_commission(
                        payment.agent_id, commission, payment.payment_id
                    )

            self._emit_event(payment, "payment.completed")
            return payment

        if outcome.status == BillerOutcomeStatus.PENDING:
            # Async biller (TopUpNet) replied "accepted": stay in SentToBiller with funds HELD
            if outcome.biller_reference:
                payment.biller_reference = outcome.biller_reference
            self.db.commit()
            self.db.refresh(payment)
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
        today_spent = self._compute_today_spent(payload.customer_id)
        recent_attempts = self._count_recent_attempts(
            payload.customer_id,
            exclude_payment_id=payment.payment_id,
        )
        fraud_result = self.business_rules.run_fraud_and_limit_checks(
            customer=customer,
            total_amount=fee_info.total_amount,
            service_id=payload.service_id,
            bill_amount=fee_info.bill_amount,
            today_spent=today_spent,
            recent_attempts_60s=recent_attempts,
        )
        if not fraud_result.approved:
            if getattr(fraud_result, "trigger_temp_block", False):
                self.wallet_service.apply_temporary_block(
                    customer.customer_id,
                    minutes=getattr(fraud_result, "block_duration_minutes", 10),
                    reason=fraud_result.reason or "VELOCITY_LIMIT_EXCEEDED",
                )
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

    def inquire_bill(
        self,
        service_id: str,
        bill_amount: Decimal | None,
        target_input: str,
        agent_id: str | None = None,
    ) -> FeeCalculationDTO:
        """Return bill amount, service fee, and total without creating a hold or payment (FR-8)."""
        resolved_amount = bill_amount
        inquire_fn = getattr(self.biller_adapter, "inquire_bill", None)
        if resolved_amount is None and callable(inquire_fn):
            resolved_amount = inquire_fn(service_id=service_id, target_input=target_input)
        if resolved_amount is None:
            raise ValueError("Bill amount is required for this service")
        return self.business_rules.validate_service_and_calculate_fee(
            service_id=service_id,
            bill_amount=resolved_amount,
            target_input=target_input,
            agent_id=agent_id,
        )

    async def handle_biller_callback(self, event: Any) -> dict[str, Any]:
        """Implement Person 4's PaymentCallbackCoordinator contract for verified TopUpNet callbacks."""
        raw_status = getattr(event.status, "value", str(event.status)).upper()
        mapped_status = (
            BillerOutcomeStatus.CONFIRMED
            if raw_status == "CONFIRMED"
            else BillerOutcomeStatus.REFUSED
        )
        outcome = BillerPaymentResultDTO(
            status=mapped_status,
            biller_reference=getattr(event, "biller_tx_id", None),
            reason=getattr(event, "error_message", None),
        )
        payment = self.handle_topupnet_callback(event.payment_reference, outcome)
        return {
            "payment_id": payment.payment_id,
            "payment_reference": payment.payment_reference,
            "status": payment.status,
        }

    def retry_unknown_payment(self, payment_id: str) -> Payment:
        """Re-query the biller for an Unknown payment and resolve the hold once confirmed."""
        payment = self.get_payment(payment_id)
        if payment.status != PaymentStatus.UNKNOWN.value:
            raise InvalidStateTransitionError(
                f"Only Unknown payments can be re-queried (current status: {payment.status})"
            )
        if payment.retry_count >= settings.max_unknown_retries:
            raise InvalidStateTransitionError(
                f"Maximum of {settings.max_unknown_retries} re-query attempts reached; awaiting reconciliation"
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

        # Idempotent callback handling: if already finalized, log duplicate/conflict and return safely
        if get_state(payment.status).is_final:
            is_conflict = (
                (payment.status == PaymentStatus.COMPLETED.value and outcome.status == BillerOutcomeStatus.REFUSED)
                or (payment.status == PaymentStatus.REFUNDED.value and outcome.status == BillerOutcomeStatus.CONFIRMED)
            )
            if is_conflict:
                logger.warning(
                    "CONFLICTING_CALLBACK ignored for finalized payment %s (state=%s, callback=%s)",
                    payment_reference,
                    payment.status,
                    outcome.status.value,
                )
            else:
                logger.info(
                    "Duplicate TopUpNet callback ignored for payment %s (state=%s)",
                    payment_reference,
                    payment.status,
                )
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

    def get_payment_by_reference(self, payment_reference: str) -> Payment:
        """Fetch a single payment by its human-readable reference (FR-20)."""
        payment = self.db.scalar(
            select(Payment).where(Payment.payment_reference == payment_reference)
        )
        if not payment:
            raise PaymentNotFoundError(f"Payment with reference {payment_reference} not found")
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
        if payment.customer_id != payload.customer_id:
            raise UnauthorizedRefundActionError("Customers can only request refunds for their own payments")
        if payment.status != PaymentStatus.COMPLETED.value:
            raise InvalidStateTransitionError(
                "Refund requests can only be opened for Completed payments"
            )
        existing = self.db.scalar(
            select(RefundRequest).where(RefundRequest.payment_id == payment.payment_id)
        )
        if existing is not None:
            raise InvalidStateTransitionError("A refund request already exists for this payment")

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

    def approve_refund_request(
        self,
        refund_request_id: str,
        reviewer_id: str,
        reason: str,
    ) -> RefundRequest:
        """Approve a pending refund request and credit the customer's wallet (FR-27)."""
        refund_req = self.db.get(RefundRequest, refund_request_id)
        if not refund_req:
            raise PaymentNotFoundError(f"RefundRequest {refund_request_id} not found")
        if refund_req.status != "PENDING":
            raise InvalidStateTransitionError(
                f"RefundRequest is already {refund_req.status} and cannot be approved again"
            )
        payment = self.get_payment(refund_req.payment_id)
        wallet = self.wallet_service.get_wallet_by_owner(payment.customer_id)
        self.wallet_service.refund(
            wallet_id=wallet.wallet_id,
            amount=Decimal(payment.total_amount),
            payment_id=payment.payment_id,
            reason=reason,
        )
        refund_req.status = "APPROVED"
        refund_req.reviewed_by = reviewer_id
        refund_req.decision_reason = reason
        refund_req.resolved_at = datetime.now(timezone.utc)
        self.db.commit()
        self.db.refresh(refund_req)
        return refund_req

    def reject_refund_request(
        self,
        refund_request_id: str,
        reviewer_id: str,
        reason: str,
    ) -> RefundRequest:
        """Reject a pending refund request without crediting the customer's wallet (FR-27)."""
        refund_req = self.db.get(RefundRequest, refund_request_id)
        if not refund_req:
            raise PaymentNotFoundError(f"RefundRequest {refund_request_id} not found")
        if refund_req.status != "PENDING":
            raise InvalidStateTransitionError(
                f"RefundRequest is already {refund_req.status} and cannot be rejected"
            )
        refund_req.status = "REJECTED"
        refund_req.reviewed_by = reviewer_id
        refund_req.decision_reason = reason
        refund_req.resolved_at = datetime.now(timezone.utc)
        self.db.commit()
        self.db.refresh(refund_req)
        return refund_req

    def get_daily_totals(self, report_date: str | None = None) -> dict[str, Any]:
        """Return daily summary totals for payments, fees, commissions, and failures (FR-28)."""
        cairo_tz = ZoneInfo("Africa/Cairo")
        target_date = (
            datetime.strptime(report_date, "%Y-%m-%d").date()
            if report_date
            else datetime.now(cairo_tz).date()
        )
        completed_count = 0
        completed_volume = Decimal("0.00")
        fees_earned = Decimal("0.00")
        commissions_paid = Decimal("0.00")
        failures_by_biller: dict[str, int] = {}

        for row in self.db.scalars(select(Payment)).all():
            created = row.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if created.astimezone(cairo_tz).date() != target_date:
                continue
            if row.status == PaymentStatus.COMPLETED.value:
                completed_count += 1
                completed_volume += Decimal(row.bill_amount)
                fees_earned += Decimal(row.service_fee)
                if row.agent_id:
                    commissions_paid += (
                        Decimal(row.service_fee) * settings.agent_commission_rate
                    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            elif row.status in {PaymentStatus.FAILED.value, PaymentStatus.REFUNDED.value}:
                failures_by_biller[row.service_id] = failures_by_biller.get(row.service_id, 0) + 1

        return {
            "date": target_date.isoformat(),
            "completed_payments_count": completed_count,
            "completed_bill_volume": f"{completed_volume:.2f}",
            "fees_earned": f"{fees_earned:.2f}",
            "commissions_paid": f"{commissions_paid:.2f}",
            "failures_by_biller": failures_by_biller,
        }
