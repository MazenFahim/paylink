from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.util import find_spec

from fastapi import FastAPI

from app.api.router import api_router
from app.core.config import settings
from app.integrations.factory import create_default_biller_registry
from app.notifications.events import PaymentEventBus
from app.notifications.service import NotificationObserver, NotificationService


def _module_exists(dotted_name: str) -> bool:
    parts = dotted_name.split(".")
    for i in range(1, len(parts) + 1):
        if find_spec(".".join(parts[:i])) is None:
            return False
    return True


def _resolve_contact_lookup():
    """Auto-wire Person 1's WalletCustomerContactLookup when present in the merged project."""
    if not _module_exists("app.modules.wallet.service"):
        return None
    from app.modules.wallet.service import WalletCustomerContactLookup

    return WalletCustomerContactLookup()


@asynccontextmanager
async def _lifespan(_application: FastAPI) -> AsyncIterator[None]:
    """Initialize relational tables and default catalog on startup when enabled."""
    if settings.auto_init_db and _module_exists("app.db.session"):
        from app.db.session import init_db

        init_db()
    yield


def create_app() -> FastAPI:
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        lifespan=_lifespan,
    )

    # Wire Person 4 biller adapters and notification observer on app state.
    application.state.biller_registry = create_default_biller_registry(settings)
    application.state.notification_service = NotificationService(
        contact_lookup=_resolve_contact_lookup(),
        max_retries=settings.notification_max_retries,
        retry_delay_seconds=settings.notification_retry_delay_seconds,
    )
    application.state.event_bus = PaymentEventBus()
    application.state.event_bus.subscribe(
        NotificationObserver(application.state.notification_service)
    )

    @application.get("/", tags=["root"])
    def root() -> dict[str, str]:
        return {"message": f"Welcome to {settings.app_name} API"}

    application.include_router(api_router)
    return application


app = create_app()
