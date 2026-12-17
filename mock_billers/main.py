"""FastAPI mock servers for ElectroCo (v1/v2), AquaCo (SOAP/XML), and TopUpNet (async)."""

import asyncio
import hashlib
import hmac
import json
import os
import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, Request, Response, status
from fastapi.responses import JSONResponse

app = FastAPI(title="PayLink Mock Billers", version="1.0.0")

ELECTROCO_SIGNING_SECRET = os.getenv("ELECTROCO_SIGNING_SECRET", "dev-electroco-secret")
TOPUPNET_CALLBACK_SECRET = os.getenv("TOPUPNET_CALLBACK_SECRET", "dev-topupnet-callback-secret")

# In-memory state for mock biller lookup and fault simulation.
MOCK_BILLS: dict[str, Decimal] = {
    "M-1001": Decimal("350.00"),
    "A-1001": Decimal("200.00"),
}
PAYMENT_RECORDS: dict[str, dict[str, Any]] = {}


def _verify_electroco_sig(raw_body: bytes, signature: str | None) -> bool:
    if not signature:
        return False
    expected = hmac.new(
        ELECTROCO_SIGNING_SECRET.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected.lower(), signature.strip().lower())


def _build_xml(root_tag: str, fields: dict[str, str]) -> Response:
    envelope = ET.Element("Envelope")
    body = ET.SubElement(envelope, "Body")
    op = ET.SubElement(body, root_tag)
    for tag, value in fields.items():
        el = ET.SubElement(op, tag)
        el.text = value
    xml_bytes = ET.tostring(envelope, encoding="utf-8", xml_declaration=True)
    return Response(content=xml_bytes, media_type="application/xml")


@app.get("/health")
def health() -> dict[str, str]:
    """Health check endpoint for Docker Compose."""
    return {"status": "ok", "service": "mock-billers"}


# --- ElectroCo v2 (piasters + HMAC-SHA256) and v1 (EGP) ---
@app.post("/electroco/v2/bills/inquiry")
async def electroco_v2_inquiry(
    request: Request,
    x_electroco_signature: str | None = Header(default=None, alias="X-ElectroCo-Signature"),
) -> JSONResponse:
    """Handle ElectroCo v2 signed bill inquiry returning piasters."""
    raw_body = await request.body()
    if not _verify_electroco_sig(raw_body, x_electroco_signature):
        return JSONResponse(status_code=401, content={"error_code": "INVALID_SIGNATURE", "message": "Invalid signature"})

    data = json.loads(raw_body.decode("utf-8"))
    meter_id = str(data.get("meter_id", ""))
    if meter_id == "M-TIMEOUT":
        await asyncio.sleep(12)
    if meter_id == "M-INVALID":
        return JSONResponse(status_code=404, content={"error_code": "INVALID_METER", "message": "Meter not found"})

    amount_egp = MOCK_BILLS.get(meter_id, Decimal("350.00"))
    return JSONResponse(
        content={
            "status": "OK",
            "bill_ref": meter_id,
            "amount_piasters": int(amount_egp * 100),
            "subscriber_name": "Sara Ahmed",
        }
    )


@app.post("/electroco/v2/bills/pay")
async def electroco_v2_pay(
    request: Request,
    x_electroco_signature: str | None = Header(default=None, alias="X-ElectroCo-Signature"),
) -> JSONResponse:
    """Handle ElectroCo v2 signed payment in piasters."""
    raw_body = await request.body()
    if not _verify_electroco_sig(raw_body, x_electroco_signature):
        return JSONResponse(status_code=401, content={"error_code": "INVALID_SIGNATURE", "message": "Invalid signature"})

    data = json.loads(raw_body.decode("utf-8"))
    meter_id = str(data.get("meter_id", ""))
    tx_ref = str(data.get("tx_reference", ""))
    if meter_id == "M-TIMEOUT":
        await asyncio.sleep(12)
    if meter_id == "M-FAIL":
        PAYMENT_RECORDS[tx_ref] = {"status": "failed", "error_code": "PAYMENT_REFUSED", "message": "ElectroCo refused"}
        return JSONResponse(status_code=400, content=PAYMENT_RECORDS[tx_ref])

    tx_id = f"EC2-{tx_ref}"
    PAYMENT_RECORDS[tx_ref] = {"status": "paid", "provider_tx_id": tx_id}
    return JSONResponse(content=PAYMENT_RECORDS[tx_ref])


