"""Notification delivery provider abstractions and HTTP/logging implementations."""

import logging
from abc import ABC, abstractmethod

import httpx

from app.notifications.templates import NotificationChannel, RenderedMessage

logger = logging.getLogger(__name__)


class NotificationDeliveryError(Exception):
    """Raised by a NotificationProvider when delivery fails."""


class NotificationProvider(ABC):
    """Abstract provider interface for sending a rendered message over one channel."""

    channel: NotificationChannel

    @abstractmethod
    async def send(self, recipient: str, message: RenderedMessage) -> None:
        """Deliver a message to a single recipient or raise NotificationDeliveryError."""


# Safe local provider used when no external SMS/Push/Email gateway URL is configured.
class LoggingNotificationProvider(NotificationProvider):
    """Local provider that records dispatched notifications via structured logging."""

    def __init__(self, channel: NotificationChannel) -> None:
        self.channel = channel

    async def send(self, recipient: str, message: RenderedMessage) -> None:
        """Log notification dispatch locally without external network calls."""
        if not recipient.strip():
            raise NotificationDeliveryError(f"Empty {self.channel.value} recipient")
        logger.info(
            "Dispatched %s notification to %s: %s",
            self.channel.value,
            recipient,
            message.body,
        )


# HTTP webhook provider for real or mock external notification gateways.
class HttpNotificationProvider(NotificationProvider):
    """Provider that posts notification payloads to a configured HTTP gateway."""

    def __init__(
        self,
        channel: NotificationChannel,
        endpoint_url: str,
        *,
        timeout_seconds: float = 5.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.channel = channel
        self.endpoint_url = endpoint_url
        self.timeout_seconds = timeout_seconds
        self.http_client = http_client

    async def send(self, recipient: str, message: RenderedMessage) -> None:
        """POST notification payload to the external provider endpoint."""
        payload = {
            "channel": self.channel.value,
            "recipient": recipient,
            "subject": message.subject,
            "body": message.body,
        }
        try:
            if self.http_client is not None:
                response = await self.http_client.post(
                    self.endpoint_url,
                    json=payload,
                    timeout=httpx.Timeout(self.timeout_seconds),
                )
            else:
                async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout_seconds)) as client:
                    response = await client.post(self.endpoint_url, json=payload)
        except httpx.HTTPError as exc:
            raise NotificationDeliveryError(f"{self.channel.value} provider error: {exc}") from exc

        if response.status_code >= 400:
            raise NotificationDeliveryError(
                f"{self.channel.value} provider returned HTTP {response.status_code}"
            )
