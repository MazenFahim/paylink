"""Mock implementations of Person 2 (Business Rules) and Person 4 (Biller Adapters).

These mocks allow Person 1 and Person 3 to build and test end-to-end flows
immediately. Once Person 2 and Person 4 finish their real modules, we swap
these mocks out with zero changes to Payment/Wallet business logic.
"""

from decimal import Decimal
import uuid

from app.contracts.interfaces import (
    AccountStatus,
    BillerOutcomeStatus,
    BillerPaymentResultDTO,
    CustomerAccountDTO,
    FeeCalculationDTO,
    FraudCheckResultDTO,
    PaymentEvent,
)


class MockBusinessRulesService:
    """Stub for Person 2: fixed EGP 2.50 fee and simple daily-limit check."""

    DEFAULT_SERVICE_FEE = Decimal("2.50")

    def validate_service_and_calculate_fee(
        self,
        service_id: str,
        bill_amount: Decimal,
        target_input: str,
        agent_id: str | None = None,
    ) -> FeeCalculationDTO:
        if bill_amount <= Decimal("0"):
            raise ValueError("Bill amount must be positive")
        if not target_input.strip():
            raise ValueError("Target input (meter/phone number) is required")

        fee = self.DEFAULT_SERVICE_FEE
        commission = Decimal("1.00") if agent_id else Decimal("0.00")
        return FeeCalculationDTO(
            bill_amount=bill_amount,
            service_fee=fee,
            total_amount=bill_amount + fee,
            agent_commission=commission,
        )

    def run_fraud_and_limit_checks(
        self,
        customer: CustomerAccountDTO,
        total_amount: Decimal,
        *,
        service_id: str = "",
        bill_amount: Decimal | None = None,
        today_spent: Decimal = Decimal("0.00"),
        recent_attempts_60s: int = 0,
    ) -> FraudCheckResultDTO:
        if customer.status != AccountStatus.ACTIVE:
            return FraudCheckResultDTO(approved=False, reason="Account is not active")
        amount_to_check = bill_amount if bill_amount is not None else total_amount
        if today_spent + amount_to_check > customer.daily_payment_limit:
            return FraudCheckResultDTO(
                approved=False,
                reason="Amount exceeds daily payment limit",
            )
        return FraudCheckResultDTO(approved=True)


class MockBillerAdapter:
    """Configurable stub for Person 4 (ElectroCo / AquaCo / TopUpNet).

    You can configure `next_outcome` in tests to simulate:
    - CONFIRMED (happy path)
    - REFUSED   (AquaCo refusal -> Failed + release hold)
    - TIMEOUT   (ElectroCo timeout -> Unknown, hold stays locked)
    """

    def __init__(self, next_outcome: BillerOutcomeStatus = BillerOutcomeStatus.CONFIRMED) -> None:
        self.next_outcome = next_outcome
        self.query_outcome = BillerOutcomeStatus.CONFIRMED

    def submit_payment(
        self,
        service_id: str,
        payment_reference: str,
        target_input: str,
        bill_amount: Decimal,
    ) -> BillerPaymentResultDTO:
        if self.next_outcome == BillerOutcomeStatus.CONFIRMED:
            return BillerPaymentResultDTO(
                status=BillerOutcomeStatus.CONFIRMED,
                biller_reference=f"MOCK-BILLER-{uuid.uuid4().hex[:8].upper()}",
            )
        if self.next_outcome == BillerOutcomeStatus.PENDING:
            return BillerPaymentResultDTO(
                status=BillerOutcomeStatus.PENDING,
                biller_reference=f"MOCK-ACCEPTED-{uuid.uuid4().hex[:8].upper()}",
            )
        if self.next_outcome == BillerOutcomeStatus.REFUSED:
            return BillerPaymentResultDTO(
                status=BillerOutcomeStatus.REFUSED,
                reason="Biller refused payment (mock)",
            )
        return BillerPaymentResultDTO(
            status=BillerOutcomeStatus.TIMEOUT,
            reason="Biller timed out after 10.0s (mock)",
        )

    def query_payment_status(
        self,
        service_id: str,
        payment_reference: str,
    ) -> BillerPaymentResultDTO:
        if self.query_outcome == BillerOutcomeStatus.CONFIRMED:
            return BillerPaymentResultDTO(
                status=BillerOutcomeStatus.CONFIRMED,
                biller_reference=f"MOCK-CONFIRMED-{payment_reference}",
            )
        if self.query_outcome == BillerOutcomeStatus.REFUSED:
            return BillerPaymentResultDTO(
                status=BillerOutcomeStatus.REFUSED,
                reason="Biller confirmed non-receipt (mock)",
            )
        return BillerPaymentResultDTO(
            status=BillerOutcomeStatus.TIMEOUT,
            reason="Still unknown",
        )


class MockNotificationListener:
    """Stub for Person 4 Notification listener (Observer Pattern)."""

    def __init__(self, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.received_events: list[PaymentEvent] = []

    def handle(self, event: PaymentEvent) -> None:
        if self.should_fail:
            raise RuntimeError("SMS provider is down (mock)")
        self.received_events.append(event)
