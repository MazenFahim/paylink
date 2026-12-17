"""Domain exceptions for Person 3 (Payment Processing)."""


class PaymentDomainError(Exception):
    """Base exception for all payment processing errors."""


class PaymentNotFoundError(PaymentDomainError):
    """Raised when a payment_id or payment_reference does not exist."""


class InvalidStateTransitionError(PaymentDomainError):
    """Raised when attempting a forbidden payment state transition."""


class IdempotencyConflictError(PaymentDomainError):
    """Raised if an idempotency key is reused with different payment parameters."""


class UnauthorizedRefundActionError(PaymentDomainError):
    """Raised when a customer attempts to request a refund for another customer's payment."""
