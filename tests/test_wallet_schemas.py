"""Unit tests for Task 1: Person 1 Wallet Pydantic schemas."""

from datetime import datetime, timezone
from decimal import Decimal
import pytest
from pydantic import ValidationError

from app.modules.wallet import schemas


def test_topup_request_valid() -> None:
    req = schemas.TopUpRequest(amount=Decimal("500.00"), reference="CARD-123")
    assert req.amount == Decimal("500.00")
    assert req.reference == "CARD-123"
    assert req.description is None


def test_topup_request_rejects_zero_or_negative() -> None:
    with pytest.raises(ValidationError):
        schemas.TopUpRequest(amount=Decimal("0.00"))
    with pytest.raises(ValidationError):
        schemas.TopUpRequest(amount=Decimal("-50.00"))


def test_wallet_balance_response() -> None:
    res = schemas.WalletBalanceResponse(
        wallet_id="w-1",
        available_balance=Decimal("350.00"),
        held_balance=Decimal("100.00"),
    )
    assert res.currency == "EGP"
    assert res.available_balance == Decimal("350.00")
    assert res.held_balance == Decimal("100.00")


def test_ledger_entry_response_from_attributes() -> None:
    class DummyORM:
        entry_id = "e-1"
        wallet_id = "w-1"
        amount = Decimal("200.00")
        balance_bucket = "AVAILABLE"
        entry_type = "TOP_UP"
        related_reference = "REF-1"
        description = "Initial top-up"
        created_at = datetime.now(timezone.utc)

    res = schemas.LedgerEntryResponse.model_validate(DummyORM())
    assert res.entry_id == "e-1"
    assert res.amount == Decimal("200.00")
    assert res.balance_bucket == "AVAILABLE"
