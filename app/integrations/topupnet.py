"""TopUpNet asynchronous REST/JSON adapter and signed callback normalizer."""

import hashlib
import hmac
from typing import Any

import httpx

from app.integrations.base import BillerAdapter
from app.integrations.contracts import (
    BillerPaymentRequest,
    BillerPaymentResponse,
    BillerStatus,
    BillerStatusResponse,
    BillerValidationError,
    BillInquiryRequest,
    BillInquiryResponse,
    NormalizedCallbackEvent,
    NormalizedErrorCode,
    to_money,
)
from app.integrations.http_utils import require_input_field, send_http_request


# Verify the X-TopUpNet-Signature HMAC-SHA256 header using constant-time comparison.
def verify_topupnet_signature(raw_body: bytes, signature: str | None, secret: str) -> bool:
    """Validate TopUpNet's HMAC-SHA256 webhook signature header."""
    if not signature or not secret:
        return False
    cleaned = signature.strip()
    if cleaned.startswith("sha256="):
        cleaned = cleaned[len("sha256="):]
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.lower(), cleaned.lower())


# Normalize TopUpNet webhook payload into PayLink's canonical callback DTO.
def normalize_topupnet_callback(payload: dict[str, Any]) -> NormalizedCallbackEvent:
    """Convert a raw TopUpNet JSON callback payload into a NormalizedCallbackEvent."""
    payment_reference = str(payload.get("payment_reference") or payload.get("reference") or "").strip()
    if not payment_reference:
        raise ValueError("Missing payment_reference in TopUpNet callback payload")

    raw_status = str(payload.get("status") or "").strip().lower()
    if raw_status in {"success", "completed", "paid", "confirmed"}:
        status = BillerStatus.CONFIRMED
        error_code = None
        error_message = None
    elif raw_status in {"failed", "refused", "rejected", "error"}:
        status = BillerStatus.FAILED
        error_code = NormalizedErrorCode.BILLER_REFUSED
        error_message = str(payload.get("reason") or payload.get("message") or "TopUpNet top-up failed")
    else:
        raise ValueError(f"Unsupported TopUpNet callback status: {raw_status!r}")

    return NormalizedCallbackEvent(
        biller_code="topupnet",
        payment_reference=payment_reference,
        status=status,
        biller_tx_id=payload.get("provider_tx_id") or payload.get("tx_id"),
        error_code=error_code,
        error_message=error_message,
        callback_id=payload.get("callback_id"),
    )


class TopUpNetAdapter(BillerAdapter):
    """Adapter for TopUpNet asynchronous mobile top-up REST API."""

    biller_code = "topupnet"

    def __init__(
        self,
        *,
        base_url: str,
        callback_url: str,
        timeout_seconds: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.callback_url = callback_url
        self.timeout_seconds = timeout_seconds
        self.http_client = http_client

    def _extract_phone_number(self, customer_inputs: dict[str, str]) -> str:
        try:
            return require_input_field(
                customer_inputs,
                ("phone_number", "mobile_number", "msisdn"),
                "phone_number",
            )
        except ValueError as exc:
            raise BillerValidationError(str(exc)) from exc

    # TopUpNet supports customer-selected top-up amounts; validate phone and requested amount if provided.
    async def inquire_bill(self, request: BillInquiryRequest) -> BillInquiryResponse:
        """Validate TopUpNet phone input and return the requested top-up amount."""
        phone_number = self._extract_phone_number(request.customer_inputs)
        raw_amount = request.customer_inputs.get("amount") or request.customer_inputs.get("topup_amount") or "0.00"
        amount = to_money(raw_amount)
        return BillInquiryResponse(
            biller_code=self.biller_code,
            service_code=request.service_code,
            biller_reference=phone_number,
            bill_amount=amount,
            raw_status="READY",
            details={"async_callback": True},
        )

    # Submit an async mobile top-up; "accepted" maps to PENDING while awaiting callback.
    async def submit_payment(self, request: BillerPaymentRequest) -> BillerPaymentResponse:
        """Submit an async mobile top-up to TopUpNet and return PENDING when accepted."""
        phone_number = self._extract_phone_number(request.customer_inputs)
        payload = {
            "payment_reference": request.payment_reference,
            "phone_number": phone_number,
            "amount": str(to_money(request.amount)),
            "callback_url": self.callback_url,
            "idempotency_key": request.idempotency_key,
        }
        try:
            response = await send_http_request(
                method="POST",
                url=f"{self.base_url}/topups",
                timeout_seconds=self.timeout_seconds,
                http_client=self.http_client,
                json=payload,
            )
        except httpx.TimeoutException:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_TIMEOUT,
                error_message="TopUpNet initial request timed out",
                is_async=True,
            )
        except httpx.HTTPError as exc:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"TopUpNet transport error: {exc}",
                is_async=True,
            )

        data = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
        if response.status_code >= 500:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"TopUpNet server error ({response.status_code})",
                is_async=True,
            )
        if response.status_code >= 400:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.FAILED,
                error_code=NormalizedErrorCode.BILLER_REFUSED,
                error_message=data.get("message") or "TopUpNet rejected top-up request",
                raw_code=data.get("error_code"),
                is_async=True,
            )

        raw_status = str(data.get("status", "accepted")).lower()
        if raw_status in {"accepted", "pending", "processing"}:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.PENDING,
                biller_tx_id=data.get("provider_tx_id"),
                raw_code=raw_status,
                is_async=True,
            )
        if raw_status in {"success", "confirmed", "completed"}:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.CONFIRMED,
                biller_tx_id=data.get("provider_tx_id"),
                raw_code=raw_status,
                is_async=True,
            )
        return BillerPaymentResponse(
            payment_reference=request.payment_reference,
            biller_code=self.biller_code,
            status=BillerStatus.FAILED,
            error_code=NormalizedErrorCode.BILLER_REFUSED,
            error_message=data.get("message") or "TopUpNet refused top-up",
            raw_code=raw_status,
            is_async=True,
        )

    # Check status at TopUpNet if no callback arrived within the wait window.
    async def check_status(self, payment_reference: str) -> BillerStatusResponse:
        """Query TopUpNet for the status of a pending/unknown top-up."""
        try:
            response = await send_http_request(
                method="GET",
                url=f"{self.base_url}/topups/{payment_reference}",
                timeout_seconds=self.timeout_seconds,
                http_client=self.http_client,
            )
        except httpx.TimeoutException:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_TIMEOUT,
                error_message="TopUpNet status lookup timed out",
            )
        except httpx.HTTPError as exc:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"TopUpNet status lookup failed: {exc}",
            )

        if response.status_code == 404:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.NOT_FOUND,
                error_code=NormalizedErrorCode.BILLER_NOT_FOUND,
                error_message="TopUpNet payment reference not found",
            )
        if response.status_code >= 500:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"TopUpNet server error ({response.status_code})",
            )

        data = response.json()
        raw_status = str(data.get("status", "")).lower()
        if raw_status in {"success", "completed", "confirmed"}:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.CONFIRMED,
                biller_tx_id=data.get("provider_tx_id"),
                raw_code=raw_status,
            )
        if raw_status in {"failed", "refused", "rejected"}:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.FAILED,
                error_code=NormalizedErrorCode.BILLER_REFUSED,
                error_message=data.get("reason") or "TopUpNet top-up failed",
                raw_code=raw_status,
            )
        return BillerStatusResponse(
            payment_reference=payment_reference,
            biller_code=self.biller_code,
            status=BillerStatus.PENDING if raw_status in {"accepted", "pending"} else BillerStatus.UNKNOWN,
            raw_code=raw_status or None,
        )
