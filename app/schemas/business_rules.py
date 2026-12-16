from datetime import datetime
from decimal import Decimal
from enum import Enum
from pydantic import BaseModel, Field, ConfigDict


class FeeType(str, Enum):
    FIXED = "FIXED"
    PERCENTAGE = "PERCENTAGE"
    TIERED = "TIERED"


class DiscrepancyType(str, Enum):
    MATCHED = "MATCHED"
    BILLER_PAID_PAYLINK_FAILED = "BILLER_PAID_PAYLINK_FAILED"
    MISSING_AT_BILLER = "MISSING_AT_BILLER"
    MISSING_AT_PAYLINK = "MISSING_AT_PAYLINK"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"


class ServiceConfigDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    service_id: str
    biller_id: str
    biller_code: str
    service_code: str
    service_name: str
    required_input_field: str
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    supports_live_inquiry: bool
    is_active: bool


class FeeQuoteDTO(BaseModel):
    bill_amount: Decimal
    service_fee: Decimal
    total_amount: Decimal
    agent_commission: Decimal = Decimal("0.00")
    is_promotional: bool = False
    applied_rule_id: str | None = None


class FraudCheckRequestDTO(BaseModel):
    customer_id: str
    service_id: str
    bill_amount: Decimal
    verification_level: str
    account_status: str
    blocked_until: datetime | None = None
    today_spent: Decimal
    recent_attempts_60s: int
    service_min_amount: Decimal | None = None
    service_max_amount: Decimal | None = None


class FraudCheckResultDTO(BaseModel):
    passed: bool
    rejection_code: str | None = None
    rejection_message: str | None = None
    trigger_temp_block: bool = False
    block_duration_minutes: int = 10

    @property
    def approved(self) -> bool:
        """Compatibility alias matching Person 3's FraudCheckResultDTO contract."""
        return self.passed

    @property
    def reason(self) -> str | None:
        """Compatibility alias combining rejection code and message for Person 3."""
        if self.rejection_code and self.rejection_message:
            return f"{self.rejection_code}: {self.rejection_message}"
        return self.rejection_message or self.rejection_code