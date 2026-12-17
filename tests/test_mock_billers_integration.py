"""Integration tests wiring Person 4 adapters against local mock_billers FastAPI app."""

import asyncio
from decimal import Decimal

import httpx

from app.core.config import Settings
from app.integrations import (
    BillerPaymentRequest,
    BillerStatus,
    BillInquiryRequest,
    create_default_biller_registry,
)
from app.main import create_app
from mock_billers.main import app as mock_billers_app


def test_app_initializes_biller_registry_and_notification_bus() -> None:
    app = create_app()
    assert app.state.biller_registry.list_registered() == ["aquaco", "electroco", "topupnet"]
    assert app.state.notification_service is not None
    assert app.state.event_bus is not None


def test_adapters_integrate_with_mock_billers_asgi_server() -> None:
    cfg = Settings(
        electroco_base_url="http://mock-billers/electroco",
        electroco_api_version="v2",
        aquaco_base_url="http://mock-billers/aquaco",
        topupnet_base_url="http://mock-billers/topupnet",
        topupnet_callback_url="",
    )

    async def run() -> None:
        transport = httpx.ASGITransport(app=mock_billers_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://mock-billers") as client:
            registry = create_default_biller_registry(cfg, http_client=client)

            # ElectroCo v2 end-to-end against mock server
            electroco = registry.get("electroco")
            ec_inq = await electroco.inquire_bill(
                BillInquiryRequest(biller_code="electroco", service_code="electricity", customer_inputs={"meter_number": "M-1001"})
            )
            assert ec_inq.bill_amount == Decimal("350.00")

            ec_pay = await electroco.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-ec",
                    payment_reference="PAY-MOCK-EC-1",
                    biller_code="electroco",
                    service_code="electricity",
                    amount=ec_inq.bill_amount,
                    customer_inputs={"meter_number": "M-1001"},
                    idempotency_key="idem-ec-1",
                )
            )
            assert ec_pay.status == BillerStatus.CONFIRMED

            # AquaCo XML end-to-end against mock server
            aquaco = registry.get("aquaco")
            aq_inq = await aquaco.inquire_bill(
                BillInquiryRequest(biller_code="aquaco", service_code="water", customer_inputs={"account_number": "A-1001"})
            )
            assert aq_inq.bill_amount == Decimal("200.00")

            aq_over = await aquaco.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-aq",
                    payment_reference="PAY-MOCK-AQ-1",
                    biller_code="aquaco",
                    service_code="water",
                    amount=Decimal("250.00"),
                    customer_inputs={"account_number": "A-1001"},
                    idempotency_key="idem-aq-1",
                )
            )
            assert aq_over.status == BillerStatus.FAILED

            # TopUpNet async acceptance against mock server
            topupnet = registry.get("topupnet")
            tu_pay = await topupnet.submit_payment(
                BillerPaymentRequest(
                    payment_id="p-tu",
                    payment_reference="PAY-MOCK-TU-1",
                    biller_code="topupnet",
                    service_code="mobile_topup",
                    amount=Decimal("100.00"),
                    customer_inputs={"phone_number": "01012345678"},
                    idempotency_key="idem-tu-1",
                )
            )
            assert tu_pay.status == BillerStatus.PENDING
            assert tu_pay.is_async is True

    asyncio.run(run())
