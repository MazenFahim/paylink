from abc import ABC, abstractmethod
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from app.schemas.business_rules import FeeQuoteDTO


def _round_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class FeeCalculationStrategy(ABC):
    @abstractmethod
    def compute_fee(self, bill_amount: Decimal, now_utc: datetime) -> tuple[Decimal, bool]:
        pass


class FixedFeeStrategy(FeeCalculationStrategy):
    def __init__(self, fixed_fee: Decimal) -> None:
        self.fixed_fee = fixed_fee

    def compute_fee(self, bill_amount: Decimal, now_utc: datetime) -> tuple[Decimal, bool]:
        return _round_money(self.fixed_fee), False


class PercentageFeeStrategy(FeeCalculationStrategy):
    def __init__(self, rate: Decimal, min_fee: Decimal) -> None:
        self.rate = rate
        self.min_fee = min_fee

    def compute_fee(self, bill_amount: Decimal, now_utc: datetime) -> tuple[Decimal, bool]:
        raw_fee = _round_money(bill_amount * self.rate)
        return max(raw_fee, _round_money(self.min_fee)), False


class TieredFeeStrategy(FeeCalculationStrategy):
    def __init__(self, threshold: Decimal, tier1_fee: Decimal, tier2_fee: Decimal) -> None:
        self.threshold = threshold
        self.tier1_fee = tier1_fee
        self.tier2_fee = tier2_fee

    def compute_fee(self, bill_amount: Decimal, now_utc: datetime) -> tuple[Decimal, bool]:
        fee = self.tier1_fee if bill_amount <= self.threshold else self.tier2_fee
        return _round_money(fee), False


class PromotionalFeeStrategy(FeeCalculationStrategy):
    def __init__(
        self,
        fallback_strategy: FeeCalculationStrategy,
        promo_fee: Decimal,
        start_utc: datetime,
        end_utc: datetime,
    ) -> None:
        self.fallback_strategy = fallback_strategy
        self.promo_fee = promo_fee
        self.start_utc = start_utc
        self.end_utc = end_utc

    def compute_fee(self, bill_amount: Decimal, now_utc: datetime) -> tuple[Decimal, bool]:
        start = self.start_utc.replace(tzinfo=timezone.utc) if self.start_utc.tzinfo is None else self.start_utc
        end = self.end_utc.replace(tzinfo=timezone.utc) if self.end_utc.tzinfo is None else self.end_utc
        if start <= now_utc <= end:
            return _round_money(self.promo_fee), True
        return self.fallback_strategy.compute_fee(bill_amount, now_utc)


class FeeCalculatorService:
    def __init__(
        self,
        strategy: FeeCalculationStrategy,
        commission_rate: Decimal = Decimal("0.40"),
    ) -> None:
        self.strategy = strategy
        self.commission_rate = commission_rate

    def calculate(
        self,
        bill_amount: Decimal,
        has_agent: bool = False,
        now_utc: datetime | None = None,
        rule_id: str | None = None,
    ) -> FeeQuoteDTO:
        current_time = now_utc or datetime.now(timezone.utc)
        fee, is_promo = self.strategy.compute_fee(bill_amount, current_time)
        commission = _round_money(fee * self.commission_rate) if has_agent else Decimal("0.00")
        return FeeQuoteDTO(
            bill_amount=_round_money(bill_amount),
            service_fee=fee,
            total_amount=_round_money(bill_amount + fee),
            agent_commission=commission,
            is_promotional=is_promo,
            applied_rule_id=rule_id,
        )