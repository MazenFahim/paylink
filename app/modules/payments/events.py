"""Observer Pattern implementation for Payment domain events (Person 3 -> Person 4).

Key architectural rule (PayLink Working Agreement):
"A notification failure must NEVER undo or crash a completed payment."
Therefore, `publish()` isolates every listener exception and records it safely.
"""

import logging

from app.contracts.interfaces import PaymentEvent, PaymentEventListener

logger = logging.getLogger(__name__)


class PaymentEventBus:
    """Subject in the Observer Pattern: notifies all registered listeners."""

    def __init__(self) -> None:
        self._listeners: list[PaymentEventListener] = []
        self.failed_deliveries: list[tuple[PaymentEvent, str]] = []

    def subscribe(self, listener: PaymentEventListener) -> None:
        """Register an observer (e.g., NotificationService or AuditListener)."""
        self._listeners.append(listener)

    def publish(self, event: PaymentEvent) -> None:
        """Emit an event to all subscribers without letting a failing listener break payment flow."""
        for listener in self._listeners:
            try:
                listener.handle(event)
            except Exception as exc:  # noqa: BLE001 — intentionally isolate observer failures
                logger.warning(
                    "Listener %s failed for event %s (%s): %s",
                    type(listener).__name__,
                    event.event_type,
                    event.payment_id,
                    exc,
                )
                self.failed_deliveries.append((event, str(exc)))
