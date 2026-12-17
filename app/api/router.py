from importlib.util import find_spec

from fastapi import APIRouter

from app.core.config import settings


def _module_exists(dotted_name: str) -> bool:
    parts = dotted_name.split(".")
    for i in range(1, len(parts) + 1):
        if find_spec(".".join(parts[:i])) is None:
            return False
    return True


api_router = APIRouter()

if _module_exists("app.modules.wallet.router"):
    from app.modules.wallet.router import router as wallet_router

    api_router.include_router(wallet_router)

if _module_exists("app.modules.payments.router"):
    from app.modules.payments.router import router as payments_router

    api_router.include_router(payments_router)

if _module_exists("app.api.routes.business_rules"):
    from app.api.routes.business_rules import router as business_rules_router

    api_router.include_router(business_rules_router)

if _module_exists("app.api.callbacks"):
    from app.api.callbacks import router as callbacks_router

    api_router.include_router(callbacks_router)


@api_router.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name}
