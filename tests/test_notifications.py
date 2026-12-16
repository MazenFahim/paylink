"""Unit tests for NotificationService, templates, Observer pattern, and retries (Hard Case #5)."""

import asyncio
from decimal import Decimal

import httpx

from app.notifications import (
    CustomerContact,
    HttpNotificationProvider,
    InMemoryNotificationRepository,
    LoggingNotificationProvider,
    NotificationChannel,
    NotificationDeliveryError,
    NotificationObserver,
    NotificationProvider,
    NotificationService,
    NotificationStatus,
    PaymentEventBus,
    PaymentEventType,
    PaymentNotificationEvent,
    RenderedMessage,
)


class StubProvider(NotificationProvider):
    """Configurable mock provider simulating successes and transient/permanent failures."""

    def __init__(self, channel: NotificationChannel, outcomes: list[bool]) -> None:
        self.channel = channel
        self.outcomes = list(outcomes)
        self.calls: list[tuple[str, RenderedMessage]] = []

    async def send(self, recipient: str, message: RenderedMessage) -> None:
        self.calls.append((recipient, message))
        should_succeed = self.outcomes.pop(0) if self.outcomes else False
        if not should_succeed:
            raise NotificationDeliveryError(f"{self.channel.value} provider unavailable")


class StubContactLookup:
    """Mock Person 1 customer contact lookup."""

    async def get_customer_contact(self, customer_id: str) -> CustomerContact | None:
        if customer_id == "C-200":
            return CustomerContact(
                customer_id="C-200",
                phone_number="01012345678",
                push_token="push-tok-200",
                email="sara@example.com",
            )
        return None


def _completed_event(*, include_contact: bool = True) -> PaymentNotificationEvent:
    return PaymentNotificationEvent(
        event_type=PaymentEventType.PAYMENT_COMPLETED,
        payment_id="pay-1",
        payment_reference="PAY-2026-0001",
        customer_id="C-200",
        biller_code="electroco",
        biller_name="ElectroCo",
        bill_amount=Decimal("350.00"),
        service_fee=Decimal("2.50"),
        total_amount=Decimal("352.50"),
        status="Completed",
        phone_number="01012345678" if include_contact else None,
        push_token="push-tok-200" if include_contact else None,
        email="sara@example.com" if include_contact else None,
    )


def test_completed_payment_dispatches_sms_push_and_email_with_expected_template_fields() -> None:
    sms = StubProvider(NotificationChannel.SMS, [True])
    push = StubProvider(NotificationChannel.PUSH, [True])
    email = StubProvider(NotificationChannel.EMAIL, [True])
    repo = InMemoryNotificationRepository()
    service = NotificationService(
        providers={NotificationChannel.SMS: sms, NotificationChannel.PUSH: push, NotificationChannel.EMAIL: email},
        repository=repo,
        contact_lookup=StubContactLookup(),
    )

    records = asyncio.run(service.dispatch_payment_notifications(_completed_event(include_contact=False)))
    assert len(records) == 3
    assert all(r.status == NotificationStatus.DELIVERED for r in records)
    for provider in (sms, push, email):
        assert len(provider.calls) == 1
        body = provider.calls[0][1].body
        assert "PAY-2026-0001" in body
        assert "ElectroCo" in body
        assert "350.00" in body
        assert "2.50" in body
        assert "352.50" in body
        assert "Completed" in body


def test_failed_payment_template_contains_reason_and_refund_confirmation() -> None:
    sms = StubProvider(NotificationChannel.SMS, [True])
    push = StubProvider(NotificationChannel.PUSH, [True])
    service = NotificationService(providers={NotificationChannel.SMS: sms, NotificationChannel.PUSH: push})

    failed_event = PaymentNotificationEvent(
        event_type=PaymentEventType.PAYMENT_FAILED,
        payment_id="pay-2",
        payment_reference="PAY-AQ-55",
        customer_id="C-200",
        biller_code="aquaco",
        biller_name="AquaCo",
        bill_amount=Decimal("200.00"),
        service_fee=Decimal("2.50"),
        total_amount=Decimal("202.50"),
        status="Failed",
        failure_reason="Payment amount exceeds the AquaCo water bill amount (ERR_OVERPAYMENT)",
        refunded=True,
        phone_number="01012345678",
        push_token="push-tok-200",
    )

    records = asyncio.run(service.dispatch_payment_notifications(failed_event))
    assert len(records) == 2
    assert all(r.status == NotificationStatus.DELIVERED for r in records)
    assert "ERR_OVERPAYMENT" in sms.calls[0][1].body
    assert "202.50" in sms.calls[0][1].body
    assert "released" in sms.calls[0][1].body.lower()


