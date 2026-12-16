"""Unit tests for BillerAdapter foundation, ElectroCo, AquaCo, TopUpNet, and Hard Case #8."""

import asyncio
import hashlib
import hmac
import json
from decimal import Decimal

import httpx
import pytest

from app.integrations import (
    BillerAdapter,
    BillerAdapterRegistry,
    BillerNotRegisteredError,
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
    create_default_biller_registry,
    from_piasters,
    to_money,
    to_piasters,
)
from app.integrations.aquaco import AquaCoAdapter
from app.integrations.electroco import ElectroCoAdapter
from app.integrations.topupnet import TopUpNetAdapter


def _make_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_money_helpers_reject_floats_and_round_half_up() -> None:
    assert to_money("350.005") == Decimal("350.01")
    assert to_piasters(Decimal("350.00")) == 35000
    assert from_piasters(35000) == Decimal("350.00")
    with pytest.raises(ValueError):
        to_money(350.0)  # type: ignore[arg-type]


def test_electroco_v2_signed_inquiry_payment_and_status_success() -> None:
    secret = "test-electroco-secret"
    captured_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content
        expected_sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        if request.url.path.endswith("/v2/bills/inquiry"):
            captured_headers["sig"] = request.headers.get("X-ElectroCo-Signature", "")
            assert captured_headers["sig"] == expected_sig
            return httpx.Response(
                200,
                json={"status": "OK", "bill_ref": "M-1001", "amount_piasters": 35000, "subscriber_name": "Sara"},
            )
        if request.url.path.endswith("/v2/bills/pay"):
            assert request.headers.get("X-ElectroCo-Signature") == expected_sig
            payload = json.loads(body.decode("utf-8"))
            assert payload["amount_piasters"] == 35000
            assert payload["meter_id"] == "M-1001"
            return httpx.Response(200, json={"status": "paid", "provider_tx_id": "EC2-TX-1"})
        if request.url.path.endswith("/v2/bills/status/PAY-1"):
            return httpx.Response(200, json={"status": "paid", "provider_tx_id": "EC2-TX-1"})
        return httpx.Response(404)

    async def run() -> None:
        async with _make_client(handler) as client:
            adapter = ElectroCoAdapter(
                base_url="http://electroco.local",
                api_version="v2",
                signing_secret=secret,
                http_client=client,
            )
            inq = await adapter.inquire_bill(
                BillInquiryRequest(biller_code="electroco", service_code="electricity", customer_inputs={"meter_number": "M-1001"})
            )
            assert inq.bill_amount == Decimal("350.00")
            assert inq.customer_name == "Sara"

            pay = await adapter.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-1",
                    payment_reference="PAY-1",
                    biller_code="electroco",
                    service_code="electricity",
                    amount=Decimal("350.00"),
                    customer_inputs={"meter_number": "M-1001"},
                    idempotency_key="idem-1",
                )
            )
            assert pay.status == BillerStatus.CONFIRMED
            assert pay.biller_tx_id == "EC2-TX-1"

            st = await adapter.check_status("PAY-1")
            assert st.status == BillerStatus.CONFIRMED

    asyncio.run(run())


def test_electroco_v1_and_refusal_responses() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v1/inquiries"):
            return httpx.Response(200, json={"status": "OK", "meter_number": "M-1001", "bill_amount": "0.00"})
        if request.url.path.endswith("/v1/payments"):
            return httpx.Response(400, json={"error_code": "PAYMENT_REFUSED", "message": "Account suspended"})
        if request.url.path.endswith("/v1/payments/PAY-404"):
            return httpx.Response(404, json={"status": "not_found"})
        return httpx.Response(500)

    async def run() -> None:
        async with _make_client(handler) as client:
            adapter = ElectroCoAdapter(base_url="http://electroco.local", api_version="v1", http_client=client)
            with pytest.raises(BillerValidationError) as exc_info:
                await adapter.inquire_bill(
                    BillInquiryRequest(biller_code="electroco", service_code="electricity", customer_inputs={"meter_number": "M-1001"})
                )
            assert exc_info.value.error_code == NormalizedErrorCode.BILLER_NO_BILL_DUE

            pay = await adapter.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-2",
                    payment_reference="PAY-2",
                    biller_code="electroco",
                    service_code="electricity",
                    amount=Decimal("100.00"),
                    customer_inputs={"meter_number": "M-1001"},
                    idempotency_key="idem-2",
                )
            )
            assert pay.status == BillerStatus.FAILED
            assert pay.error_code == NormalizedErrorCode.BILLER_REFUSED

            st = await adapter.check_status("PAY-404")
            assert st.status == BillerStatus.NOT_FOUND
            assert st.error_code == NormalizedErrorCode.BILLER_NOT_FOUND

    asyncio.run(run())


