from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.base import Base


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Create the SQLAlchemy engine lazily so tests can import app without psycopg."""
    return create_engine(settings.database_url, pool_pre_ping=True)


@lru_cache(maxsize=1)
def get_session_local() -> sessionmaker[Session]:
    """Create the session factory lazily."""
    return sessionmaker(bind=get_engine(), autoflush=False, autocommit=False)


def get_db() -> Generator[Session, None, None]:
    db = get_session_local()()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Register all available ORM models, create tables, and seed default catalog data."""
    for module_name in (
        "app.modules.wallet.models",
        "app.modules.payments.models",
        "app.models.business_rules",
    ):
        try:
            __import__(module_name)
        except ImportError:
            pass

    Base.metadata.create_all(bind=get_engine())

    try:
        from app.services.business_rules_service import seed_default_catalog
    except ImportError:
        return

    with get_session_local()() as db:
        seed_default_catalog(db)
