"""Unit & hard-case tests for Task 2: Person 1 WalletService."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.modules.wallet.exceptions import (
    HoldAlreadyProcessedError,
    HoldNotFoundError,
    InsufficientFundsError,
    InvalidAmountError,
)
from app.modules.wallet.schemas import CustomerCreateRequest
from app.modules.wallet.service import WalletService


def _make_customer(service: WalletService, suffix: str = "1"):
    req = CustomerCreateRequest(
        full_name=f"Mazen Test {suffix}",
        mobile_number=f"0100000000{suffix}",
        email=f"mazen{suffix}@paylink.eg",
        national_id=f"3010101010101{suffix}",
        password="secret123",
    )
    return service.create_customer(req)


def test_top_up_increases_available_balance(db_session: Session) -> None:
    svc = WalletService(db_session)
    _, wallet = _make_customer(svc)

    balance = svc.top_up(wallet.wallet_id, Decimal("500.00"), reference="CARD-01")
    assert balance.available_balance == Decimal("500.00")
    assert balance.held_balance == Decimal("0.00")


def test_top_up_rejects_non_positive_amount(db_session: Session) -> None:
    svc = WalletService(db_session)
    _, wallet = _make_customer(svc)

    with pytest.raises(InvalidAmountError):
        svc.top_up(wallet.wallet_id, Decimal("0.00"))
    with pytest.raises(InvalidAmountError):
        svc.top_up(wallet.wallet_id, Decimal("-10.00"))


def test_hold_and_capture_happy_path(db_session: Session) -> None:
    svc = WalletService(db_session)
    _, wallet = _make_customer(svc)
    svc.top_up(wallet.wallet_id, Decimal("500.00"))

    # Hold 352.50 (like the electricity payment example!)
    svc.hold_funds(wallet.wallet_id, Decimal("352.50"), payment_id="pay-1")
    bal = svc.get_balance(wallet.wallet_id)
    assert bal.available_balance == Decimal("147.50")
    assert bal.held_balance == Decimal("352.50")

    # Capture 352.50 on confirmed success
    svc.capture_hold(wallet.wallet_id, Decimal("352.50"), payment_id="pay-1")
    bal = svc.get_balance(wallet.wallet_id)
    assert bal.available_balance == Decimal("147.50")
    assert bal.held_balance == Decimal("0.00")

    # Capturing the same payment twice must fail
    with pytest.raises(HoldAlreadyProcessedError):
        svc.capture_hold(wallet.wallet_id, Decimal("352.50"), payment_id="pay-1")


def test_hold_and_release_on_failure(db_session: Session) -> None:
    svc = WalletService(db_session)
    _, wallet = _make_customer(svc)
    svc.top_up(wallet.wallet_id, Decimal("500.00"))

    svc.hold_funds(wallet.wallet_id, Decimal("200.00"), payment_id="pay-2")
    svc.release_hold(wallet.wallet_id, Decimal("200.00"), payment_id="pay-2")

    bal = svc.get_balance(wallet.wallet_id)
    assert bal.available_balance == Decimal("500.00")
    assert bal.held_balance == Decimal("0.00")

    # Releasing twice or capturing after release must fail
    with pytest.raises(HoldAlreadyProcessedError):
        svc.release_hold(wallet.wallet_id, Decimal("200.00"), payment_id="pay-2")
    with pytest.raises(HoldAlreadyProcessedError):
        svc.capture_hold(wallet.wallet_id, Decimal("200.00"), payment_id="pay-2")


def test_hold_insufficient_funds_and_missing_hold(db_session: Session) -> None:
    svc = WalletService(db_session)
    _, wallet = _make_customer(svc)
    svc.top_up(wallet.wallet_id, Decimal("100.00"))

    with pytest.raises(InsufficientFundsError):
        svc.hold_funds(wallet.wallet_id, Decimal("150.00"), payment_id="pay-3")

    with pytest.raises(HoldNotFoundError):
        svc.capture_hold(wallet.wallet_id, Decimal("50.00"), payment_id="non-existent")


def test_refund_credits_available_balance(db_session: Session) -> None:
    svc = WalletService(db_session)
    _, wallet = _make_customer(svc)
    svc.top_up(wallet.wallet_id, Decimal("100.00"))

    svc.refund(wallet.wallet_id, Decimal("50.00"), payment_id="pay-dispute", reason="Approved dispute")
    bal = svc.get_balance(wallet.wallet_id)
    assert bal.available_balance == Decimal("150.00")


def test_hard_case_concurrent_holds_never_go_negative() -> None:
    """Hard Case #4 (Person 1 Lead): Two concurrent payments of 350 EGP on a 500 EGP wallet.

    Exactly ONE must succeed and the other must fail with InsufficientFundsError.
    Available balance must end at 150.00 (never negative!).
    """
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    with SessionFactory() as setup_db:
        svc = WalletService(setup_db)
        _, wallet = _make_customer(svc, suffix="9")
        svc.top_up(wallet.wallet_id, Decimal("500.00"))
        wallet_id = wallet.wallet_id

    def attempt_hold(payment_id: str) -> str:
        with SessionFactory() as thread_db:
            thread_svc = WalletService(thread_db)
            try:
                thread_svc.hold_funds(wallet_id, Decimal("350.00"), payment_id=payment_id)
                return "SUCCESS"
            except InsufficientFundsError:
                return "INSUFFICIENT"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt_hold, ["concurrent-1", "concurrent-2"]))

    assert sorted(results) == ["INSUFFICIENT", "SUCCESS"]

    with SessionFactory() as verify_db:
        bal = WalletService(verify_db).get_balance(wallet_id)
        assert bal.available_balance == Decimal("150.00")
        assert bal.held_balance == Decimal("350.00")
