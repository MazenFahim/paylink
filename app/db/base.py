"""Shared SQLAlchemy Declarative Base for all PayLink modules."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class inherited by every SQLAlchemy ORM model in PayLink."""

    pass
