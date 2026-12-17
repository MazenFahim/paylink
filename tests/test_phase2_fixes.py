"""Tests for Phase 2 fixes across Person 1 (Wallet) and Person 3 (Payments)."""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.contracts.interfaces import BillerOutcomeStatus, BillerPaymentResultDTO
from app.contracts.mocks import MockBillerAdapter, MockBusinessRulesService
from app.modules.payments.exceptions import InvalidStateTransitionError, UnauthorizedRefundActionError
from app.modules.payments.schemas import PaymentCreateRequest, RefundRequestCreate
from app.modules.payments.service import PaymentService
from app.modules.payments.state_machine import PaymentStatus
from app.modules.wallet.schemas import AgentCreateRequest, CustomerCreateRequest
from app.modules.wallet.service import WalletService


def test_duplicate_customer_returns_409_and_verify_raises_limit(client: TestClient) -> None:
    payload = {
        "full_name": "Sara Ali",
        "mobile_number": "01011112222",
        "email": "sara.dup@paylink.eg",
        "national_id": "30101010101111",
        "password": "password123",
    }
    res1 = client.post("/customers", json=payload)
    assert res1.status_code == 201
    customer_id = res1.json()["customer_id"]
    assert res1.json()["daily_payment_limit"] == "5000.00"

    dup = client.post("/customers", json=payload)
    assert dup.status_code == 409

    verified = client.post(f"/customers/{customer_id}/verify")
    assert verified.status_code == 200
    assert verified.json()["verification_level"] == "FULL"
    assert verified.json()["daily_payment_limit"] == "30000.00"


def test_declined_card_topup_leaves_balance_unchanged(client: TestClient) -> None:
    res = client.post(
        "/customers",
        json={
            "full_name": "Nour Hassan",
            "mobile_number": "01022223333",
            "email": "nour@paylink.eg",
            "national_id": "30101010102222",
            "password": "password123",
        },
    )
    wallet_id = res.json()["wallet_id"]
    declined = client.post(
        f"/wallets/{wallet_id}/top-up",
        json={"amount": "200.00", "source": "card", "card_token": "tok_declined"},
    )
    assert declined.status_code == 400
    bal = client.get(f"/wallets/{wallet_id}/balance").json()
    assert bal["available_balance"] == "0.00"


def test_support_block_and_unblock_customer_controls_payments(client: TestClient) -> None:
    res = client.post(
        "/customers",
        json={
            "full_name": "Omar Adel",
            "mobile_number": "01033334444",
            "email": "omar@paylink.eg",
            "national_id": "30101010103333",
            "password": "password123",
        },
    )
    cid = res.json()["customer_id"]
    wid = res.json()["wallet_id"]
    client.post(f"/wallets/{wid}/top-up", json={"amount": "500.00"})

    blocked = client.post(
        f"/customers/{cid}/block",
        json={"reason": "Suspicious activity", "actor_id": "SUP-1"},
    )
    assert blocked.status_code == 200
    assert blocked.json()["status"] == "BLOCKED"

    pay_blocked = client.post(
        "/payments",
        json={
            "customer_id": cid,
            "service_id": "ELECTROCO-BILL",
            "bill_amount": "100.00",
            "target_input": "M-1",
            "idempotency_key": "blk-1",
        },
    )
    assert pay_blocked.status_code == 201
    assert pay_blocked.json()["status"] == "Rejected"

    unblocked = client.post(
        f"/customers/{cid}/unblock",
        json={"reason": "Verified", "actor_id": "SUP-1"},
    )
    assert unblocked.status_code == 200
    assert unblocked.json()["status"] == "ACTIVE"


def test_agent_commission_credited_only_on_completion(db_session: Session) -> None:
    wallet_svc = WalletService(db_session)
    agent_user, _ = wallet_svc.create_customer(
        CustomerCreateRequest(
            full_name="Agent Shop",
            mobile_number="01044445555",
            email="agent@paylink.eg",
            national_id="30101010104444",
            password="password123",
        )
    )
    agent, agent_wallet = wallet_svc.create_agent(
        AgentCreateRequest(customer_id=agent_user.customer_id, terminal_id="TERM-10")
    )
    cust, cust_wallet = wallet_svc.create_customer(
        CustomerCreateRequest(
            full_name="Walkin Customer",
            mobile_number="01055556666",
            email="walkin@paylink.eg",
            national_id="30101010105555",
            password="password123",
        )
    )
    wallet_svc.top_up(cust_wallet.wallet_id, Decimal("500.00"))

    pay_svc = PaymentService(
        db=db_session,
        wallet_service=wallet_svc,
        business_rules=MockBusinessRulesService(),
        biller_adapter=MockBillerAdapter(next_outcome=BillerOutcomeStatus.CONFIRMED),
    )
    payment = pay_svc.create_and_process_payment(
        PaymentCreateRequest(
            customer_id=cust.customer_id,
            agent_id=agent.agent_id,
            service_id="ELECTROCO-BILL",
            bill_amount=Decimal("350.00"),
            target_input="M-1001",
            idempotency_key="agent-pay-1",
        )
    )
    assert payment.status == PaymentStatus.COMPLETED.value
    # 40% of 2.50 EGP service fee = 1.00 EGP
    assert wallet_svc.get_balance(agent_wallet.wallet_id).available_balance == Decimal("1.00")


