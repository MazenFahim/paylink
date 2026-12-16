from abc import ABC, abstractmethod
from datetime import datetime, timezone
from decimal import Decimal
from app.schemas.business_rules import FraudCheckRequestDTO, FraudCheckResultDTO


class FraudCheckHandler(ABC):
    def __init__(self) -> None:
        self._next: FraudCheckHandler | None = None

    def set_next(self, handler: "FraudCheckHandler") -> "FraudCheckHandler":
        self._next = handler
        return handler

    def handle(self, request: FraudCheckRequestDTO, now_utc: datetime) -> FraudCheckResultDTO:
        result = self._check(request, now_utc)
        if not result.passed:
            return result
        if self._next:
            return self._next.handle(request, now_utc)
        return FraudCheckResultDTO(passed=True)

    @abstractmethod
    def _check(self, request: FraudCheckRequestDTO, now_utc: datetime) -> FraudCheckResultDTO:
        pass


class AccountStatusHandler(FraudCheckHandler):
    def _check(self, request: FraudCheckRequestDTO, now_utc: datetime) -> FraudCheckResultDTO:
        if request.account_status.strip().lower() in {"blocked", "suspended"}:
            blocked_until = request.blocked_until
            if blocked_until is not None and blocked_until.tzinfo is None:
                blocked_until = blocked_until.replace(tzinfo=timezone.utc)
            if blocked_until is None or blocked_until > now_utc:
                return FraudCheckResultDTO(
                    passed=False,
                    rejection_code="ACCOUNT_BLOCKED",
                    rejection_message="Customer account is currently blocked.",
                )
        return FraudCheckResultDTO(passed=True)


class VelocityCheckHandler(FraudCheckHandler):
    def __init__(self, max_attempts: int = 5, block_minutes: int = 10) -> None:
        super().__init__()
        self.max_attempts = max_attempts
        self.block_minutes = block_minutes

    def _check(self, request: FraudCheckRequestDTO, now_utc: datetime) -> FraudCheckResultDTO:
        if request.recent_attempts_60s >= self.max_attempts:
            return FraudCheckResultDTO(
                passed=False,
                rejection_code="VELOCITY_LIMIT_EXCEEDED",
                rejection_message=f"More than {self.max_attempts} payments in 60 seconds.",
                trigger_temp_block=True,
                block_duration_minutes=self.block_minutes,
            )
        return FraudCheckResultDTO(passed=True)


class SingleLimitHandler(FraudCheckHandler):
    def __init__(self, min_amount: Decimal = Decimal("5.00"), max_amount: Decimal = Decimal("10000.00")) -> None:
        super().__init__()
        self.min_amount = min_amount
        self.max_amount = max_amount

    def _check(self, request: FraudCheckRequestDTO, now_utc: datetime) -> FraudCheckResultDTO:
        effective_min = (
            max(self.min_amount, request.service_min_amount)
            if request.service_min_amount is not None
            else self.min_amount
        )
        effective_max = (
            min(self.max_amount, request.service_max_amount)
            if request.service_max_amount is not None
            else self.max_amount
        )
        if request.bill_amount < effective_min or request.bill_amount > effective_max:
            return FraudCheckResultDTO(
                passed=False,
                rejection_code="SINGLE_LIMIT_EXCEEDED",
                rejection_message=f"Bill amount must be between {effective_min} and {effective_max} EGP.",
            )
        return FraudCheckResultDTO(passed=True)


class DailyLimitHandler(FraudCheckHandler):
    def __init__(
        self,
        basic_limit: Decimal = Decimal("5000.00"),
        verified_limit: Decimal = Decimal("30000.00"),
    ) -> None:
        super().__init__()
        self.basic_limit = basic_limit
        self.verified_limit = verified_limit

    def _check(self, request: FraudCheckRequestDTO, now_utc: datetime) -> FraudCheckResultDTO:
        # Support both Person 1 ("FULL") and Person 2 ("verified") level names.
        is_verified = request.verification_level.strip().lower() in {"verified", "full"}
        limit = self.verified_limit if is_verified else self.basic_limit
        if request.today_spent + request.bill_amount > limit:
            return FraudCheckResultDTO(
                passed=False,
                rejection_code="DAILY_LIMIT_EXCEEDED",
                rejection_message=f"Daily payment limit of {limit} EGP exceeded.",
            )
        return FraudCheckResultDTO(passed=True)


class FraudCheckPipeline:
    def __init__(
        self,
        max_velocity_attempts: int = 5,
        block_minutes: int = 10,
        min_single: Decimal = Decimal("5.00"),
        max_single: Decimal = Decimal("10000.00"),
        basic_daily_limit: Decimal = Decimal("5000.00"),
        verified_daily_limit: Decimal = Decimal("30000.00"),
    ) -> None:
        self.head = AccountStatusHandler()
        (
            self.head.set_next(VelocityCheckHandler(max_velocity_attempts, block_minutes))
            .set_next(SingleLimitHandler(min_single, max_single))
            .set_next(DailyLimitHandler(basic_daily_limit, verified_daily_limit))
        )

    def evaluate(self, request: FraudCheckRequestDTO, now_utc: datetime | None = None) -> FraudCheckResultDTO:
        current_time = now_utc or datetime.now(timezone.utc)
        return self.head.handle(request, current_time)