@app.get("/electroco/v2/bills/status/{payment_reference}")
def electroco_v2_status(payment_reference: str) -> JSONResponse:
    """Look up ElectroCo v2 transaction status."""
    record = PAYMENT_RECORDS.get(payment_reference)
    if record is None:
        return JSONResponse(status_code=404, content={"status": "not_found", "error_code": "TX_NOT_FOUND"})
    return JSONResponse(content=record)


@app.post("/electroco/v1/inquiries")
async def electroco_v1_inquiry(request: Request) -> JSONResponse:
    """Handle ElectroCo v1 inquiry returning EGP pounds."""
    data = await request.json()
    meter = str(data.get("meter_number", ""))
    if meter == "M-TIMEOUT":
        await asyncio.sleep(12)
    amount = MOCK_BILLS.get(meter, Decimal("350.00"))
    return JSONResponse(content={"status": "OK", "meter_number": meter, "bill_amount": f"{amount:.2f}"})


@app.post("/electroco/v1/payments")
async def electroco_v1_pay(request: Request) -> JSONResponse:
    """Handle ElectroCo v1 payment in EGP pounds."""
    data = await request.json()
    meter = str(data.get("meter_number", ""))
    ref = str(data.get("payment_ref", ""))
    if meter == "M-TIMEOUT":
        await asyncio.sleep(12)
    if meter == "M-FAIL":
        PAYMENT_RECORDS[ref] = {"status": "failed", "error_code": "PAYMENT_REFUSED", "message": "ElectroCo v1 refused"}
        return JSONResponse(status_code=400, content=PAYMENT_RECORDS[ref])
    PAYMENT_RECORDS[ref] = {"status": "paid", "biller_tx_id": f"EC1-{ref}"}
    return JSONResponse(content=PAYMENT_RECORDS[ref])


@app.get("/electroco/v1/payments/{payment_reference}")
def electroco_v1_status(payment_reference: str) -> JSONResponse:
    """Look up ElectroCo v1 transaction status."""
    record = PAYMENT_RECORDS.get(payment_reference)
    if record is None:
        return JSONResponse(status_code=404, content={"status": "not_found", "error_code": "TX_NOT_FOUND"})
    return JSONResponse(content=record)


# --- AquaCo SOAP-style XML over HTTP ---
def _parse_xml(raw_xml: str) -> dict[str, str]:
    root = ET.fromstring(raw_xml)
    return {el.tag.split("}")[-1]: (el.text or "").strip() for el in root.iter() if el.text and el.text.strip()}


@app.post("/aquaco/soap/inquiry")
async def aquaco_inquiry(request: Request) -> Response:
    """Handle AquaCo SOAP/XML water bill inquiry."""
    fields = _parse_xml((await request.body()).decode("utf-8"))
    account_ref = fields.get("AccountRef", "")
    if account_ref == "A-TIMEOUT":
        await asyncio.sleep(12)
    else:
        await asyncio.sleep(0.05)
    if account_ref == "A-INVALID":
        return _build_xml(
            "WaterBillInquiryResponse",
            {"ResultCode": "ERROR", "ErrorCode": "ERR_INVALID_ACCOUNT", "ErrorDesc": "Unknown water account"},
        )
    due = MOCK_BILLS.get(account_ref, Decimal("200.00"))
    return _build_xml(
        "WaterBillInquiryResponse",
        {"ResultCode": "OK", "AccountRef": account_ref, "WaterAmount": f"{due:.2f}", "SubscriberName": "Sara Ahmed"},
    )


