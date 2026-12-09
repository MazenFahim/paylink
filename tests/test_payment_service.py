"""Unit and hard-case tests for Person 3 (Payment Processing Orchestrator)."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.contracts.interfaces import BillerOutcomeStatus, BillerPaymentResultDTO
from app.contracts.mocks import (
    MockBillerAdapter,
    MockBusinessRulesService,
    MockNotificationListener,
)
from app.modules.payments.events import PaymentEventBus
from app.modules.payments.exceptions import IdempotencyConflictError, InvalidStateTransitionError
from app.modules.payments.schemas import PaymentCreateRequest, RefundRequestCreate
from app.modules.payments.service import PaymentService
from app.modules.payments.state_machine import PaymentStatus
from app.modules.wallet.schemas import CustomerCreateRequest
from app.modules.wallet.service import WalletService


def _setup_customer_with_balance(db: Session, initial_balance: Decimal = Decimal("500.00")):
    wallet_svc = WalletService(db)
    user, wallet = wallet_svc.create_customer(
        CustomerCreateRequest(
            full_name="Mazen Fahim",
            mobile_number="01099999999",
            email="mazen.pay@paylink.eg",
            national_id="30101010101099",
            password="password123",
        )
    )
    if initial_balance > 0:
        wallet_svc.top_up(wallet.wallet_id, initial_balance, reference="SEED-TOPUP")
    return wallet_svc, user, wallet


def _make_payment_request(
    customer_id: str,
    bill_amount: Decimal = Decimal("350.00"),
    idempotency_key: str = "idem-001",
    service_id: str = "ELECTROCO-BILL",
) -> PaymentCreateRequest:
    return PaymentCreateRequest(
        customer_id=customer_id,
        service_id=service_id,
        bill_amount=bill_amount,
        target_input="METER-12345",
        idempotency_key=idempotency_key,
    )


def test_electricity_payment_end_to_end_happy_path(db_session: Session) -> None:
    """EGP 350 bill + EGP 2.50 fee = EGP 352.50 held, captured, Completed, event emitted."""
    wallet_svc, user, wallet = _setup_customer_with_balance(db_session, Decimal("500.00"))
    notifier = MockNotificationListener()
    bus = PaymentEventBus()
    bus.subscribe(notifier)

    pay_svc = PaymentService(
        db=db_session,
        wallet_service=wallet_svc,
        business_rules=MockBusinessRulesService(),
        biller_adapter=MockBillerAdapter(next_outcome=BillerOutcomeStatus.CONFIRMED),
        event_bus=bus,
    )

    payment = pay_svc.create_and_process_payment(_make_payment_request(user.customer_id))

    assert payment.status == PaymentStatus.COMPLETED.value
    assert Decimal(payment.total_amount) == Decimal("352.50")
    assert payment.biller_reference is not None

    bal = wallet_svc.get_balance(wallet.wallet_id)
    assert bal.available_balance == Decimal("147.50")
    assert bal.held_balance == Decimal("0.00")

    assert len(notifier.received_events) == 1
    assert notifier.received_events[0].event_type == "payment.completed"


def test_hard_case_duplicate_request_prevents_double_charge(db_session: Session) -> None:
    """Hard Case #1: Re-submitting the same idempotency key returns the same payment once."""
    wallet_svc, user, wallet = _setup_customer_with_balance(db_session, Decimal("1000.00"))
    pay_svc = PaymentService(
        db=db_session,
        wallet_service=wallet_svc,
        business_rules=MockBusinessRulesService(),
        biller_adapter=MockBillerAdapter(next_outcome=BillerOutcomeStatus.CONFIRMED),
    )

    req = _make_payment_request(user.customer_id, idempotency_key="same-key-1")
    first = pay_svc.create_and_process_payment(req)
    second = pay_svc.create_and_process_payment(req)

    assert first.payment_id == second.payment_id
    # Wallet was only charged ONCE (1000 - 352.50 = 647.50)
    bal = wallet_svc.get_balance(wallet.wallet_id)
    assert bal.available_balance == Decimal("647.50")

    # Reusing the same key with a different amount must raise conflict
    conflicting = _make_payment_request(
        user.customer_id, bill_amount=Decimal("100.00"), idempotency_key="same-key-1"
    )
    with pytest.raises(IdempotencyConflictError):
        pay_svc.create_and_process_payment(conflicting)


def test_hard_case_electroco_timeout_becomes_unknown_and_keeps_hold(db_session: Session) -> None:
    """Hard Case #2: Timeout -> Unknown with funds HELD; later retry resolves to Completed."""
    wallet_svc, user, wallet = _setup_customer_with_balance(db_session, Decimal("500.00"))
    adapter = MockBillerAdapter(next_outcome=BillerOutcomeStatus.TIMEOUT)
    pay_svc = PaymentService(
        db=db_session,
        wallet_service=wallet_svc,
        business_rules=MockBusinessRulesService(),
        biller_adapter=adapter,
    )

    payment = pay_svc.create_and_process_payment(_make_payment_request(user.customer_id))
    assert payment.status == PaymentStatus.UNKNOWN.value

    # Crucial rule: funds must STAY HELD on timeout, never auto-released!
    bal = wallet_svc.get_balance(wallet.wallet_id)
    assert bal.available_balance == Decimal("147.50")
    assert bal.held_balance == Decimal("352.50")

    # Later status re-query confirms the biller accepted the payment
    adapter.query_outcome = BillerOutcomeStatus.CONFIRMED
    resolved = pay_svc.retry_unknown_payment(payment.payment_id)
    assert resolved.status == PaymentStatus.COMPLETED.value
    assert resolved.retry_count == 1

    bal_after = wallet_svc.get_balance(wallet.wallet_id)
    assert bal_after.available_balance == Decimal("147.50")
    assert bal_after.held_balance == Decimal("0.00")


