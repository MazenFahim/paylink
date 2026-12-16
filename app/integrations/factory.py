"""Factory helpers and Person 3 bridge for PayLink biller adapters."""

import asyncio
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, TypeVar

import httpx

from app.core.config import Settings, settings as default_settings
from app.integrations.aquaco import AquaCoAdapter
from app.integrations.base import BillerAdapterRegistry
from app.integrations.contracts import (
    BillerIntegrationError,
    BillerPaymentRequest,
    BillerStatus,
    BillInquiryRequest,
)
from app.integrations.electroco import ElectroCoAdapter
from app.integrations.topupnet import TopUpNetAdapter

_T = TypeVar("_T")


def _run_async(coro: Coroutine[Any, Any, _T]) -> _T:
    """Run an async adapter coroutine safely from synchronous FastAPI/SQLAlchemy services."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


@dataclass(frozen=True)
class _FallbackBillerResult:
    status: Any
    biller_reference: str | None = None
    reason: str | None = None


# Build the default adapter registry from application configuration.
def create_default_biller_registry(
    app_settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> BillerAdapterRegistry:
    """Instantiate and register ElectroCo, AquaCo, and TopUpNet adapters."""
    cfg = app_settings or default_settings
    registry = BillerAdapterRegistry()
    registry.register(
        ElectroCoAdapter(
            base_url=cfg.electroco_base_url,
            api_version=cfg.electroco_api_version,
            signing_secret=cfg.electroco_signing_secret,
            timeout_seconds=cfg.biller_timeout_seconds,
            http_client=http_client,
        )
    )
    registry.register(
        AquaCoAdapter(
            base_url=cfg.aquaco_base_url,
            timeout_seconds=cfg.biller_timeout_seconds,
            http_client=http_client,
        )
    )
    registry.register(
        TopUpNetAdapter(
            base_url=cfg.topupnet_base_url,
            callback_url=cfg.topupnet_callback_url,
            timeout_seconds=cfg.biller_timeout_seconds,
            http_client=http_client,
        )
    )
    return registry


class BillerAdapterBridge:
    """Synchronous bridge implementing Person 3's BillerAdapterProtocol via Person 4's registry."""

    _SERVICE_ALIASES: dict[str, tuple[str, str, str]] = {
        "electroco": ("electroco", "electricity", "meter_number"),
        "electricity": ("electroco", "electricity", "meter_number"),
        "aquaco": ("aquaco", "water", "account_number"),
        "water": ("aquaco", "water", "account_number"),
        "topupnet": ("topupnet", "mobile_topup", "phone_number"),
        "mobile_topup": ("topupnet", "mobile_topup", "phone_number"),
    }

    def __init__(self, registry: BillerAdapterRegistry, db: Any = None) -> None:
        self.registry = registry
        self.db = db

    def _resolve_target(self, service_id: str) -> tuple[str, str, str]:
        """Resolve service_id (UUID, service_code, or alias) into (biller_code, service_code, input_field)."""
        if self.db is not None:
            try:
                from app.models.business_rules import Biller, BillerService

                service = (
                    self.db.query(BillerService)
                    .filter(BillerService.service_id == service_id)
                    .first()
                )
                if service is None:
                    service = (
                        self.db.query(BillerService)
                        .filter(BillerService.service_code == service_id.strip().lower())
                        .first()
                    )
                if service is None:
                    normalized = service_id.strip().lower().split("-")[0]
                    service = (
                        self.db.query(BillerService)
                        .join(Biller)
                        .filter(Biller.biller_code == normalized)
                        .first()
                    )
                if service is not None:
                    return (
                        service.biller.biller_code.strip().lower(),
                        service.service_code,
                        service.required_input_field,
                    )
            except ImportError:
                pass

        key = service_id.strip().lower()
        for alias, target in self._SERVICE_ALIASES.items():
            if key == alias or key.startswith(alias):
                return target
        return (key.split("-")[0], key, "meter_number")

    @staticmethod
    def _to_outcome_dto(
        status: BillerStatus,
        biller_reference: str | None,
        reason: str | None,
    ) -> Any:
        if status == BillerStatus.CONFIRMED:
            mapped_name = "CONFIRMED"
        elif status == BillerStatus.PENDING:
            mapped_name = "PENDING"
        elif status in (BillerStatus.FAILED, BillerStatus.NOT_FOUND):
            mapped_name = "REFUSED"
        else:
            mapped_name = "TIMEOUT"

        try:
            from app.contracts.interfaces import BillerOutcomeStatus, BillerPaymentResultDTO

            return BillerPaymentResultDTO(
                status=BillerOutcomeStatus(mapped_name),
                biller_reference=biller_reference,
                reason=reason,
            )
        except ImportError:
            return _FallbackBillerResult(
                status=mapped_name,
                biller_reference=biller_reference,
                reason=reason,
            )

    def inquire_bill(self, service_id: str, target_input: str) -> Decimal:
        """Query the external biller for the customer's outstanding bill amount."""
        biller_code, service_code, input_field = self._resolve_target(service_id)
        adapter = self.registry.get(biller_code)
        try:
            response = _run_async(
                adapter.inquire_bill(
                    BillInquiryRequest(
                        biller_code=biller_code,
                        service_code=service_code,
                        customer_inputs={input_field: target_input},
                    )
                )
            )
        except BillerIntegrationError as exc:
            raise ValueError(exc.message) from exc
        return response.bill_amount

    def submit_payment(
        self,
        service_id: str,
        payment_reference: str,
        target_input: str,
        bill_amount: Decimal,
    ) -> Any:
        """Submit payment via the resolved BillerAdapter and return Person 3's normalized DTO."""
        biller_code, service_code, input_field = self._resolve_target(service_id)
        adapter = self.registry.get(biller_code)
        response = _run_async(
            adapter.submit_payment(
                BillerPaymentRequest(
                    payment_id=payment_reference,
                    payment_reference=payment_reference,
                    biller_code=biller_code,
                    service_code=service_code,
                    amount=bill_amount,
                    customer_inputs={input_field: target_input},
                    idempotency_key=payment_reference,
                )
            )
        )
        return self._to_outcome_dto(
            response.status,
            response.biller_tx_id,
            response.error_message,
        )

    def query_payment_status(self, service_id: str, payment_reference: str) -> Any:
        """Re-query an Unknown payment's status at the external biller."""
        biller_code, _, _ = self._resolve_target(service_id)
        adapter = self.registry.get(biller_code)
        response = _run_async(adapter.check_status(payment_reference))
        return self._to_outcome_dto(
            response.status,
            response.biller_tx_id,
            response.error_message,
        )
