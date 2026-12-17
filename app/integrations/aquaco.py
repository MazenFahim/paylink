"""AquaCo SOAP-style XML over HTTP adapter with field and error code normalization."""

import xml.etree.ElementTree as ET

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
    to_money,
)
from app.integrations.http_utils import require_input_field, send_http_request

# Map AquaCo XML error codes to PayLink canonical failure reasons.
AQUACO_ERROR_MAP: dict[str, NormalizedErrorCode] = {
    "ERR_OVERPAYMENT": NormalizedErrorCode.BILLER_OVERPAYMENT,
    "ERR_INVALID_ACCOUNT": NormalizedErrorCode.BILLER_INVALID_INPUT,
    "ERR_INVALID_METER": NormalizedErrorCode.BILLER_INVALID_INPUT,
    "ERR_NO_BILL_DUE": NormalizedErrorCode.BILLER_NO_BILL_DUE,
    "ERR_TXN_NOT_FOUND": NormalizedErrorCode.BILLER_NOT_FOUND,
    "ERR_PAYMENT_REFUSED": NormalizedErrorCode.BILLER_REFUSED,
}

AQUACO_ERROR_MESSAGES: dict[str, str] = {
    "ERR_OVERPAYMENT": "Payment amount exceeds the AquaCo water bill amount",
    "ERR_INVALID_ACCOUNT": "Invalid AquaCo water account or meter reference",
    "ERR_INVALID_METER": "Invalid AquaCo water meter reference",
    "ERR_NO_BILL_DUE": "No outstanding AquaCo water bill due",
    "ERR_TXN_NOT_FOUND": "AquaCo transaction reference was not found",
}


