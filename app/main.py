from fastapi import FastAPI

from app.api.router import api_router
from app.core.config import settings


def create_app() -> FastAPI:
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
    )

    @application.get("/", tags=["root"])
    def root() -> dict[str, str]:
        return {"message": f"Welcome to {settings.app_name} API"}

    application.include_router(api_router)
    return application


app = create_app()
