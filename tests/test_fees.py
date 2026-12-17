from datetime import datetime, timezone
from decimal import Decimal
from app.services.fee_service import (
    FeeCalculatorService,
    FixedFeeStrategy,
    PercentageFeeStrategy,
    TieredFeeStrategy,
    PromotionalFeeStrategy,
)


def test_fixed_fee_electricity_and_water() -> None:
    service = FeeCalculatorService(FixedFeeStrategy(Decimal("2.50")))
    quote = service.calculate(bill_amount=Decimal("350.00"), has_agent=False)
    assert quote.service_fee == Decimal("2.50")
    assert quote.total_amount == Decimal("352.50")
    assert quote.agent_commission == Decimal("0.00")


def test_percentage_fee_topup_with_minimum_and_rounding() -> None:
    service = FeeCalculatorService(
        PercentageFeeStrategy(rate=Decimal("0.015"), min_fee=Decimal("1.00"))
    )
    low_quote = service.calculate(bill_amount=Decimal("50.00"), has_agent=False)
    assert low_quote.service_fee == Decimal("1.00")

    rounded_quote = service.calculate(bill_amount=Decimal("100.50"), has_agent=True)
    assert rounded_quote.service_fee == Decimal("1.51")
    assert rounded_quote.agent_commission == Decimal("0.60")


def test_tiered_fee_internet_boundary() -> None:
    strategy = TieredFeeStrategy(
        threshold=Decimal("200.00"),
        tier1_fee=Decimal("2.00"),
        tier2_fee=Decimal("4.00"),
    )
    service = FeeCalculatorService(strategy)
    assert service.calculate(bill_amount=Decimal("200.00"), has_agent=False).service_fee == Decimal("2.00")
    assert service.calculate(bill_amount=Decimal("200.01"), has_agent=False).service_fee == Decimal("4.00")


def test_promotional_zero_fee_and_zero_commission() -> None:
    base = FixedFeeStrategy(Decimal("2.50"))
    promo = PromotionalFeeStrategy(
        fallback_strategy=base,
        promo_fee=Decimal("0.00"),
        start_utc=datetime(2026, 12, 1, tzinfo=timezone.utc),
        end_utc=datetime(2026, 12, 10, tzinfo=timezone.utc),
    )
    service = FeeCalculatorService(promo)
    quote = service.calculate(
        bill_amount=Decimal("350.00"),
        has_agent=True,
        now_utc=datetime(2026, 12, 5, tzinfo=timezone.utc),
    )
    assert quote.service_fee == Decimal("0.00")
    assert quote.agent_commission == Decimal("0.00")
    assert quote.is_promotional is True