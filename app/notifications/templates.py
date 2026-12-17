"""Notification message templates for SMS, Push, and Email channels."""

from enum import Enum

from pydantic import BaseModel

from app.integrations.contracts import to_money
from app.notifications.events import PaymentEventType, PaymentNotificationEvent


class NotificationChannel(str, Enum):
    """Supported customer notification delivery channels."""

    SMS = "sms"
    PUSH = "push"
    EMAIL = "email"


class RenderedMessage(BaseModel):
    """Rendered notification subject and body ready for provider delivery."""

    channel: NotificationChannel
    subject: str | None = None
    body: str


# Format exact EGP amounts and build clear completion or failure/refund messages.
def render_notification(
    event: PaymentNotificationEvent,
    channel: NotificationChannel,
) -> RenderedMessage:
    """Render a notification template for a completed or failed payment event."""
    bill_str = f"{to_money(event.bill_amount):.2f}"
    fee_str = f"{to_money(event.service_fee):.2f}"
    total_str = f"{to_money(event.total_amount):.2f}"

    if event.event_type == PaymentEventType.PAYMENT_COMPLETED:
        subject = f"PayLink Receipt - {event.payment_reference}"
        body = (
            f"PayLink: Payment {event.payment_reference} to {event.biller_name} "
            f"status Completed. Bill: {bill_str} EGP, Fee: {fee_str} EGP, "
            f"Total: {total_str} EGP."
        )
        return RenderedMessage(channel=channel, subject=subject if channel == NotificationChannel.EMAIL else None, body=body)

    if event.event_type in {PaymentEventType.PAYMENT_FAILED, PaymentEventType.PAYMENT_REFUNDED}:
        reason = event.failure_reason or "Biller refused the payment"
        subject = f"PayLink Payment Failed - {event.payment_reference}"
        body = (
            f"PayLink: Payment {event.payment_reference} to {event.biller_name} "
            f"status Failed. Reason: {reason}. "
            f"Amount {total_str} EGP has been released to your available balance."
        )
        return RenderedMessage(channel=channel, subject=subject if channel == NotificationChannel.EMAIL else None, body=body)

    raise ValueError(f"Unsupported notification event type: {event.event_type}")
