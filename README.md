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
