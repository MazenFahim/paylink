"""API integration tests for Person 3 (Payment Processing HTTP endpoints)."""

from fastapi.testclient import TestClient


def _create_funded_customer(client: TestClient, amount: str = "500.00") -> tuple[str, str]:
    res = client.post(
        "/customers",
        json={
            "full_name": "Mazen Fahim",
            "mobile_number": "01055555555",
            "email": "mazen.api@paylink.eg",
            "national_id": "30101010101055",
            "password": "password123",
        },
    )
    assert res.status_code == 201
    data = res.json()
    wallet_id = data["wallet_id"]
    topup = client.post(f"/wallets/{wallet_id}/top-up", json={"amount": amount})
    assert topup.status_code == 200
    return data["customer_id"], wallet_id


def test_payment_api_end_to_end_and_idempotency(client: TestClient) -> None:
    customer_id, wallet_id = _create_funded_customer(client, "500.00")

    payload = {
        "customer_id": customer_id,
        "service_id": "ELECTROCO-BILL",
        "bill_amount": "350.00",
        "target_input": "METER-900",
        "idempotency_key": "api-idem-1",
    }

    res1 = client.post("/payments", json=payload)
    assert res1.status_code == 201
    payment = res1.json()
    assert payment["status"] == "Completed"
    assert payment["total_amount"] == "352.50"

    # Re-sending identical request returns same payment_id without double charging
    res2 = client.post("/payments", json=payload)
    assert res2.status_code == 201
    assert res2.json()["payment_id"] == payment["payment_id"]

    # Inspect payment & transitions via GET endpoints
    get_res = client.get(f"/payments/{payment['payment_id']}")
    assert get_res.status_code == 200

    transitions_res = client.get(f"/payments/{payment['payment_id']}/transitions")
    assert transitions_res.status_code == 200
    assert [t["to_state"] for t in transitions_res.json()] == [
        "FundsHeld",
        "SentToBiller",
        "Completed",
    ]

    # Verify final wallet balance
    bal = client.get(f"/wallets/{wallet_id}/balance").json()
    assert bal["available_balance"] == "147.50"
    assert bal["held_balance"] == "0.00"

    # Open a separate refund dispute request (payment status stays Completed)
    refund_res = client.post(
        f"/payments/{payment['payment_id']}/refund-requests",
        json={"customer_id": customer_id, "request_reason": "Biller meter did not credit"},
    )
    assert refund_res.status_code == 201
    assert refund_res.json()["status"] == "PENDING"
    assert client.get(f"/payments/{payment['payment_id']}").json()["status"] == "Completed"