def test_electroco_timeout_and_5xx_return_unknown_on_payment_and_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v2/bills/inquiry"):
            raise httpx.ReadTimeout("timed out", request=request)
        if request.url.path.endswith("/v2/bills/pay"):
            raise httpx.ReadTimeout("timed out", request=request)
        if request.url.path.endswith("/v2/bills/status/PAY-UNK"):
            return httpx.Response(503, json={"message": "busy"})
        return httpx.Response(404)

    async def run() -> None:
        async with _make_client(handler) as client:
            adapter = ElectroCoAdapter(
                base_url="http://electroco.local",
                api_version="v2",
                signing_secret="s",
                timeout_seconds=10.0,
                http_client=client,
            )
            with pytest.raises(BillerTimeoutError):
                await adapter.inquire_bill(
                    BillInquiryRequest(biller_code="electroco", service_code="electricity", customer_inputs={"meter_number": "M-1001"})
                )

            pay = await adapter.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-3",
                    payment_reference="PAY-UNK",
                    biller_code="electroco",
                    service_code="electricity",
                    amount=Decimal("350.00"),
                    customer_inputs={"meter_number": "M-1001"},
                    idempotency_key="idem-3",
                )
            )
            assert pay.status == BillerStatus.UNKNOWN
            assert pay.error_code == NormalizedErrorCode.BILLER_TIMEOUT

            st = await adapter.check_status("PAY-UNK")
            assert st.status == BillerStatus.UNKNOWN
            assert st.error_code == NormalizedErrorCode.BILLER_UNAVAILABLE

    asyncio.run(run())


def test_aquaco_soap_xml_success_overpayment_and_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body_text = request.content.decode("utf-8")
        if request.url.path.endswith("/soap/inquiry"):
            if "A-DOWN" in body_text:
                raise httpx.ConnectError("refused", request=request)
            return httpx.Response(
                200,
                content=(
                    "<Envelope><Body><WaterBillInquiryResponse>"
                    "<ResultCode>OK</ResultCode><AccountRef>A-1001</AccountRef>"
                    "<WaterAmount>200.00</WaterAmount><SubscriberName>Sara</SubscriberName>"
                    "</WaterBillInquiryResponse></Body></Envelope>"
                ),
            )
        if request.url.path.endswith("/soap/payment"):
            if "200.01" in body_text:
                return httpx.Response(
                    200,
                    content=(
                        "<Envelope><Body><WaterBillPaymentResponse>"
                        "<ResultCode>ERROR</ResultCode><ErrorCode>ERR_OVERPAYMENT</ErrorCode>"
                        "<ErrorDesc>Exceeds due</ErrorDesc>"
                        "</WaterBillPaymentResponse></Body></Envelope>"
                    ),
                )
            if "A-TIMEOUT" in body_text:
                raise httpx.ReadTimeout("slow water server", request=request)
            return httpx.Response(
                200,
                content=(
                    "<Envelope><Body><WaterBillPaymentResponse>"
                    "<ResultCode>PAID</ResultCode><AquaCoTxId>AQ-99</AquaCoTxId>"
                    "</WaterBillPaymentResponse></Body></Envelope>"
                ),
            )
        if request.url.path.endswith("/soap/status"):
            return httpx.Response(
                200,
                content=(
                    "<Envelope><Body><WaterBillStatusResponse>"
                    "<ResultCode>NOT_FOUND</ResultCode><ErrorCode>ERR_TXN_NOT_FOUND</ErrorCode>"
                    "</WaterBillStatusResponse></Body></Envelope>"
                ),
            )
        return httpx.Response(404)

    async def run() -> None:
        async with _make_client(handler) as client:
            adapter = AquaCoAdapter(base_url="http://aquaco.local", http_client=client)
            inq = await adapter.inquire_bill(
                BillInquiryRequest(biller_code="aquaco", service_code="water", customer_inputs={"account_number": "A-1001"})
            )
            assert inq.bill_amount == Decimal("200.00")

            with pytest.raises(BillerUnavailableError):
                await adapter.inquire_bill(
                    BillInquiryRequest(biller_code="aquaco", service_code="water", customer_inputs={"account_number": "A-DOWN"})
                )

            ok = await adapter.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-4",
                    payment_reference="PAY-AQ-1",
                    biller_code="aquaco",
                    service_code="water",
                    amount=Decimal("200.00"),
                    customer_inputs={"account_number": "A-1001"},
                    idempotency_key="idem-4",
                )
            )
            assert ok.status == BillerStatus.CONFIRMED
            assert ok.biller_tx_id == "AQ-99"

            overpay = await adapter.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-5",
                    payment_reference="PAY-AQ-2",
                    biller_code="aquaco",
                    service_code="water",
                    amount=Decimal("200.01"),
                    customer_inputs={"account_number": "A-1001"},
                    idempotency_key="idem-5",
                )
            )
            assert overpay.status == BillerStatus.FAILED
            assert overpay.error_code == NormalizedErrorCode.BILLER_OVERPAYMENT
            assert overpay.raw_code == "ERR_OVERPAYMENT"

            timeout_pay = await adapter.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-6",
                    payment_reference="PAY-AQ-3",
                    biller_code="aquaco",
                    service_code="water",
                    amount=Decimal("200.00"),
                    customer_inputs={"account_number": "A-TIMEOUT"},
                    idempotency_key="idem-6",
                )
            )
            assert timeout_pay.status == BillerStatus.UNKNOWN
            assert timeout_pay.error_code == NormalizedErrorCode.BILLER_TIMEOUT

            st = await adapter.check_status("PAY-AQ-3")
            assert st.status == BillerStatus.NOT_FOUND

    asyncio.run(run())


