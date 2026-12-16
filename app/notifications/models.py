"""Notification records, repository contract, and customer contact lookup port."""

from datetime import UTC, datetime
from enum import Enum
from typing import Protocol
from uuid import uuid4

from pydantic import BaseModel, Field

from app.notifications.templates import NotificationChannel


class NotificationStatus(str, Enum):
    """Lifecycle states of a single channel notification dispatch."""

    PENDING = "pending"
    DELIVERED = "delivered"
    UNDELIVERED = "undelivered"


class NotificationRecord(BaseModel):
    """Persistent record tracking delivery status and retry attempts per channel."""

    id: str = Field(default_factory=lambda: str(uuid4()))
    payment_id: str
    payment_reference: str
    customer_id: str
    channel: NotificationChannel
    recipient: str
    subject: str | None = None
    body: str
    status: NotificationStatus = NotificationStatus.PENDING
    attempt_count: int = 0
    total_attempts: int = 0
    last_error: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class CustomerContact(BaseModel):
    """Customer contact details required to route SMS, push, and email notifications."""

    customer_id: str
    phone_number: str | None = None
    push_token: str | None = None
    email: str | None = None


# Port implemented by Person 1 (Accounts & Wallet) when customer contact lookup is needed.
class CustomerContactLookup(Protocol):
    """Interface for resolving customer phone, push token, and email from Person 1."""

    async def get_customer_contact(self, customer_id: str) -> CustomerContact | None:
        """Return contact details for a customer ID, or None if not found."""


class NotificationRepository(Protocol):
    """Persistence contract for notification dispatch records."""

    def save(self, record: NotificationRecord) -> NotificationRecord:
        """Create or update a notification record."""

    def get(self, record_id: str) -> NotificationRecord | None:
        """Retrieve a notification record by ID."""

    def list_by_payment(self, payment_reference: str) -> list[NotificationRecord]:
        """List all notification records associated with a payment reference."""

    def list_pending(self) -> list[NotificationRecord]:
        """List all notification records currently awaiting retry."""


class InMemoryNotificationRepository:
    """In-memory repository suitable for unit tests and standalone module runs."""

    def __init__(self) -> None:
        self._records: dict[str, NotificationRecord] = {}

    def save(self, record: NotificationRecord) -> NotificationRecord:
        """Store a copy of the notification record."""
        record.updated_at = datetime.now(UTC)
        self._records[record.id] = record.model_copy(deep=True)
        return self._records[record.id]

    def get(self, record_id: str) -> NotificationRecord | None:
        """Fetch a stored notification record by ID."""
        record = self._records.get(record_id)
        return record.model_copy(deep=True) if record is not None else None

    def list_by_payment(self, payment_reference: str) -> list[NotificationRecord]:
        """Return all records matching a given payment reference."""
        return [
            r.model_copy(deep=True)
            for r in self._records.values()
            if r.payment_reference == payment_reference
        ]

    def list_pending(self) -> list[NotificationRecord]:
        """Return all records in PENDING status."""
        return [
            r.model_copy(deep=True)
            for r in self._records.values()
            if r.status == NotificationStatus.PENDING
        ]
