"""Notifications package implementing Observer pattern, templates, and retry service."""

from app.notifications.events import (
    PaymentEventBus,
    PaymentEventObserver,
    PaymentEventType,
    PaymentNotificationEvent,
)
from app.notifications.models import (
    CustomerContact,
    CustomerContactLookup,
    InMemoryNotificationRepository,
    NotificationRecord,
    NotificationRepository,
    NotificationStatus,
)
from app.notifications.providers import (
    HttpNotificationProvider,
    LoggingNotificationProvider,
    NotificationDeliveryError,
    NotificationProvider,
)
from app.notifications.service import NotificationObserver, NotificationService
from app.notifications.templates import (
    NotificationChannel,
    RenderedMessage,
    render_notification,
)

__all__ = [
    "CustomerContact",
    "CustomerContactLookup",
    "HttpNotificationProvider",
    "InMemoryNotificationRepository",
    "LoggingNotificationProvider",
    "NotificationChannel",
    "NotificationDeliveryError",
    "NotificationObserver",
    "NotificationProvider",
    "NotificationRecord",
    "NotificationRepository",
    "NotificationService",
    "NotificationStatus",
    "PaymentEventBus",
    "PaymentEventObserver",
    "PaymentEventType",
    "PaymentNotificationEvent",
    "RenderedMessage",
    "render_notification",
]
