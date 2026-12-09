"""API integration tests for Task 3: Person 1 Wallet HTTP endpoints."""

from fastapi.testclient import TestClient


def _register_customer(client: TestClient) -> dict:
    response = client.post(
        "/customers",
        json={
            "full_name": "Mazen Fahim",
            "mobile_number": "01012345678",
            "email": "mazen@paylink.eg",
            "national_id": "30101010101012",
            "password": "password123",
        },
    )
    assert response.status_code == 201
    return response.json()


def test_create_customer_and_check_zero_balance(client: TestClient) -> None:
    customer = _register_customer(client)
    wallet_id = customer["wallet_id"]
    assert wallet_id

    res = client.get(f"/wallets/{wallet_id}/balance")
    assert res.status_code == 200
    assert res.json()["available_balance"] == "0.00"
    assert res.json()["held_balance"] == "0.00"
    assert res.json()["currency"] == "EGP"


def test_top_up_and_ledger_history(client: TestClient) -> None:
    customer = _register_customer(client)
    wallet_id = customer["wallet_id"]

    topup = client.post(
        f"/wallets/{wallet_id}/top-up",
        json={"amount": "500.00", "reference": "INSTAPAY-99", "description": "Salary"},
    )
    assert topup.status_code == 200
    assert topup.json()["available_balance"] == "500.00"

    ledger = client.get(f"/wallets/{wallet_id}/ledger")
    assert ledger.status_code == 200
    entries = ledger.json()
    assert len(entries) == 1
    assert entries[0]["entry_type"] == "TOP_UP"
    assert entries[0]["amount"] == "500.00"


def test_wallet_not_found_returns_404(client: TestClient) -> None:
    assert client.get("/wallets/does-not-exist/balance").status_code == 404
    assert (
        client.post("/wallets/does-not-exist/top-up", json={"amount": "50.00"}).status_code
        == 404
    )
    assert client.get("/wallets/does-not-exist/ledger").status_code == 404