def test_notification_retries_stop_after_three_and_mark_undelivered_hard_case_5() -> None:
    sms = StubProvider(NotificationChannel.SMS, [False, False, False, False])
    push = StubProvider(NotificationChannel.PUSH, [True])
    repo = InMemoryNotificationRepository()
    service = NotificationService(
        providers={NotificationChannel.SMS: sms, NotificationChannel.PUSH: push},
        repository=repo,
        max_retries=3,
    )

    async def run() -> None:
        records = await service.dispatch_payment_notifications(_completed_event(), run_retries=True)
        by_channel = {r.channel: r for r in records}

        # Channel failures are independent: push delivers immediately.
        assert by_channel[NotificationChannel.PUSH].status == NotificationStatus.DELIVERED
        assert by_channel[NotificationChannel.PUSH].attempt_count == 0
        assert len(push.calls) == 1

        # SMS fails initial + 3 retries -> marked undelivered, never runs a 4th retry.
        sms_rec = by_channel[NotificationChannel.SMS]
        assert sms_rec.status == NotificationStatus.UNDELIVERED
        assert sms_rec.attempt_count == 3
        assert sms_rec.total_attempts == 4
        assert "unavailable" in (sms_rec.last_error or "")
        assert len(sms.calls) == 4

        # Attempting another retry is a no-op.
        after = await service.retry_notification(sms_rec.id)
        assert after.status == NotificationStatus.UNDELIVERED
        assert len(sms.calls) == 4

    asyncio.run(run())


def test_notification_succeeds_on_second_retry_and_skips_third() -> None:
    # Initial fails, retry #1 fails, retry #2 succeeds.
    sms = StubProvider(NotificationChannel.SMS, [False, False, True, False])
    push = StubProvider(NotificationChannel.PUSH, [True])
    service = NotificationService(
        providers={NotificationChannel.SMS: sms, NotificationChannel.PUSH: push},
        max_retries=3,
    )

    async def run() -> None:
        records = await service.dispatch_payment_notifications(_completed_event(), run_retries=False)
        sms_rec = next(r for r in records if r.channel == NotificationChannel.SMS)
        assert sms_rec.status == NotificationStatus.PENDING
        assert sms_rec.attempt_count == 0

        settled = await service.retry_until_settled(sms_rec.id)
        assert settled.status == NotificationStatus.DELIVERED
        assert settled.attempt_count == 2
        assert settled.total_attempts == 3
        assert len(sms.calls) == 3

    asyncio.run(run())


def test_observer_and_event_bus_never_propagate_failures_to_payment() -> None:
    sms = StubProvider(NotificationChannel.SMS, [False, False, False, False])
    push = StubProvider(NotificationChannel.PUSH, [False, False, False, False])
    service = NotificationService(providers={NotificationChannel.SMS: sms, NotificationChannel.PUSH: push}, max_retries=3)

    bus = PaymentEventBus()
    bus.subscribe(NotificationObserver(service, run_retries=True))

    # Even if providers fail completely, publishing the event never raises.
    asyncio.run(bus.publish(_completed_event()))
    records = service.repository.list_by_payment("PAY-2026-0001")
    assert len(records) == 2
    assert all(r.status == NotificationStatus.UNDELIVERED for r in records)


def test_unknown_payment_event_does_not_send_final_receipt() -> None:
    sms = StubProvider(NotificationChannel.SMS, [True])
    push = StubProvider(NotificationChannel.PUSH, [True])
    service = NotificationService(providers={NotificationChannel.SMS: sms, NotificationChannel.PUSH: push})
    bus = PaymentEventBus()
    bus.subscribe(NotificationObserver(service))

    unknown_event = PaymentNotificationEvent(
        event_type=PaymentEventType.PAYMENT_UNKNOWN,
        payment_id="pay-unk",
        payment_reference="PAY-UNK-1",
        customer_id="C-200",
        biller_code="electroco",
        biller_name="ElectroCo",
        bill_amount=Decimal("350.00"),
        service_fee=Decimal("2.50"),
        total_amount=Decimal("352.50"),
        status="Unknown",
        phone_number="01012345678",
        push_token="push-tok-200",
    )

    asyncio.run(bus.publish(unknown_event))
    assert len(sms.calls) == 0
    assert len(push.calls) == 0


def test_retry_pending_and_http_logging_providers() -> None:
    sms = StubProvider(NotificationChannel.SMS, [False, True])
    push = LoggingNotificationProvider(NotificationChannel.PUSH)
    service = NotificationService(
        providers={NotificationChannel.SMS: sms, NotificationChannel.PUSH: push},
        max_retries=3,
    )

    async def run() -> None:
        records = await service.dispatch_payment_notifications(_completed_event(), run_retries=False)
        pending = [r for r in records if r.status == NotificationStatus.PENDING]
        assert len(pending) == 1
        retried = await service.retry_pending()
        assert len(retried) == 1
        assert retried[0].status == NotificationStatus.DELIVERED

        def ok_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ok": True})

        async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
            http_provider = HttpNotificationProvider(
                NotificationChannel.EMAIL,
                "http://notify.local/send",
                http_client=client,
            )
            await http_provider.send(
                "sara@example.com",
                RenderedMessage(channel=NotificationChannel.EMAIL, subject="Receipt", body="Paid"),
            )

    asyncio.run(run())