def test_topupnet_pending_stays_sent_to_biller_and_max_three_unknown_retries(db_session: Session) -> None:
    wallet_svc = WalletService(db_session)
    cust, wallet = wallet_svc.create_customer(
        CustomerCreateRequest(
            full_name="Async User",
            mobile_number="01066667777",
            email="async@paylink.eg",
            national_id="30101010106666",
            password="password123",
        )
    )
    wallet_svc.top_up(wallet.wallet_id, Decimal("500.00"))

    adapter = MockBillerAdapter(next_outcome=BillerOutcomeStatus.PENDING)
    pay_svc = PaymentService(
        db=db_session,
        wallet_service=wallet_svc,
        business_rules=MockBusinessRulesService(),
        biller_adapter=adapter,
    )
    pending_pay = pay_svc.create_and_process_payment(
        PaymentCreateRequest(
            customer_id=cust.customer_id,
            service_id="TOPUPNET",
            bill_amount=Decimal("100.00"),
            target_input="01012345678",
            idempotency_key="tu-pending-1",
        )
    )
    assert pending_pay.status == PaymentStatus.SENT_TO_BILLER.value
    assert wallet_svc.get_balance(wallet.wallet_id).held_balance == Decimal("102.50")

    completed = pay_svc.handle_topupnet_callback(
        pending_pay.payment_reference,
        BillerPaymentResultDTO(status=BillerOutcomeStatus.CONFIRMED, biller_reference="TU-OK"),
    )
    assert completed.status == PaymentStatus.COMPLETED.value

    # Max 3 retries for Unknown payments
    adapter.next_outcome = BillerOutcomeStatus.TIMEOUT
    adapter.query_outcome = BillerOutcomeStatus.TIMEOUT
    unk_pay = pay_svc.create_and_process_payment(
        PaymentCreateRequest(
            customer_id=cust.customer_id,
            service_id="ELECTROCO-BILL",
            bill_amount=Decimal("50.00"),
            target_input="M-TIMEOUT",
            idempotency_key="unk-retry-limit",
        )
    )
    for _ in range(3):
        pay_svc.retry_unknown_payment(unk_pay.payment_id)
    with pytest.raises(InvalidStateTransitionError):
        pay_svc.retry_unknown_payment(unk_pay.payment_id)


def test_inquiry_lookup_by_reference_and_refund_approval_workflow(client: TestClient) -> None:
    inquiry = client.post(
        "/payments/inquiry",
        json={"service_id": "ELECTROCO-BILL", "bill_amount": "350.00", "target_input": "M-1001"},
    )
    assert inquiry.status_code == 200
    assert inquiry.json()["total_amount"] == "352.50"

    c1 = client.post(
        "/customers",
        json={
            "full_name": "Cust One",
            "mobile_number": "01077778888",
            "email": "c1@paylink.eg",
            "national_id": "30101010107777",
            "password": "password123",
        },
    ).json()
    client.post(f"/wallets/{c1['wallet_id']}/top-up", json={"amount": "500.00"})
    pay = client.post(
        "/payments",
        json={
            "customer_id": c1["customer_id"],
            "service_id": "ELECTROCO-BILL",
            "bill_amount": "350.00",
            "target_input": "M-1001",
            "idempotency_key": "ref-lookup-1",
        },
    ).json()

    by_ref = client.get(f"/payments/by-reference/{pay['payment_reference']}")
    assert by_ref.status_code == 200
    assert len(by_ref.json()["transitions"]) == 3

    # Wrong customer cannot request refund
    wrong_ref = client.post(
        f"/payments/{pay['payment_id']}/refund-requests",
        json={"customer_id": "other-customer", "request_reason": "Not mine"},
    )
    assert wrong_ref.status_code == 403

    req = client.post(
        f"/payments/{pay['payment_id']}/refund-requests",
        json={"customer_id": c1["customer_id"], "request_reason": "Duplicate bill"},
    )
    assert req.status_code == 201
    rr_id = req.json()["refund_request_id"]

    approved = client.post(
        f"/payments/refund-requests/{rr_id}/approve",
        json={"reviewer_id": "SUP-1", "reason": "Verified duplicate"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "APPROVED"

    # Double approval rejected
    dup_approve = client.post(
        f"/payments/refund-requests/{rr_id}/approve",
        json={"reviewer_id": "SUP-1", "reason": "Again"},
    )
    assert dup_approve.status_code == 409

    # Balance restored to 500.00 while payment remains Completed
    assert client.get(f"/wallets/{c1['wallet_id']}/balance").json()["available_balance"] == "500.00"
    assert client.get(f"/payments/{pay['payment_id']}").json()["status"] == "Completed"

    # Admin daily totals report (FR-28)
    totals = client.get("/payments/admin/daily-totals")
    assert totals.status_code == 200
    assert totals.json()["completed_payments_count"] >= 1