class AquaCoAdapter(BillerAdapter):
    """Adapter for AquaCo water billing using SOAP-style XML over HTTP."""

    biller_code = "aquaco"

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.http_client = http_client

    # Build a safe SOAP-style XML envelope using ElementTree so user inputs are XML-escaped.
    @staticmethod
    def _build_envelope(operation: str, fields: dict[str, str]) -> bytes:
        envelope = ET.Element("Envelope")
        body = ET.SubElement(envelope, "Body")
        op_el = ET.SubElement(body, operation)
        for tag, value in fields.items():
            child = ET.SubElement(op_el, tag)
            child.text = value
        return ET.tostring(envelope, encoding="utf-8", xml_declaration=True)

    # Parse SOAP-style XML responses into a flat tag->text dictionary.
    @staticmethod
    def _parse_xml_fields(raw_xml: str) -> dict[str, str]:
        root = ET.fromstring(raw_xml)
        fields: dict[str, str] = {}
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if elem.text is not None and elem.text.strip():
                fields[tag] = elem.text.strip()
        return fields

    @staticmethod
    def _map_error(raw_code: str | None, fallback_message: str | None) -> tuple[NormalizedErrorCode, str]:
        code_key = (raw_code or "").strip().upper()
        mapped = AQUACO_ERROR_MAP.get(code_key, NormalizedErrorCode.BILLER_REFUSED)
        message = fallback_message or AQUACO_ERROR_MESSAGES.get(code_key) or "AquaCo rejected the request"
        return mapped, message

    def _extract_account_ref(self, customer_inputs: dict[str, str]) -> str:
        try:
            return require_input_field(
                customer_inputs,
                ("account_number", "meter_number", "subscription_id"),
                "account_number / meter_number",
            )
        except ValueError as exc:
            raise BillerValidationError(str(exc)) from exc

    async def _post_xml(self, path: str, xml_payload: bytes) -> httpx.Response:
        return await send_http_request(
            method="POST",
            url=f"{self.base_url}{path}",
            timeout_seconds=self.timeout_seconds,
            http_client=self.http_client,
            content=xml_payload,
            headers={"Content-Type": "application/xml"},
        )

    # Query AquaCo for the customer's water bill using SOAP-style XML.
    async def inquire_bill(self, request: BillInquiryRequest) -> BillInquiryResponse:
        """Query AquaCo for a water bill and normalize the XML response."""
        account_ref = self._extract_account_ref(request.customer_inputs)
        xml_payload = self._build_envelope(
            "WaterBillInquiryRequest",
            {"AccountRef": account_ref, "ServiceCode": request.service_code},
        )
        try:
            response = await self._post_xml("/soap/inquiry", xml_payload)
        except httpx.TimeoutException as exc:
            raise BillerTimeoutError("AquaCo inquiry timed out") from exc
        except httpx.HTTPError as exc:
            raise BillerUnavailableError(f"AquaCo inquiry failed: {exc}") from exc

        if response.status_code >= 500:
            raise BillerUnavailableError(f"AquaCo server error ({response.status_code})")

        try:
            fields = self._parse_xml_fields(response.text)
        except ET.ParseError as exc:
            raise BillerValidationError(
                "Malformed XML response from AquaCo",
                error_code=NormalizedErrorCode.BILLER_PROTOCOL_ERROR,
            ) from exc

        result_code = fields.get("ResultCode", "").upper()
        if response.status_code >= 400 or result_code in {"ERROR", "FAILED", "REFUSED"}:
            raw_code = fields.get("ErrorCode")
            mapped, msg = self._map_error(raw_code, fields.get("ErrorDesc"))
            raise BillerValidationError(msg, error_code=mapped, raw_code=raw_code)

        raw_amount = fields.get("WaterAmount") or fields.get("AmountDue")
        if raw_amount is None:
            raise BillerValidationError(
                "AquaCo response missing WaterAmount field",
                error_code=NormalizedErrorCode.BILLER_PROTOCOL_ERROR,
            )
        bill_amount = to_money(raw_amount)
        if bill_amount <= 0:
            raise BillerValidationError(
                "No outstanding AquaCo bill due",
                error_code=NormalizedErrorCode.BILLER_NO_BILL_DUE,
                raw_code="ERR_NO_BILL_DUE",
            )

        return BillInquiryResponse(
            biller_code=self.biller_code,
            service_code=request.service_code,
            biller_reference=fields.get("AccountRef", account_ref),
            bill_amount=bill_amount,
            due_date=fields.get("DueDate"),
            customer_name=fields.get("SubscriberName"),
            raw_status=result_code or "OK",
            details={"protocol": "soap-xml"},
        )

    # Submit a water bill payment to AquaCo and translate XML faults to canonical reasons.
    async def submit_payment(self, request: BillerPaymentRequest) -> BillerPaymentResponse:
        """Submit a payment to AquaCo and normalize success, refusal, or timeout."""
        account_ref = self._extract_account_ref(request.customer_inputs)
        xml_payload = self._build_envelope(
            "WaterBillPaymentRequest",
            {
                "TxnRef": request.payment_reference,
                "AccountRef": account_ref,
                "WaterAmount": str(to_money(request.amount)),
                "IdempotencyKey": request.idempotency_key,
            },
        )
        try:
            response = await self._post_xml("/soap/payment", xml_payload)
        except httpx.TimeoutException:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_TIMEOUT,
                error_message="AquaCo request timed out; payment outcome is unknown",
            )
        except httpx.HTTPError as exc:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"AquaCo transport error; outcome unknown: {exc}",
            )

        if response.status_code >= 500:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"AquaCo server error ({response.status_code})",
            )

        try:
            fields = self._parse_xml_fields(response.text)
        except ET.ParseError:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_PROTOCOL_ERROR,
                error_message="Malformed XML response from AquaCo; outcome unknown",
            )

        result_code = fields.get("ResultCode", "").upper()
        if response.status_code >= 400 or result_code in {"ERROR", "FAILED", "REFUSED"}:
            raw_code = fields.get("ErrorCode")
            mapped, msg = self._map_error(raw_code, fields.get("ErrorDesc"))
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.FAILED,
                error_code=mapped,
                error_message=msg,
                raw_code=raw_code,
            )

        return BillerPaymentResponse(
            payment_reference=request.payment_reference,
            biller_code=self.biller_code,
            status=BillerStatus.CONFIRMED,
            biller_tx_id=fields.get("AquaCoTxId"),
            raw_code=result_code or "PAID",
        )

    # Check payment status at AquaCo for Unknown retry attempts.
    async def check_status(self, payment_reference: str) -> BillerStatusResponse:
        """Query AquaCo via XML for the status of a previous payment reference."""
        xml_payload = self._build_envelope("WaterBillStatusRequest", {"TxnRef": payment_reference})
        try:
            response = await self._post_xml("/soap/status", xml_payload)
        except httpx.TimeoutException:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_TIMEOUT,
                error_message="AquaCo status lookup timed out",
            )
        except httpx.HTTPError as exc:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"AquaCo status lookup failed: {exc}",
            )

        if response.status_code == 404:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.NOT_FOUND,
                error_code=NormalizedErrorCode.BILLER_NOT_FOUND,
                error_message="Payment reference not found at AquaCo",
                raw_code="ERR_TXN_NOT_FOUND",
            )

        if response.status_code >= 500:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_UNAVAILABLE,
                error_message=f"AquaCo status lookup returned {response.status_code}",
            )

        try:
            fields = self._parse_xml_fields(response.text)
        except ET.ParseError:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.UNKNOWN,
                error_code=NormalizedErrorCode.BILLER_PROTOCOL_ERROR,
                error_message="Malformed XML response from AquaCo",
            )

        result_code = fields.get("ResultCode", "").upper()
        if result_code in {"PAID", "CONFIRMED", "SUCCESS"}:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.CONFIRMED,
                biller_tx_id=fields.get("AquaCoTxId"),
                raw_code=result_code,
            )
        if result_code in {"NOT_FOUND"} or fields.get("ErrorCode") == "ERR_TXN_NOT_FOUND":
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.NOT_FOUND,
                error_code=NormalizedErrorCode.BILLER_NOT_FOUND,
                error_message="Payment reference not found at AquaCo",
                raw_code=fields.get("ErrorCode") or result_code,
            )
        if result_code in {"FAILED", "REFUSED", "ERROR"}:
            raw_code = fields.get("ErrorCode")
            mapped, msg = self._map_error(raw_code, fields.get("ErrorDesc"))
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.FAILED,
                error_code=mapped,
                error_message=msg,
                raw_code=raw_code,
            )
        return BillerStatusResponse(
            payment_reference=payment_reference,
            biller_code=self.biller_code,
            status=BillerStatus.UNKNOWN,
            error_message=fields.get("ErrorDesc") or "AquaCo payment status still pending",
            raw_code=result_code or None,
        )
