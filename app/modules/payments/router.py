"""FastAPI HTTP endpoints for Person 3 (Payment Processing).

Exposes payment creation (idempotent), status inspection, transition history,
Unknown-payment re-query, TopUpNet asynchronous callbacks, and dispute refund requests.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.contracts.interfaces import BillerPaymentResultDTO
from app.contracts.mocks import (
    MockBillerAdapter,
    MockBusinessRulesService,
    MockNotificationListener,
)
from app.db.session import get_db
from app.modules.payments.events import PaymentEventBus
from app.modules.payments.exceptions import (
    IdempotencyConflictError,
    InvalidStateTransitionError,
    PaymentNotFoundError,
)
from app.modules.payments.schemas import (
    PaymentCreateRequest,
    PaymentResponse,
    PaymentTransitionResponse,
    RefundRequestCreate,
    RefundRequestResponse,
    TopUpNetCallbackRequest,
)
from app.modules.payments.service import PaymentService
from app.modules.wallet.exceptions import CustomerNotFoundError, WalletNotFoundError
from app.modules.wallet.service import WalletService

router = APIRouter(prefix="/payments", tags=["Payment Processing"])


def get_payment_service(db: Session = Depends(get_db)) -> PaymentService:
    """Dependency provider wiring PaymentService with WalletService and P2/P4 mocks.

    Once Person 2 and Person 4 complete their modules, replace the mock instances
    here without changing any payment orchestration logic.
    """
    event_bus = PaymentEventBus()
    event_bus.subscribe(MockNotificationListener())
    return PaymentService(
        db=db,
        wallet_service=WalletService(db),
        business_rules=MockBusinessRulesService(),
        biller_adapter=MockBillerAdapter(),
        event_bus=event_bus,
    )


@router.post("", response_model=PaymentResponse, status_code=status.HTTP_201_CREATED)
def create_payment(
    payload: PaymentCreateRequest,
    service: PaymentService = Depends(get_payment_service),
) -> PaymentResponse:
    """Submit a new bill payment (idempotent per customer_id + idempotency_key)."""
    try:
        return service.create_and_process_payment(payload)
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (CustomerNotFoundError, WalletNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/{payment_id}", response_model=PaymentResponse)
def get_payment(
    payment_id: str,
    service: PaymentService = Depends(get_payment_service),
) -> PaymentResponse:
    """Retrieve a payment record and its current lifecycle status."""
    try:
        return service.get_payment(payment_id)
    except PaymentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{payment_id}/transitions", response_model=list[PaymentTransitionResponse])
def get_payment_transitions(
    payment_id: str,
    service: PaymentService = Depends(get_payment_service),
) -> list[PaymentTransitionResponse]:
    """Return the append-only state transition history for a payment."""
    try:
        return service.get_payment_transitions(payment_id)
    except PaymentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{payment_id}/retry", response_model=PaymentResponse)
def retry_unknown_payment(
    payment_id: str,
    service: PaymentService = Depends(get_payment_service),
) -> PaymentResponse:
    """Re-query the biller for a payment stuck in Unknown status."""
    try:
        return service.retry_unknown_payment(payment_id)
    except PaymentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidStateTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/callbacks/topupnet", response_model=PaymentResponse)
def topupnet_callback(
    payload: TopUpNetCallbackRequest,
    service: PaymentService = Depends(get_payment_service),
) -> PaymentResponse:
    """Receive an asynchronous TopUpNet confirmation/refusal callback (idempotent)."""
    try:
        outcome = BillerPaymentResultDTO(
            status=payload.status,
            biller_reference=payload.biller_reference,
            reason=payload.reason,
        )
        return service.handle_topupnet_callback(payload.payment_reference, outcome)
    except PaymentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/{payment_id}/refund-requests",
    response_model=RefundRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_refund_request(
    payment_id: str,
    payload: RefundRequestCreate,
    service: PaymentService = Depends(get_payment_service),
) -> RefundRequestResponse:
    """Open a separate refund/dispute request for a Completed payment."""
    try:
        return service.create_refund_request(payment_id, payload)
    except PaymentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidStateTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
