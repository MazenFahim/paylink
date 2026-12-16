"""Notification service with independent channel delivery, 3-retry limit, and Observer."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import inspect
import logging
from typing import Any

from app.core.config import Settings, settings as default_settings
from app.notifications.events import (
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
from app.notifications.templates import (
    NotificationChannel,
    RenderedMessage,
    render_notification,
)

logger = logging.getLogger(__name__)


class NotificationService:
    """Dispatches SMS, push, and email receipts and handles retries independently."""

    def __init__(
        self,
        *,
        providers: dict[NotificationChannel, NotificationProvider] | None = None,
        repository: NotificationRepository | None = None,
        contact_lookup: CustomerContactLookup | None = None,
        max_retries: int = 3,
        retry_delay_seconds: float = 0.0,
    ) -> None:
        self.providers = providers or self._build_default_providers(default_settings)
        self.repository = repository or InMemoryNotificationRepository()
        self.contact_lookup = contact_lookup
        self.max_retries = max_retries
        self.retry_delay_seconds = retry_delay_seconds

    @staticmethod
    def _build_default_providers(cfg: Settings) -> dict[NotificationChannel, NotificationProvider]:
        providers: dict[NotificationChannel, NotificationProvider] = {}
        channel_urls = {
            NotificationChannel.SMS: cfg.sms_provider_url,
            NotificationChannel.PUSH: cfg.push_provider_url,
            NotificationChannel.EMAIL: cfg.email_provider_url,
        }
        for channel, url in channel_urls.items():
            if url:
                providers[channel] = HttpNotificationProvider(channel, url)
            else:
                providers[channel] = LoggingNotificationProvider(channel)
        return providers

    async def _resolve_contact(self, event: PaymentNotificationEvent) -> CustomerContact:
        phone = event.phone_number
        push_token = event.push_token
        email = event.email

        if (not phone or not push_token) and self.contact_lookup is not None:
            result = self.contact_lookup.get_customer_contact(event.customer_id)
            looked_up = await result if inspect.isawaitable(result) else result
            if looked_up is not None:
                phone = phone or looked_up.phone_number
                push_token = push_token or looked_up.push_token
                email = email or looked_up.email

        return CustomerContact(
            customer_id=event.customer_id,
            phone_number=phone,
            push_token=push_token,
            email=email,
        )

    # Dispatch mandatory SMS and Push notifications (plus Email when available) independently.
    async def dispatch_payment_notifications(
        self,
        event: PaymentNotificationEvent,
        *,
        run_retries: bool = False,
    ) -> list[NotificationRecord]:
        """Create and send notifications for a completed or failed payment event."""
        if event.event_type == PaymentEventType.PAYMENT_UNKNOWN:
            logger.info("Skipping final receipt for Unknown payment %s", event.payment_reference)
            return []

        contact = await self._resolve_contact(event)
        channel_targets: list[tuple[NotificationChannel, str]] = [
            (NotificationChannel.SMS, contact.phone_number or ""),
            (NotificationChannel.PUSH, contact.push_token or ""),
        ]
        if contact.email and NotificationChannel.EMAIL in self.providers:
            channel_targets.append((NotificationChannel.EMAIL, contact.email))

        records: list[NotificationRecord] = []
        for channel, recipient in channel_targets:
            record = await self._dispatch_single_channel(event, channel, recipient)
            if run_retries and record.status == NotificationStatus.PENDING:
                record = await self.retry_until_settled(record.id)
            records.append(record)
        return records

    async def _dispatch_single_channel(
        self,
        event: PaymentNotificationEvent,
        channel: NotificationChannel,
        recipient: str,
    ) -> NotificationRecord:
        rendered = render_notification(event, channel)
        record = NotificationRecord(
            payment_id=event.payment_id,
            payment_reference=event.payment_reference,
            customer_id=event.customer_id,
            channel=channel,
            recipient=recipient,
            subject=rendered.subject,
            body=rendered.body,
            status=NotificationStatus.PENDING,
        )
        provider = self.providers.get(channel)
        if provider is None:
            record.status = NotificationStatus.UNDELIVERED
            record.last_error = f"No provider registered for channel {channel.value}"
            return self.repository.save(record)

        if not recipient.strip():
            record.status = NotificationStatus.UNDELIVERED
            record.last_error = f"Missing customer contact for channel {channel.value}"
            return self.repository.save(record)

        record.total_attempts = 1
        try:
            await provider.send(recipient, rendered)
            record.status = NotificationStatus.DELIVERED
            record.last_error = None
        except (NotificationDeliveryError, Exception) as exc:
            record.status = NotificationStatus.PENDING
            record.last_error = str(exc)
            logger.warning(
                "Initial %s delivery failed for %s: %s",
                channel.value,
                event.payment_reference,
                exc,
            )
        return self.repository.save(record)

    # Execute a single retry attempt for a pending notification record.
    async def retry_notification(self, record_id: str) -> NotificationRecord:
        """Perform one retry attempt for a pending notification, enforcing max_retries."""
        record = self.repository.get(record_id)
        if record is None:
            raise KeyError(f"Notification record {record_id} not found")
        if record.status != NotificationStatus.PENDING:
            return record

        if record.attempt_count >= self.max_retries:
            record.status = NotificationStatus.UNDELIVERED
            return self.repository.save(record)

        provider = self.providers.get(record.channel)
        if provider is None:
            record.status = NotificationStatus.UNDELIVERED
            record.last_error = f"No provider registered for channel {record.channel.value}"
            return self.repository.save(record)

        record.attempt_count += 1
        record.total_attempts += 1
        message = RenderedMessage(
            channel=record.channel,
            subject=record.subject,
            body=record.body,
        )
        try:
            await provider.send(record.recipient, message)
            record.status = NotificationStatus.DELIVERED
            record.last_error = None
        except (NotificationDeliveryError, Exception) as exc:
            record.last_error = str(exc)
            if record.attempt_count >= self.max_retries:
                record.status = NotificationStatus.UNDELIVERED
                logger.error(
                    "Notification %s (%s) marked undelivered after %d retries: %s",
                    record.id,
                    record.channel.value,
                    record.attempt_count,
                    exc,
                )
            else:
                record.status = NotificationStatus.PENDING
        return self.repository.save(record)

    # Retry a single notification record up to max_retries until delivered or undelivered.
    async def retry_until_settled(self, record_id: str) -> NotificationRecord:
        """Retry a pending notification up to max_retries times until delivered or undelivered."""
        record = self.repository.get(record_id)
        if record is None:
            raise KeyError(f"Notification record {record_id} not found")
        while record.status == NotificationStatus.PENDING and record.attempt_count < self.max_retries:
            if self.retry_delay_seconds > 0:
                await asyncio.sleep(self.retry_delay_seconds)
            record = await self.retry_notification(record.id)
        return record

    # Process one retry round across all pending notifications.
    async def retry_pending(self) -> list[NotificationRecord]:
        """Run one retry attempt for every currently pending notification."""
        results: list[NotificationRecord] = []
        for record in self.repository.list_pending():
            results.append(await self.retry_notification(record.id))
        return results


class NotificationObserver(PaymentEventObserver):
    """Observer subscribing NotificationService to both async P4 and sync P3 event buses."""

    def __init__(self, service: NotificationService, *, run_retries: bool = False) -> None:
        self.service = service
        self.run_retries = run_retries

    async def handle_event(self, event: PaymentNotificationEvent) -> None:
        """Dispatch notifications while ensuring provider failures never reverse payments."""
        try:
            await self.service.dispatch_payment_notifications(event, run_retries=self.run_retries)
        except Exception:
            logger.exception(
                "Notification dispatch failed for payment %s; payment outcome remains unchanged",
                event.payment_reference,
            )

    def handle(self, event: Any) -> None:
        """Sync handler implementing Person 3's PaymentEventListener protocol."""
        raw_type = str(getattr(event, "event_type", "")).lower()
        if raw_type in {"payment.completed", "paymentcompleted"}:
            mapped_type = PaymentEventType.PAYMENT_COMPLETED
        elif raw_type in {"payment.failed", "paymentfailed", "payment.refunded", "paymentrefunded"}:
            mapped_type = PaymentEventType.PAYMENT_FAILED
        else:
            # Unknown / Rejected events do not trigger final completion/failure receipts (FR-22).
            return

        total_amount = getattr(event, "amount", None) or getattr(event, "total_amount", 0)
        bill_amount = getattr(event, "bill_amount", None) or total_amount
        service_fee = getattr(event, "service_fee", 0)
        biller_code = getattr(event, "biller_code", "") or "paylink"
        biller_name = getattr(event, "biller_name", "") or biller_code

        notification_event = PaymentNotificationEvent(
            event_type=mapped_type,
            payment_id=event.payment_id,
            payment_reference=event.payment_reference,
            customer_id=event.customer_id,
            biller_code=biller_code,
            biller_name=biller_name,
            bill_amount=bill_amount,
            service_fee=service_fee,
            total_amount=total_amount,
            status=getattr(event, "status", "Completed"),
            failure_reason=getattr(event, "failure_reason", None),
            refunded=bool(getattr(event, "refunded", False) or "refund" in raw_type),
        )

        try:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                asyncio.run(self.handle_event(notification_event))
            else:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(asyncio.run, self.handle_event(notification_event)).result()
        except Exception:
            logger.exception(
                "Sync notification dispatch failed for payment %s; payment outcome remains unchanged",
                event.payment_reference,
            )
