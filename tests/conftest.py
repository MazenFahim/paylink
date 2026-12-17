"""Shared pytest fixtures for fast in-memory SQLite testing."""

from collections.abc import Generator
from importlib.util import find_spec

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.db.session import get_db
from app.main import create_app

# Import models so Base.metadata knows about all tables
from app.modules.wallet import models as wallet_models  # noqa: F401
from app.modules.payments import models as payment_models  # noqa: F401


def _module_exists(dotted_name: str) -> bool:
    parts = dotted_name.split(".")
    for i in range(1, len(parts) + 1):
        if find_spec(".".join(parts[:i])) is None:
            return False
    return True


if _module_exists("app.models.business_rules"):
    from app.models import business_rules as business_rules_models  # noqa: F401


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    """Provide a clean in-memory SQLite database session per test."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = TestingSessionLocal()
    if _module_exists("app.services.business_rules_service"):
        from app.services.business_rules_service import seed_default_catalog

        seed_default_catalog(session)
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """FastAPI TestClient wired to the in-memory test database."""
    app = create_app()

    if _module_exists("app.integrations.factory") and _module_exists("mock_billers.main"):
        from app.core.config import Settings
        from app.integrations.factory import create_default_biller_registry
        from mock_billers.main import app as mock_billers_app

        cfg = Settings(
            electroco_base_url="http://mock-billers/electroco",
            aquaco_base_url="http://mock-billers/aquaco",
            topupnet_base_url="http://mock-billers/topupnet",
            topupnet_callback_url="",
        )
        mock_http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=mock_billers_app),
            base_url="http://mock-billers",
        )
        app.state.biller_registry = create_default_biller_registry(cfg, http_client=mock_http)

    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
