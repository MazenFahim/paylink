"""Pydantic request/response schemas for Person 3 (Payment Processing)."""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.interfaces import BillerOutcomeStatus
from app.modules.payments.state_machine import PaymentStatus


class PaymentCreateRequest(BaseModel):
    """Payload to submit a new bill payment (requires an idempotency key)."""

    customer_id: str = Field(..., min_length=1)
    service_id: str = Field(..., min_length=1)
    bill_amount: Decimal = Field(..., gt=0, decimal_places=2)
    target_input: str = Field(..., min_length=1, max_length=100)
    idempotency_key: str = Field(..., min_length=1, max_length=100)
    agent_id: str | None = None
    inquiry_id: str | None = None


class PaymentTransitionResponse(BaseModel):
    """Single recorded state transition for auditability."""

    model_config = ConfigDict(from_attributes=True)

    transition_id: str
    from_state: str
    to_state: str
    reason_event: str
    created_at: datetime


class PaymentResponse(BaseModel):
    """Public representation of a payment and its current lifecycle status."""

    model_config = ConfigDict(from_attributes=True)

    payment_id: str
    payment_reference: str
    customer_id: str
    agent_id: str | None = None
    service_id: str
    bill_amount: Decimal
    service_fee: Decimal
    total_amount: Decimal
    target_input: str
    idempotency_key: str
    status: PaymentStatus
    rejection_reason: str | None = None
    failure_reason: str | None = None
    biller_reference: str | None = None
    retry_count: int
    created_at: datetime
    updated_at: datetime


class TopUpNetCallbackRequest(BaseModel):
    """Asynchronous callback payload sent by TopUpNet (via Person 4 adapter)."""

    payment_reference: str = Field(..., min_length=1)
    status: BillerOutcomeStatus
    biller_reference: str | None = None
    reason: str | None = None


class RefundRequestCreate(BaseModel):
    """Dispute/refund request for an already-Completed payment."""

    customer_id: str = Field(..., min_length=1)
    request_reason: str = Field(..., min_length=3)


class RefundRequestResponse(BaseModel):
    """Public representation of a customer refund request."""

    model_config = ConfigDict(from_attributes=True)

    refund_request_id: str
    payment_id: str
    customer_id: str
    request_reason: str
    status: str
    reviewed_by: str | None = None
    decision_reason: str | None = None
    created_at: datetime
    resolved_at: datetime | None = None


class RefundDecisionRequest(BaseModel):
    """Support employee approval/rejection payload for a refund request."""

    reviewer_id: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)


class BillInquiryRequest(BaseModel):
    """Pre-payment inquiry request showing bill amount, fee, and total without holding funds."""

    service_id: str = Field(..., min_length=1)
    bill_amount: Decimal | None = Field(default=None, gt=0, decimal_places=2)
    target_input: str = Field(..., min_length=1, max_length=100)
    agent_id: str | None = None


class BillInquiryResponse(BaseModel):
    """Pre-payment quote returned to the customer (FR-8)."""

    service_id: str
    bill_amount: Decimal
    service_fee: Decimal
    total_amount: Decimal
    agent_commission: Decimal = Decimal("0.00")


class PaymentDetailResponse(PaymentResponse):
    """Payment response enriched with chronological state transitions (FR-20)."""

    transitions: list[PaymentTransitionResponse] = Field(default_factory=list)
