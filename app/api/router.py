from fastapi import APIRouter

from app.core.config import settings
from app.modules.payments.router import router as payments_router
from app.modules.wallet.router import router as wallet_router

api_router = APIRouter()
api_router.include_router(wallet_router)
api_router.include_router(payments_router)


@api_router.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name}
