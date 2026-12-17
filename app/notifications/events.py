"""Payment event contracts and in-process Observer bus for decoupled notifications."""

import logging
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class PaymentEventType(str, Enum):
    """Domain events emitted by Payment Processing (Person 3)."""

    PAYMENT_COMPLETED = "PaymentCompleted"
    PAYMENT_FAILED = "PaymentFailed"
    PAYMENT_REFUNDED = "PaymentRefunded"
    PAYMENT_UNKNOWN = "PaymentUnknown"


class PaymentNotificationEvent(BaseModel):
    """Event payload published when a payment reaches a notifiable outcome."""

    event_type: PaymentEventType
    payment_id: str
    payment_reference: str
    customer_id: str
    biller_code: str
    biller_name: str
    bill_amount: Decimal
    service_fee: Decimal
    total_amount: Decimal
    status: str
    failure_reason: str | None = None
    refunded: bool = False
    phone_number: str | None = None
    push_token: str | None = None
    email: str | None = None
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


# Observer contract implemented by subscribers such as NotificationObserver.
class PaymentEventObserver(ABC):
    """Abstract observer notified when payment lifecycle events occur."""

    @abstractmethod
    async def handle_event(self, event: PaymentNotificationEvent) -> None:
        """React to a published payment event without blocking or failing the payment."""


# Subject/Publisher managing subscribers and isolating observer exceptions.
class PaymentEventBus:
    """In-process Observer event bus decoupling Payment Processing from Notifications."""

    def __init__(self) -> None:
        self._observers: list[PaymentEventObserver] = []

    def subscribe(self, observer: PaymentEventObserver) -> None:
        """Register an observer if not already subscribed."""
        if observer not in self._observers:
            self._observers.append(observer)

    def unsubscribe(self, observer: PaymentEventObserver) -> None:
        """Remove a previously registered observer."""
        if observer in self._observers:
            self._observers.remove(observer)

    async def publish(self, event: PaymentNotificationEvent) -> None:
        """Publish an event to all observers; failures are logged and never propagated."""
        for observer in list(self._observers):
            try:
                await observer.handle_event(event)
            except Exception:
                logger.exception(
                    "Observer %s failed while handling %s for %s; payment state remains unaffected",
                    type(observer).__name__,
                    event.event_type.value,
                    event.payment_reference,
                )
