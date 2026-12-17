from datetime import datetime, timedelta, timezone
from decimal import Decimal
from app.schemas.business_rules import FraudCheckRequestDTO
from app.services.fraud_service import FraudCheckPipeline


def _base_request(**overrides) -> FraudCheckRequestDTO:
    data = {
        "customer_id": "C-100",
        "service_id": "SRV-1",
        "bill_amount": Decimal("350.00"),
        "verification_level": "basic",
        "account_status": "active",
        "blocked_until": None,
        "today_spent": Decimal("1000.00"),
        "recent_attempts_60s": 1,
    }
    data.update(overrides)
    return FraudCheckRequestDTO(**data)


def test_valid_payment_passes_all_checks() -> None:
    pipeline = FraudCheckPipeline()
    result = pipeline.evaluate(_base_request())
    assert result.passed is True
    assert result.rejection_code is None


def test_blocked_account_rejected() -> None:
    pipeline = FraudCheckPipeline()
    future = datetime.now(timezone.utc) + timedelta(minutes=5)
    result = pipeline.evaluate(_base_request(account_status="blocked", blocked_until=future))
    assert result.passed is False
    assert result.rejection_code == "ACCOUNT_BLOCKED"


def test_velocity_limit_triggers_10_min_block() -> None:
    pipeline = FraudCheckPipeline()
    result = pipeline.evaluate(_base_request(recent_attempts_60s=5))
    assert result.passed is False
    assert result.rejection_code == "VELOCITY_LIMIT_EXCEEDED"
    assert result.trigger_temp_block is True
    assert result.block_duration_minutes == 10


def test_single_payment_limit_boundaries() -> None:
    pipeline = FraudCheckPipeline()
    assert pipeline.evaluate(_base_request(bill_amount=Decimal("4.99"))).rejection_code == "SINGLE_LIMIT_EXCEEDED"
    assert pipeline.evaluate(_base_request(bill_amount=Decimal("5.00"))).passed is True
    assert pipeline.evaluate(_base_request(bill_amount=Decimal("10000.00"), verification_level="verified")).passed is True
    assert pipeline.evaluate(_base_request(bill_amount=Decimal("10000.01"), verification_level="verified")).rejection_code == "SINGLE_LIMIT_EXCEEDED"


def test_daily_limit_basic_vs_verified() -> None:
    pipeline = FraudCheckPipeline()
    basic_fail = pipeline.evaluate(_base_request(verification_level="basic", today_spent=Decimal("4500.00"), bill_amount=Decimal("500.01")))
    assert basic_fail.passed is False
    assert basic_fail.rejection_code == "DAILY_LIMIT_EXCEEDED"

    basic_ok = pipeline.evaluate(_base_request(verification_level="basic", today_spent=Decimal("4500.00"), bill_amount=Decimal("500.00")))
    assert basic_ok.passed is True

    verified_ok = pipeline.evaluate(_base_request(verification_level="verified", today_spent=Decimal("25000.00"), bill_amount=Decimal("5000.00")))
    assert verified_ok.passed is True