def test_topupnet_async_pending_failure_and_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/topups"):
            payload = json.loads(request.content.decode("utf-8"))
            if payload["phone_number"] == "01000000000":
                return httpx.Response(400, json={"error_code": "INVALID_MSISDN", "message": "Invalid phone"})
            if payload["phone_number"] == "01099999999":
                raise httpx.ReadTimeout("timeout", request=request)
            return httpx.Response(202, json={"status": "accepted", "provider_tx_id": "TU-1"})
        if request.url.path.endswith("/topups/PAY-TU-1"):
            return httpx.Response(200, json={"status": "success", "provider_tx_id": "TU-1"})
        return httpx.Response(404)

    async def run() -> None:
        async with _make_client(handler) as client:
            adapter = TopUpNetAdapter(
                base_url="http://topupnet.local",
                callback_url="http://api.local/callbacks/topupnet",
                http_client=client,
            )
            inq = await adapter.inquire_bill(
                BillInquiryRequest(
                    biller_code="topupnet",
                    service_code="mobile_topup",
                    customer_inputs={"phone_number": "01012345678", "amount": "100.00"},
                )
            )
            assert inq.bill_amount == Decimal("100.00")

            pending = await adapter.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-7",
                    payment_reference="PAY-TU-1",
                    biller_code="topupnet",
                    service_code="mobile_topup",
                    amount=Decimal("100.00"),
                    customer_inputs={"phone_number": "01012345678"},
                    idempotency_key="idem-7",
                )
            )
            assert pending.status == BillerStatus.PENDING
            assert pending.is_async is True

            refused = await adapter.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-8",
                    payment_reference="PAY-TU-2",
                    biller_code="topupnet",
                    service_code="mobile_topup",
                    amount=Decimal("100.00"),
                    customer_inputs={"phone_number": "01000000000"},
                    idempotency_key="idem-8",
                )
            )
            assert refused.status == BillerStatus.FAILED

            timed_out = await adapter.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-9",
                    payment_reference="PAY-TU-3",
                    biller_code="topupnet",
                    service_code="mobile_topup",
                    amount=Decimal("100.00"),
                    customer_inputs={"phone_number": "01099999999"},
                    idempotency_key="idem-9",
                )
            )
            assert timed_out.status == BillerStatus.UNKNOWN

            st = await adapter.check_status("PAY-TU-1")
            assert st.status == BillerStatus.CONFIRMED

    asyncio.run(run())


def test_add_new_biller_without_modifying_other_modules_hard_case_8() -> None:
    """Hard Case #8: Registering a new GasCoAdapter works seamlessly through BillerAdapterRegistry."""

    class GasCoAdapter(BillerAdapter):
        biller_code = "gasco"

        async def inquire_bill(self, request: BillInquiryRequest) -> BillInquiryResponse:
            return BillInquiryResponse(
                biller_code=self.biller_code,
                service_code=request.service_code,
                biller_reference=request.customer_inputs["subscription_id"],
                bill_amount=Decimal("120.00"),
            )

        async def submit_payment(self, request: BillerPaymentRequest) -> BillerPaymentResponse:
            return BillerPaymentResponse(
                payment_reference=request.payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.CONFIRMED,
                biller_tx_id="GAS-101",
            )

        async def check_status(self, payment_reference: str) -> BillerStatusResponse:
            return BillerStatusResponse(
                payment_reference=payment_reference,
                biller_code=self.biller_code,
                status=BillerStatus.CONFIRMED,
                biller_tx_id="GAS-101",
            )

    registry: BillerAdapterRegistry = create_default_biller_registry()
    assert registry.list_registered() == ["aquaco", "electroco", "topupnet"]

    registry.register(GasCoAdapter())
    assert registry.has("gasco")
    assert registry.list_registered() == ["aquaco", "electroco", "gasco", "topupnet"]

    with pytest.raises(BillerNotRegisteredError):
        registry.get("unknown_biller")

    async def run() -> None:
        adapter = registry.get("gasco")
        inq = await adapter.inquire_bill(
            BillInquiryRequest(biller_code="gasco", service_code="gas", customer_inputs={"subscription_id": "G-77"})
        )
        assert inq.bill_amount == Decimal("120.00")

        pay = await adapter.submit_payment(
            BillerPaymentRequest(
                payment_id="p-gas",
                payment_reference="PAY-GAS-1",
                biller_code="gasco",
                service_code="gas",
                amount=Decimal("120.00"),
                customer_inputs={"subscription_id": "G-77"},
                idempotency_key="idem-gas-1",
            )
        )
        assert pay.status == BillerStatus.CONFIRMED
        assert pay.biller_tx_id == "GAS-101"

    asyncio.run(run())