@app.post("/aquaco/soap/payment")
async def aquaco_payment(request: Request) -> Response:
    """Handle AquaCo SOAP/XML water bill payment with overpayment check."""
    fields = _parse_xml((await request.body()).decode("utf-8"))
    account_ref = fields.get("AccountRef", "")
    txn_ref = fields.get("TxnRef", "")
    paid_amount = Decimal(fields.get("WaterAmount", "0.00"))
    if account_ref == "A-TIMEOUT":
        await asyncio.sleep(12)
    else:
        await asyncio.sleep(0.05)

    due = MOCK_BILLS.get(account_ref, Decimal("200.00"))
    if paid_amount > due or account_ref == "A-OVERPAY":
        PAYMENT_RECORDS[txn_ref] = {"ResultCode": "ERROR", "ErrorCode": "ERR_OVERPAYMENT", "ErrorDesc": "Amount exceeds bill"}
        return _build_xml("WaterBillPaymentResponse", PAYMENT_RECORDS[txn_ref])
    if account_ref == "A-FAIL":
        PAYMENT_RECORDS[txn_ref] = {"ResultCode": "REFUSED", "ErrorCode": "ERR_PAYMENT_REFUSED", "ErrorDesc": "Water bill refused"}
        return _build_xml("WaterBillPaymentResponse", PAYMENT_RECORDS[txn_ref])

    PAYMENT_RECORDS[txn_ref] = {"ResultCode": "PAID", "AquaCoTxId": f"AQ-{txn_ref}"}
    return _build_xml("WaterBillPaymentResponse", PAYMENT_RECORDS[txn_ref])


@app.post("/aquaco/soap/status")
async def aquaco_status(request: Request) -> Response:
    """Handle AquaCo SOAP/XML status lookup."""
    fields = _parse_xml((await request.body()).decode("utf-8"))
    txn_ref = fields.get("TxnRef", "")
    record = PAYMENT_RECORDS.get(txn_ref)
    if record is None:
        return _build_xml("WaterBillStatusResponse", {"ResultCode": "NOT_FOUND", "ErrorCode": "ERR_TXN_NOT_FOUND"})
    return _build_xml("WaterBillStatusResponse", record)


# --- TopUpNet asynchronous REST/JSON ---
async def _deliver_topupnet_callback(callback_url: str, payment_reference: str, outcome: str) -> None:
    await asyncio.sleep(0.1)
    payload = {
        "payment_reference": payment_reference,
        "status": outcome,
        "provider_tx_id": f"TU-{payment_reference}",
        "callback_id": f"cb-{payment_reference}-{outcome}",
    }
    raw_body = json.dumps(payload).encode("utf-8")
    sig = hmac.new(TOPUPNET_CALLBACK_SECRET.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    async with httpx.AsyncClient(timeout=5.0) as client:
        await client.post(
            callback_url,
            content=raw_body,
            headers={"Content-Type": "application/json", "X-TopUpNet-Signature": sig},
        )


@app.post("/topupnet/topups", status_code=status.HTTP_202_ACCEPTED)
async def topupnet_submit(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
    """Accept an async mobile top-up and schedule a signed callback."""
    data = await request.json()
    ref = str(data.get("payment_reference", ""))
    phone = str(data.get("phone_number", ""))
    callback_url = str(data.get("callback_url", ""))
    if phone == "01000000000":
        PAYMENT_RECORDS[ref] = {"status": "failed", "reason": "Invalid subscriber"}
        return JSONResponse(status_code=400, content={"error_code": "INVALID_MSISDN", "message": "Invalid phone number"})

    outcome = "failed" if phone.endswith("9999") else "success"
    PAYMENT_RECORDS[ref] = {"status": "accepted", "provider_tx_id": f"TU-{ref}"}
    if callback_url:
        background_tasks.add_task(_deliver_topupnet_callback, callback_url, ref, outcome)
    return JSONResponse(status_code=202, content={"status": "accepted", "provider_tx_id": f"TU-{ref}"})


@app.get("/topupnet/topups/{payment_reference}")
def topupnet_status(payment_reference: str) -> JSONResponse:
    """Return status for a TopUpNet top-up."""
    record = PAYMENT_RECORDS.get(payment_reference)
    if record is None:
        return JSONResponse(status_code=404, content={"status": "not_found"})
    return JSONResponse(content=record)
