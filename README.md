# PayLink

FastAPI backend starter project for PayLink.

## Project Structure

- `app/main.py` — FastAPI application entry point (`create_app` and `app`)
- `app/core/config.py` — Application settings loaded from environment / `.env`
- `app/api/router.py` — Root API router (`/health`)
- `tests/test_health.py` — Smoke tests for `/` and `/health`

## Setup

```powershell
# 1. Create and activate the virtual environment (if not already created)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Optional: create a local .env file from the template
Copy-Item .env.example .env
```

## Run the Development Server

```powershell
fastapi dev
```

Or using `uvicorn` directly:

```powershell
uvicorn app.main:app --reload
```

Interactive API docs will be available at:
- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc

## Run Tests

```powershell
pytest
```

## Person 4 — Biller Integrations, Notifications, Docker & CI/CD

- `app/integrations/` — `BillerAdapter`, `BillerAdapterRegistry`, `ElectroCoAdapter` (REST/JSON v1 & signed piaster v2), `AquaCoAdapter` (SOAP/XML), `TopUpNetAdapter` (async REST + HMAC callback verifier)
- `app/api/callbacks.py` — `POST /callbacks/topupnet` signed webhook endpoint delegating to Person 3's `PaymentCallbackCoordinator`
- `app/notifications/` — `PaymentEventBus` (Observer pattern), `NotificationService`, message templates, and 3-attempt independent channel retries
- `mock_billers/` — Local FastAPI mock servers for ElectroCo, AquaCo, and TopUpNet
- `.github/workflows/ci.yml` — Automated lint, pytest coverage (`>= 70%`), Docker build/smoke test, and `main` local deployment with rollback

### Run Full Stack with Docker Compose

```powershell
docker compose up --build
```

Verify health endpoints:
- API: http://127.0.0.1:8000/health
- Mock Billers: http://127.0.0.1:8001/health

### Rollback Local Deployment

```powershell
docker tag paylink-api:previous paylink-api:latest
docker compose up -d --no-build api
```
