"""FastAPI HTTP endpoints for Person 3 (Payment Processing).

Exposes payment creation (idempotent), status inspection, transition history,
Unknown-payment re-query, TopUpNet asynchronous callbacks, and dispute refund requests.
"""

from importlib.util import find_spec

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.contracts.interfaces import (
    BillerAdapterProtocol,
    BillerPaymentResultDTO,
    BusinessRulesProtocol,
)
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
    UnauthorizedRefundActionError,
)
from app.modules.payments.schemas import (
    BillInquiryRequest,
    BillInquiryResponse,
    PaymentCreateRequest,
    PaymentDetailResponse,
    PaymentResponse,
    PaymentTransitionResponse,
    RefundDecisionRequest,
    RefundRequestCreate,
    RefundRequestResponse,
    TopUpNetCallbackRequest,
)
from app.modules.payments.service import PaymentService
from app.modules.wallet.exceptions import CustomerNotFoundError, WalletNotFoundError
from app.modules.wallet.service import WalletCustomerContactLookup, WalletService

router = APIRouter(prefix="/payments", tags=["Payment Processing"])


def _module_exists(dotted_name: str) -> bool:
    parts = dotted_name.split(".")
    for i in range(1, len(parts) + 1):
        if find_spec(".".join(parts[:i])) is None:
            return False
    return True


def _resolve_business_rules(db: Session) -> BusinessRulesProtocol:
    """Use Person 2's DB-backed BusinessRulesService when present, else isolated test mock."""
    if _module_exists("app.services.business_rules_service"):
        from app.services.business_rules_service import BusinessRulesService

        return BusinessRulesService(db)
    return MockBusinessRulesService()


def _resolve_biller_adapter(db: Session, request: Request | None = None) -> BillerAdapterProtocol:
    """Use Person 4's BillerAdapterBridge when present, else isolated test mock."""
    if _module_exists("app.integrations.factory"):
        from app.integrations.factory import BillerAdapterBridge, create_default_biller_registry

        registry = (
            getattr(request.app.state, "biller_registry", None)
            if request is not None
            else None
        ) or create_default_biller_registry()
        return BillerAdapterBridge(registry, db=db)
    return MockBillerAdapter()


def _resolve_event_bus(db: Session, request: Request | None = None) -> PaymentEventBus:
    """Subscribe Person 4's NotificationObserver (with P1 contact lookup) when present."""
    event_bus = PaymentEventBus()
    if _module_exists("app.notifications.service"):
        from app.notifications.service import NotificationObserver, NotificationService

        service = (
            getattr(request.app.state, "notification_service", None)
            if request is not None
            else None
        )
        if service is None:
            service = NotificationService(contact_lookup=WalletCustomerContactLookup(db))
        else:
            service = NotificationService(
                providers=service.providers,
                repository=service.repository,
                contact_lookup=WalletCustomerContactLookup(db),
                max_retries=service.max_retries,
                retry_delay_seconds=service.retry_delay_seconds,
            )
        event_bus.subscribe(NotificationObserver(service))
    else:
        event_bus.subscribe(MockNotificationListener())
    return event_bus


def get_payment_service(
    request: Request,
    db: Session = Depends(get_db),
) -> PaymentService:
    """Dependency provider wiring PaymentService with P1, P2, and P4 implementations."""
    return PaymentService(
        db=db,
        wallet_service=WalletService(db),
        business_rules=_resolve_business_rules(db),
        biller_adapter=_resolve_biller_adapter(db, request),
        event_bus=_resolve_event_bus(db, request),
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


@router.post("/inquiry", response_model=BillInquiryResponse)
def inquire_bill(
    payload: BillInquiryRequest,
    service: PaymentService = Depends(get_payment_service),
) -> BillInquiryResponse:
    """Run a pre-payment bill inquiry and fee quote without holding funds (FR-8)."""
    try:
        quote = service.inquire_bill(
            service_id=payload.service_id,
            bill_amount=payload.bill_amount,
            target_input=payload.target_input,
            agent_id=payload.agent_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return BillInquiryResponse(
        service_id=payload.service_id,
        bill_amount=quote.bill_amount,
        service_fee=quote.service_fee,
        total_amount=quote.total_amount,
        agent_commission=quote.agent_commission,
    )


@router.get("/admin/daily-totals")
def get_daily_totals(
    date: str | None = None,
    service: PaymentService = Depends(get_payment_service),
) -> dict:
    """Return daily summary totals for completed payments, fees, commissions, and failures (FR-28)."""
    try:
        return service.get_daily_totals(report_date=date)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid date format (expected YYYY-MM-DD)") from exc


@router.get("/by-reference/{payment_reference}", response_model=PaymentDetailResponse)
def get_payment_by_reference(
    payment_reference: str,
    service: PaymentService = Depends(get_payment_service),
) -> PaymentDetailResponse:
    """Support lookup by payment reference returning full lifecycle history (FR-20)."""
    try:
        payment = service.get_payment_by_reference(payment_reference)
        transitions = service.get_payment_transitions(payment.payment_id)
    except PaymentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    base = PaymentResponse.model_validate(payment)
    return PaymentDetailResponse(
        **base.model_dump(),
        transitions=[PaymentTransitionResponse.model_validate(t) for t in transitions],
    )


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
    except UnauthorizedRefundActionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except PaymentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidStateTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/refund-requests/{refund_request_id}/approve", response_model=RefundRequestResponse)
def approve_refund_request(
    refund_request_id: str,
    payload: RefundDecisionRequest,
    service: PaymentService = Depends(get_payment_service),
) -> RefundRequestResponse:
    """Support approval of a customer refund request via append-only ledger credit (FR-27)."""
    try:
        return service.approve_refund_request(
            refund_request_id, reviewer_id=payload.reviewer_id, reason=payload.reason
        )
    except PaymentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidStateTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/refund-requests/{refund_request_id}/reject", response_model=RefundRequestResponse)
def reject_refund_request(
    refund_request_id: str,
    payload: RefundDecisionRequest,
    service: PaymentService = Depends(get_payment_service),
) -> RefundRequestResponse:
    """Support rejection of a customer refund request without crediting wallet (FR-27)."""
    try:
        return service.reject_refund_request(
            refund_request_id, reviewer_id=payload.reviewer_id, reason=payload.reason
        )
    except PaymentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidStateTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
