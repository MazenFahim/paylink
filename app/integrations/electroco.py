"""ElectroCo REST/JSON adapter supporting both API v1 (EGP) and v2 (piasters + HMAC)."""

import hashlib
import hmac
import json
from typing import Any

import httpx

from app.integrations.base import BillerAdapter
from app.integrations.contracts import (
    BillerPaymentRequest,
    BillerPaymentResponse,
    BillerStatus,
    BillerStatusResponse,
    BillerTimeoutError,
    BillerUnavailableError,
    BillerValidationError,
    BillInquiryRequest,
    BillInquiryResponse,
    NormalizedErrorCode,
    from_piasters,
    to_money,
    to_piasters,
)
from app.integrations.http_utils import require_input_field, send_http_request

# Map ElectroCo-specific error codes to canonical PayLink error codes.
ELECTROCO_ERROR_MAP: dict[str, NormalizedErrorCode] = {
    "INVALID_METER": NormalizedErrorCode.BILLER_INVALID_INPUT,
    "NO_BILL_DUE": NormalizedErrorCode.BILLER_NO_BILL_DUE,
    "OVERPAYMENT": NormalizedErrorCode.BILLER_OVERPAYMENT,
    "INSUFFICIENT_OR_INVALID_AMOUNT": NormalizedErrorCode.BILLER_REFUSED,
    "PAYMENT_REFUSED": NormalizedErrorCode.BILLER_REFUSED,
    "TX_NOT_FOUND": NormalizedErrorCode.BILLER_NOT_FOUND,
}
class ElectroCoAdapter(BillerAdapter):
    biller_code = "electroco"
    def __init__(
        self,
        *,
        base_url: str,
        api_version: str = "v2",
        signing_secret: str = "",
        timeout_seconds: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_version = api_version.lower()
        self.signing_secret = signing_secret
        self.timeout_seconds = timeout_seconds
        self.http_client = http_client

    # Sign serialized JSON payloads with HMAC-SHA256 when using ElectroCo API v2.
    def _build_headers(self, raw_body: bytes) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_version == "v2":
            signature = hmac.new(
                self.signing_secret.encode("utf-8"),
                raw_body,
                hashlib.sha256,
            ).hexdigest()
            headers["X-ElectroCo-Signature"] = signature
            headers["X-ElectroCo-Version"] = "2"
        return headers

    def _map_error_code(self, raw_code: str | None) -> NormalizedErrorCode:
        if not raw_code:
            return NormalizedErrorCode.BILLER_REFUSED
        return ELECTROCO_ERROR_MAP.get(raw_code.upper(), NormalizedErrorCode.BILLER_REFUSED)

    def _extract_meter_number(self, customer_inputs: dict[str, str]) -> str:
        try:
            return require_input_field(
                customer_inputs,
                ("meter_number", "meterNumber", "meter_id"),
                "meter_number",
            )
        except ValueError as exc:
            raise BillerValidationError(str(exc)) from exc

    async def _post_json(self, path: str, payload: dict[str, Any]) -> httpx.Response:
        raw_body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return await send_http_request(
            method="POST",
            url=f"{self.base_url}{path}",
            timeout_seconds=self.timeout_seconds,
            http_client=self.http_client,
            content=raw_body,
            headers=self._build_headers(raw_body),
        )

    async def _get(self, path: str) -> httpx.Response:
        headers = self._build_headers(b"")
        return await send_http_request(
            method="GET",
            url=f"{self.base_url}{path}",
            timeout_seconds=self.timeout_seconds,
            http_client=self.http_client,
            headers=headers,
        )

    # Query ElectroCo for the outstanding electricity bill for a meter number.
    async def inquire_bill(self, request: BillInquiryRequest) -> BillInquiryResponse:
        """Fetch and normalize a bill inquiry response from ElectroCo."""
        meter_number = self._extract_meter_number(request.customer_inputs)
        if self.api_version == "v2":
            payload = {"meter_id": meter_number, "service_code": request.service_code}
            path = "/v2/bills/inquiry"
        else:
            payload = {"meter_number": meter_number, "service": request.service_code}
            path = "/v1/inquiries"

        try:
            response = await self._post_json(path, payload)
        except httpx.TimeoutException as exc:
            raise BillerTimeoutError("ElectroCo inquiry timed out") from exc
        except httpx.HTTPError as exc:
            raise BillerUnavailableError(f"ElectroCo inquiry failed: {exc}") from exc

        if response.status_code >= 500:
            raise BillerUnavailableError(f"ElectroCo server error ({response.status_code})")

        data = self._safe_json(response)
        if response.status_code >= 400:
            raw_code = data.get("error_code") or data.get("code")
            mapped = self._map_error_code(raw_code)
            raise BillerValidationError(
                data.get("message") or data.get("detail") or "ElectroCo inquiry rejected",
                error_code=mapped,
                raw_code=raw_code,
            )

        # Normalize v1 (EGP pounds) vs v2 (piasters) into exact EGP Decimal.
        if self.api_version == "v2":
            bill_amount = from_piasters(data["amount_piasters"])
            biller_ref = data.get("bill_ref") or data.get("meter_id")
            customer_name = data.get("subscriber_name")
        else:
            bill_amount = to_money(str(data["bill_amount"]))
            biller_ref = data.get("biller_reference") or data.get("meter_number")
            customer_name = data.get("customer_name")

        if bill_amount <= 0:
            raise BillerValidationError(
                "No outstanding bill due for this meter",
                error_code=NormalizedErrorCode.BILLER_NO_BILL_DUE,
                raw_code="NO_BILL_DUE",
            )

        return BillInquiryResponse(
            biller_code=self.biller_code,
            service_code=request.service_code,
            biller_reference=biller_ref,
            bill_amount=bill_amount,
            due_date=data.get("due_date"),
            customer_name=customer_name,
            raw_status=str(data.get("status", "OK")),
            details={"api_version": self.api_version},
        )

    # Submit a payment request to ElectroCo and map timeout/server errors to UNKNOWN.
    async def submit_payment(self, request: BillerPaymentRequest) -> BillerPaymentResponse:
        """Submit an electricity payment to ElectroCo and return a normalized result."""
        meter_number = self._extract_meter_number(request.customer_inputs)
        if self.api_version == "v2":
            payload = {
                "tx_reference": request.payment_reference,
                "meter_id": meter_number,
                "amount_piasters": to_piasters(request.amount),
                "idempotency_key": request.idempotency_key,
            }
            path = "/v2/bills/pay"
        else:
            payload = {
                "payment_ref": request.payment_reference,
                "meter_number": meter_number,
                "amount_egp": str(to_money(request.amount)),
                "idempotency_key": request.idempotency_key,
            }
            path = "/v1/payments"

        try:
            response = await self._post_json(path, payload)
        except httpx.TimeoutException:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_TIMEOUT,
                error_message="ElectroCo request timed out; payment outcome is unknown",
            )
        except httpx.HTTPError as exc:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"ElectroCo transport error; outcome unknown: {exc}",
            )

        data = self._safe_json(response)
        if response.status_code >= 500:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"ElectroCo server error ({response.status_code})",
                raw_code=data.get("error_code"),
            )

        if response.status_code >= 400 or str(data.get("status", "")).lower() in {"failed", "refused", "rejected"}:
            raw_code = data.get("error_code") or data.get("code")
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.FAILED,
                error_code=self._map_error_code(raw_code),
                error_message=data.get("message") or "ElectroCo refused payment",
                raw_code=raw_code,
            )

        biller_tx_id = data.get("provider_tx_id") or data.get("biller_tx_id") or data.get("transaction_id")
        return BillerPaymentResponse(
            payment_reference=request.payment_reference,
            biller_code=self.biller_code,
            status=BillerStatus.CONFIRMED,
            biller_tx_id=biller_tx_id,
            raw_code=str(data.get("status", "PAID")),
        )

    # Look up the current status of an Unknown payment at ElectroCo.
    async def check_status(self, payment_reference: str) -> BillerStatusResponse:
        """Query ElectroCo for the status of a previously submitted payment reference."""
        path = f"/v2/bills/status/{payment_reference}" if self.api_version == "v2" else f"/v1/payments/{payment_reference}"
        try:
            response = await self._get(path)
        except httpx.TimeoutException:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_TIMEOUT,
                error_message="ElectroCo status lookup timed out",
            )
        except httpx.HTTPError as exc:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"ElectroCo status lookup failed: {exc}",
            )

        if response.status_code == 404:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.NOT_FOUND,
                error_code=NormalizedErrorCode.BILLER_NOT_FOUND,
                error_message="Payment reference not found at ElectroCo",
                raw_code="TX_NOT_FOUND",
            )

        if response.status_code >= 500:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"ElectroCo status lookup returned {response.status_code}",
            )

        data = self._safe_json(response)
        raw_status = str(data.get("status", "")).lower()
        biller_tx_id = data.get("provider_tx_id") or data.get("biller_tx_id")
        if raw_status in {"paid", "confirmed", "success", "completed"}:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.CONFIRMED,
                biller_tx_id=biller_tx_id,
                raw_code=raw_status,
            )
        if raw_status in {"failed", "refused", "rejected"}:
            raw_code = data.get("error_code")
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.FAILED,
                error_code=self._map_error_code(raw_code),
                error_message=data.get("message") or "ElectroCo confirmed payment failed",
                raw_code=raw_code,
            )
        if raw_status == "not_found":
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.NOT_FOUND,
                error_code=NormalizedErrorCode.BILLER_NOT_FOUND,
                error_message="Payment reference not found at ElectroCo",
                raw_code=raw_status,
            )
        return BillerStatusResponse(
            payment_reference=payment_reference,
            biller_code=self.biller_code,
            status=BillerStatus.UNKNOWN,
            error_message=data.get("message") or "Payment status still pending/unknown",
            raw_code=raw_status or None,
        )

    @staticmethod
    def _safe_json(response: httpx.Response) -> dict[str, Any]:
        try:
            parsed = response.json()
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
