from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field

TWO_DP = Decimal("0.01")

# Convert numeric inputs to exact 2-decimal-place EGP money values.
def to_money(value: Decimal | int | str) -> Decimal:
    if isinstance(value, float):
        raise ValueError("Floating point values are not allowed for money amounts")
    try:
        dec = Decimal(str(value)) if not isinstance(value, Decimal) else value
    except InvalidOperation as exc:
        raise ValueError(f"Invalid money amount: {value!r}") from exc
    return dec.quantize(TWO_DP, rounding=ROUND_HALF_UP)

# Convert between EGP pounds and integer piasters for ElectroCo API v2.
def to_piasters(amount: Decimal) -> int:
    return int((to_money(amount) * 100).to_integral_value(rounding=ROUND_HALF_UP))

def from_piasters(piasters: int | str) -> Decimal:
    return to_money(Decimal(int(piasters)) / Decimal(100))

class BillerStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    PENDING = "PENDING"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    NOT_FOUND = "NOT_FOUND"

class NormalizedErrorCode(str, Enum):
    BILLER_TIMEOUT = "BILLER_TIMEOUT"
    BILLER_UNAVAILABLE = "BILLER_UNAVAILABLE"
    BILLER_OVERPAYMENT = "BILLER_OVERPAYMENT"
    BILLER_INVALID_INPUT = "BILLER_INVALID_INPUT"
    BILLER_NO_BILL_DUE = "BILLER_NO_BILL_DUE"
    BILLER_REFUSED = "BILLER_REFUSED"
    BILLER_PROTOCOL_ERROR = "BILLER_PROTOCOL_ERROR"
    BILLER_NOT_FOUND = "BILLER_NOT_FOUND"

class BillInquiryRequest(BaseModel):
    biller_code: str
    service_code: str
    customer_inputs: dict[str, str] = Field(default_factory=dict)
    correlation_id: str | None = None

class BillInquiryResponse(BaseModel):
    biller_code: str
    service_code: str
    biller_reference: str | None = None
    bill_amount: Decimal
    due_date: str | None = None
    customer_name: str | None = None
    raw_status: str = "OK"
    details: dict[str, Any] = Field(default_factory=dict)


class BillerPaymentRequest(BaseModel):
    payment_id: str
    payment_reference: str
    biller_code: str
    service_code: str
    amount: Decimal
    customer_inputs: dict[str, str] = Field(default_factory=dict)
    idempotency_key: str
    inquiry_reference: str | None = None


class BillerPaymentResponse(BaseModel):
    payment_reference: str
    biller_code: str
    status: BillerStatus
    biller_tx_id: str | None = None
    error_code: NormalizedErrorCode | None = None
    error_message: str | None = None
    raw_code: str | None = None
    is_async: bool = False


class BillerStatusResponse(BaseModel):
    payment_reference: str
    biller_code: str
    status: BillerStatus
    biller_tx_id: str | None = None
    error_code: NormalizedErrorCode | None = None
    error_message: str | None = None
    raw_code: str | None = None


class NormalizedCallbackEvent(BaseModel):
    biller_code: str
    payment_reference: str
    status: BillerStatus
    biller_tx_id: str | None = None
    error_code: NormalizedErrorCode | None = None
    error_message: str | None = None
    callback_id: str | None = None

# Exception hierarchy for adapter-level inquiry and registration errors.
class BillerIntegrationError(Exception):
    def __init__(
        self,
        error_code: NormalizedErrorCode,
        message: str,
        *,
        retryable: bool = False,
        raw_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.retryable = retryable
        self.raw_code = raw_code


class BillerTimeoutError(BillerIntegrationError):
    def __init__(self, message: str = "Biller request timed out") -> None:
        super().__init__(NormalizedErrorCode.BILLER_TIMEOUT, message, retryable=True)


class BillerUnavailableError(BillerIntegrationError):
    def __init__(self, message: str = "Biller service unavailable") -> None:
        super().__init__(NormalizedErrorCode.BILLER_UNAVAILABLE, message, retryable=True)

class BillerValidationError(BillerIntegrationError):
    def __init__(
        self,
        message: str,
        error_code: NormalizedErrorCode = NormalizedErrorCode.BILLER_INVALID_INPUT,
        raw_code: str | None = None,
    ) -> None:
        super().__init__(error_code, message, retryable=False, raw_code=raw_code)


class BillerNotRegisteredError(KeyError):
    pass