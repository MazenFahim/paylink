"""API integration tests for Person 2 business rules routes and cross-module compatibility."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import get_db
from app.main import create_app
from app.models.business_rules import Base
from app.schemas.business_rules import FraudCheckRequestDTO
from app.services.fraud_service import FraudCheckPipeline
from app.services.reconciliation_service import ReconciliationService


@pytest.fixture()
def p2_client() -> TestClient:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session: Session = TestingSession()

    app = create_app()

    def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client
    session.close()
    Base.metadata.drop_all(bind=engine)


def test_biller_disable_blocks_fee_quotes_and_service_update_works(p2_client: TestClient) -> None:
    admin_hdr = {"x-user-role": "admin"}
    biller = p2_client.post(
        "/admin/billers",
        json={"biller_code": "electroco", "biller_name": "ElectroCo", "adapter_type": "rest_json"},
        headers=admin_hdr,
    ).json()
    svc = p2_client.post(
        "/admin/services",
        json={
            "biller_id": biller["biller_id"],
            "service_code": "electricity",
            "service_name": "Electricity Bill",
            "required_input_field": "meter_number",
            "min_amount": "20.00",
            "max_amount": "3000.00",
        },
        headers=admin_hdr,
    ).json()

    # Non-admin refused
    assert p2_client.put(
        f"/admin/services/{svc['service_id']}",
        json={"service_name": "Updated"},
        headers={"x-user-role": "customer"},
    ).status_code == 403

    # Update service name
    upd = p2_client.put(
        f"/admin/services/{svc['service_id']}",
        json={"service_name": "Home Electricity"},
        headers=admin_hdr,
    )
    assert upd.status_code == 200
    assert upd.json()["service_name"] == "Home Electricity"

    # Quote works while biller is active
    quote = p2_client.get(f"/rules/quote?service_id={svc['service_id']}&bill_amount=350.00")
    assert quote.status_code == 200
    assert quote.json()["service_fee"] == "2.50"

    # Disable parent biller -> quote immediately returns 404 SERVICE_UNAVAILABLE
    p2_client.patch(f"/admin/billers/{biller['biller_id']}/status?is_active=false", headers=admin_hdr)
    disabled_quote = p2_client.get(f"/rules/quote?service_id={svc['service_id']}&bill_amount=350.00")
    assert disabled_quote.status_code == 404


def test_runtime_limit_update_and_per_service_and_person1_enum_compatibility(p2_client: TestClient) -> None:
    admin_hdr = {"x-user-role": "admin"}
    biller = p2_client.post(
        "/admin/billers",
        json={"biller_code": "aquaco", "biller_name": "AquaCo", "adapter_type": "soap_xml"},
        headers=admin_hdr,
    ).json()
    svc = p2_client.post(
        "/admin/services",
        json={
            "biller_id": biller["biller_id"],
            "service_code": "water",
            "service_name": "Water Bill",
            "required_input_field": "account_number",
            "min_amount": "20.00",
            "max_amount": "3000.00",
        },
        headers=admin_hdr,
    ).json()

    # Update verified_daily_limit in DB at runtime to 35000.00
    upd_lim = p2_client.put(
        "/admin/limits/verified_daily_limit",
        json={"config_value": "35000.00"},
        headers=admin_hdr,
    )
    assert upd_lim.status_code == 200

    # Person 1 uses uppercase "FULL" and "BLOCKED"
    ok_full = p2_client.post(
        "/rules/fraud-check",
        json={
            "customer_id": "C-1",
            "service_id": svc["service_id"],
            "bill_amount": "2000.00",
            "verification_level": "FULL",
            "account_status": "ACTIVE",
            "today_spent": "32000.00",
            "recent_attempts_60s": 0,
        },
    )
    assert ok_full.status_code == 200
    assert ok_full.json()["passed"] is True

    blocked = p2_client.post(
        "/rules/fraud-check",
        json={
            "customer_id": "C-1",
            "service_id": svc["service_id"],
            "bill_amount": "100.00",
            "verification_level": "FULL",
            "account_status": "BLOCKED",
            "today_spent": "0.00",
            "recent_attempts_60s": 0,
        },
    )
    assert blocked.json()["passed"] is False
    assert blocked.json()["rejection_code"] == "ACCOUNT_BLOCKED"

    # Per-service max limit (3000.00) rejects 3000.01 even though global max is 10000.00
    over_svc = p2_client.post(
        "/rules/fraud-check",
        json={
            "customer_id": "C-1",
            "service_id": svc["service_id"],
            "bill_amount": "3000.01",
            "verification_level": "FULL",
            "account_status": "ACTIVE",
            "today_spent": "0.00",
            "recent_attempts_60s": 0,
        },
    )
    assert over_svc.json()["passed"] is False
    assert over_svc.json()["rejection_code"] == "SINGLE_LIMIT_EXCEEDED"


def test_promotion_validation_and_malformed_csv_rejection(p2_client: TestClient) -> None:
    admin_hdr = {"x-user-role": "admin"}
    biller = p2_client.post(
        "/admin/billers",
        json={"biller_code": "topupnet", "biller_name": "TopUpNet", "adapter_type": "rest_async"},
        headers=admin_hdr,
    ).json()
    now = datetime.now(timezone.utc)
    bad_promo = p2_client.post(
        "/admin/promotions",
        json={
            "biller_id": biller["biller_id"],
            "promo_fee": "0.00",
            "start_date": now.isoformat(),
            "end_date": (now - timedelta(days=1)).isoformat(),
        },
        headers=admin_hdr,
    )
    assert bad_promo.status_code == 422

    svc = ReconciliationService()
    with pytest.raises(ValueError):
        svc.parse_settlement_csv("wrong_col,another\n1,2\n")
    parsed = svc.parse_settlement_csv(
        "payment_reference,biller_reference,bill_amount,status\nPAY-1,EC-1,350.00,PAID\n"
    )
    assert len(parsed) == 1
    assert parsed[0].bill_amount == Decimal("350.00")
