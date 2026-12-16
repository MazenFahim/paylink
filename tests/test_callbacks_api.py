"""Tests for TopUpNet signed asynchronous callback endpoint."""

import hashlib
import hmac
import json
from importlib.util import find_spec
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import settings
from app.integrations.contracts import BillerStatus, NormalizedCallbackEvent
from app.main import create_app


def _module_exists(dotted_name: str) -> bool:
    parts = dotted_name.split(".")
    for i in range(1, len(parts) + 1):
        if find_spec(".".join(parts[:i])) is None:
            return False
    return True


class MockPaymentCallbackCoordinator:
    """Stub representing Person 3's PaymentCallbackCoordinator port."""

    def __init__(self) -> None:
        self.received_events: list[NormalizedCallbackEvent] = []

    async def handle_biller_callback(self, event: NormalizedCallbackEvent) -> dict[str, Any]:
        self.received_events.append(event)
        return {"handled": True, "status": event.status.value}


def _sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def test_topupnet_callback_accepts_valid_signature_and_forwards_normalized_event() -> None:
    test_app = create_app()
    coordinator = MockPaymentCallbackCoordinator()
    test_app.state.callback_coordinator = coordinator
    client = TestClient(test_app)

    payload = {
        "payment_reference": "PAY-TU-100",
        "status": "success",
        "provider_tx_id": "TU-900",
        "callback_id": "cb-1",
    }
    raw_body = json.dumps(payload).encode("utf-8")
    sig = _sign(raw_body, settings.topupnet_callback_secret)

    response = client.post(
        "/callbacks/topupnet",
        content=raw_body,
        headers={"Content-Type": "application/json", "X-TopUpNet-Signature": sig},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] is True
    assert body["normalized_status"] == "CONFIRMED"
    assert len(coordinator.received_events) == 1
    assert coordinator.received_events[0].status == BillerStatus.CONFIRMED
    assert coordinator.received_events[0].payment_reference == "PAY-TU-100"


def test_topupnet_callback_rejects_invalid_or_missing_signature() -> None:
    test_app = create_app()
    test_app.state.callback_coordinator = MockPaymentCallbackCoordinator()
    client = TestClient(test_app)

    payload = json.dumps({"payment_reference": "PAY-TU-101", "status": "failed"}).encode("utf-8")

    missing_resp = client.post("/callbacks/topupnet", content=payload)
    assert missing_resp.status_code == 401

    invalid_resp = client.post(
        "/callbacks/topupnet",
        content=payload,
        headers={"X-TopUpNet-Signature": "deadbeef"},
    )
    assert invalid_resp.status_code == 401


def test_topupnet_callback_without_explicit_coordinator_behavior() -> None:
    test_app = create_app()
    raw_body = json.dumps({"payment_reference": "PAY-TU-102", "status": "failed", "reason": "Insufficient credit"}).encode("utf-8")
    sig = _sign(raw_body, settings.topupnet_callback_secret)

    if _module_exists("app.modules.payments.router") and _module_exists("app.db.session"):
        from app.db.base import Base
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool

        from app.db.session import get_db

        engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(bind=engine)
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        session = SessionLocal()
        test_app.dependency_overrides[get_db] = lambda: (yield session)
        client = TestClient(test_app)
        response = client.post(
            "/callbacks/topupnet",
            content=raw_body,
            headers={"Content-Type": "application/json", "X-TopUpNet-Signature": sig},
        )
        session.close()
        assert response.status_code == 404
    else:
        client = TestClient(test_app)
        response = client.post(
            "/callbacks/topupnet",
            content=raw_body,
            headers={"Content-Type": "application/json", "X-TopUpNet-Signature": sig},
        )
        assert response.status_code == 501


def test_topupnet_callback_rejects_malformed_payload() -> None:
    test_app = create_app()
    test_app.state.callback_coordinator = MockPaymentCallbackCoordinator()
    client = TestClient(test_app)

    raw_body = b'{"status": "unknown_status"}'
    sig = _sign(raw_body, settings.topupnet_callback_secret)

    response = client.post(
        "/callbacks/topupnet",
        content=raw_body,
        headers={"Content-Type": "application/json", "X-TopUpNet-Signature": sig},
    )
    assert response.status_code == 422
