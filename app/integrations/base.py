from abc import ABC, abstractmethod

from app.integrations.contracts import (
    BillerNotRegisteredError,
    BillerPaymentRequest,
    BillerPaymentResponse,
    BillerStatusResponse,
    BillInquiryRequest,
    BillInquiryResponse,
)


# Abstract base class defining the unified contract for every biller adapter.
class BillerAdapter(ABC):
    biller_code: str
    @abstractmethod
    async def inquire_bill(self, request: BillInquiryRequest) -> BillInquiryResponse:
        pass
    @abstractmethod
    async def submit_payment(self, request: BillerPaymentRequest) -> BillerPaymentResponse:
        pass
    @abstractmethod
    async def check_status(self, payment_reference: str) -> BillerStatusResponse:
        pass

# Registry enabling new billers to be plugged in without modifying other modules.
class BillerAdapterRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, BillerAdapter] = {}
    def register(self, adapter: BillerAdapter, biller_code: str | None = None) -> None:
        key = (biller_code or adapter.biller_code).strip().lower()
        if not key:
            raise ValueError("Biller code cannot be empty")
        self._adapters[key] = adapter

    def get(self, biller_code: str) -> BillerAdapter:
        key = biller_code.strip().lower()
        adapter = self._adapters.get(key)
        if adapter is None:
            raise BillerNotRegisteredError(f"No biller adapter registered for '{biller_code}'")
        return adapter

    def has(self, biller_code: str) -> bool:
        return biller_code.strip().lower() in self._adapters

    def list_registered(self) -> list[str]:
        return sorted(self._adapters.keys())
