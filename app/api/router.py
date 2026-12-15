from fastapi import APIRouter

from app.core.config import settings
from app.api.routes.business_rules import router as business_rules_router

api_router = APIRouter()
api_router.include_router(business_rules_router)


@api_router.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name}