def test_hard_case_aquaco_refusal_releases_hold_and_marks_refunded(db_session: Session) -> None:
    """Hard Case #3: Biller refusal -> Failed -> Refunded and held funds return to AVAILABLE."""
    wallet_svc, user, wallet = _setup_customer_with_balance(db_session, Decimal("500.00"))
    pay_svc = PaymentService(
        db=db_session,
        wallet_service=wallet_svc,
        business_rules=MockBusinessRulesService(),
        biller_adapter=MockBillerAdapter(next_outcome=BillerOutcomeStatus.REFUSED),
    )

    payment = pay_svc.create_and_process_payment(
        _make_payment_request(user.customer_id, service_id="AQUACO-BILL")
    )
    assert payment.status == PaymentStatus.REFUNDED.value

    bal = wallet_svc.get_balance(wallet.wallet_id)
    assert bal.available_balance == Decimal("500.00")
    assert bal.held_balance == Decimal("0.00")

    transitions = [t.to_state for t in pay_svc.get_payment_transitions(payment.payment_id)]
    assert transitions == ["FundsHeld", "SentToBiller", "Failed", "Refunded"]


def test_hard_case_notification_failure_does_not_reverse_completed_payment(
    db_session: Session,
) -> None:
    """Hard Case #5: SMS provider down must NEVER undo or fail a Completed payment."""
    wallet_svc, user, _ = _setup_customer_with_balance(db_session, Decimal("500.00"))
    failing_notifier = MockNotificationListener(should_fail=True)
    bus = PaymentEventBus()
    bus.subscribe(failing_notifier)

    pay_svc = PaymentService(
        db=db_session,
        wallet_service=wallet_svc,
        business_rules=MockBusinessRulesService(),
        biller_adapter=MockBillerAdapter(next_outcome=BillerOutcomeStatus.CONFIRMED),
        event_bus=bus,
    )

    payment = pay_svc.create_and_process_payment(_make_payment_request(user.customer_id))
    assert payment.status == PaymentStatus.COMPLETED.value
    assert len(bus.failed_deliveries) == 1


def test_hard_case_duplicate_topupnet_callback_is_idempotent(db_session: Session) -> None:
    """Hard Case #6: Duplicate TopUpNet callback is safely ignored after finalization."""
    wallet_svc, user, wallet = _setup_customer_with_balance(db_session, Decimal("500.00"))
    pay_svc = PaymentService(
        db=db_session,
        wallet_service=wallet_svc,
        business_rules=MockBusinessRulesService(),
        biller_adapter=MockBillerAdapter(next_outcome=BillerOutcomeStatus.TIMEOUT),
    )

    payment = pay_svc.create_and_process_payment(
        _make_payment_request(user.customer_id, service_id="TOPUPNET-RECHARGE")
    )
    assert payment.status == PaymentStatus.UNKNOWN.value

    callback_outcome = BillerPaymentResultDTO(
        status=BillerOutcomeStatus.CONFIRMED,
        biller_reference="TOPUP-REF-777",
    )
    first_cb = pay_svc.handle_topupnet_callback(payment.payment_reference, callback_outcome)
    second_cb = pay_svc.handle_topupnet_callback(payment.payment_reference, callback_outcome)

    assert first_cb.status == PaymentStatus.COMPLETED.value
    assert second_cb.status == PaymentStatus.COMPLETED.value

    # Funds captured exactly once
    bal = wallet_svc.get_balance(wallet.wallet_id)
    assert bal.available_balance == Decimal("147.50")
    assert bal.held_balance == Decimal("0.00")


def test_insufficient_funds_rejects_payment_without_hold(db_session: Session) -> None:
    wallet_svc, user, wallet = _setup_customer_with_balance(db_session, Decimal("100.00"))
    pay_svc = PaymentService(
        db=db_session,
        wallet_service=wallet_svc,
        business_rules=MockBusinessRulesService(),
        biller_adapter=MockBillerAdapter(next_outcome=BillerOutcomeStatus.CONFIRMED),
    )

    payment = pay_svc.create_and_process_payment(_make_payment_request(user.customer_id))
    assert payment.status == PaymentStatus.REJECTED.value

    bal = wallet_svc.get_balance(wallet.wallet_id)
    assert bal.available_balance == Decimal("100.00")
    assert bal.held_balance == Decimal("0.00")

    # Cannot open a refund request on a Rejected payment
    with pytest.raises(InvalidStateTransitionError):
        pay_svc.create_refund_request(
            payment.payment_id,
            RefundRequestCreate(customer_id=user.customer_id, request_reason="Wrong status"),
        )
