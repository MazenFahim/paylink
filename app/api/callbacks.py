
from collections.abc import Generator
from importlib.util import find_spec
import json
import logging
from typing import Any, Protocol

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from app.core.config import settings
from app.integrations.contracts import NormalizedCallbackEvent
from app.integrations.topupnet import normalize_topupnet_callback, verify_topupnet_signature

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/callbacks", tags=["callbacks"])


# Port implemented by Person 3 (Payment Processing) to apply normalized callback results.
class PaymentCallbackCoordinator(Protocol):
    """Contract that Person 3 implements to coordinate async biller callbacks."""

    async def handle_biller_callback(self, event: NormalizedCallbackEvent) -> dict[str, Any]:
        """Process a verified, normalized biller callback idempotently."""


def _module_exists(dotted_name: str) -> bool:
    parts = dotted_name.split(".")
    for i in range(1, len(parts) + 1):
        if find_spec(".".join(parts[:i])) is None:
            return False
    return True


def get_callback_coordinator(request: Request) -> Generator[PaymentCallbackCoordinator | None, None, None]:
    """Resolve explicit app.state coordinator or auto-wire Person 3's PaymentService when present."""
    explicit = getattr(request.app.state, "callback_coordinator", None)
    if explicit is not None:
        yield explicit
        return

    if not (_module_exists("app.db.session") and _module_exists("app.modules.payments.router")):
        yield None
        return

    from app.db.session import get_db
    from app.modules.payments.router import get_payment_service

    db_provider = request.app.dependency_overrides.get(get_db, get_db)
    db_gen = db_provider()
    db = next(db_gen)
    try:
        yield get_payment_service(request=request, db=db)
    finally:
        try:
            next(db_gen)
        except StopIteration:
            pass


# Receive, authenticate, and normalize TopUpNet asynchronous callbacks.
@router.post("/topupnet", status_code=status.HTTP_200_OK)
async def topupnet_callback(
    request: Request,
    x_topupnet_signature: str | None = Header(default=None, alias="X-TopUpNet-Signature"),
    coordinator: PaymentCallbackCoordinator | None = Depends(get_callback_coordinator),
) -> dict[str, Any]:
    """Authenticate, normalize, and forward a TopUpNet callback to Payment Processing."""
    raw_body = await request.body()

    # Reject unauthenticated or invalidly signed callbacks before parsing business state.
    if not verify_topupnet_signature(raw_body, x_topupnet_signature, settings.topupnet_callback_secret):
        logger.warning("Rejected TopUpNet callback with missing or invalid HMAC signature")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing TopUpNet callback signature",
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Callback payload must be a JSON object")
        normalized_event = normalize_topupnet_callback(payload)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid TopUpNet callback payload: {exc}",
        ) from exc

    if coordinator is None:
        logger.error("TopUpNet callback received for %s but callback_coordinator is not wired", normalized_event.payment_reference)
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Payment callback coordinator (Person 3) is not configured",
        )

    try:
        result = await coordinator.handle_biller_callback(normalized_event)
    except Exception as exc:
        if type(exc).__name__ == "PaymentNotFoundError":
            logger.warning(
                "Unmatched TopUpNet callback for unknown payment reference %s",
                normalized_event.payment_reference,
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        raise
    return {
        "accepted": True,
        "payment_reference": normalized_event.payment_reference,
        "normalized_status": normalized_event.status.value,
        "result": result,
    }
