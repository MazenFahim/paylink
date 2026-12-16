"""Domain exceptions for Person 1 (Accounts & Wallet)."""


class WalletDomainError(Exception):
    """Base exception for all wallet and account errors."""


class CustomerNotFoundError(WalletDomainError):
    """Raised when a customer_id does not exist."""


class WalletNotFoundError(WalletDomainError):
    """Raised when a wallet_id does not exist."""


class InsufficientFundsError(WalletDomainError):
    """Raised when available balance is lower than the requested hold amount."""


class InvalidAmountError(WalletDomainError):
    """Raised when an amount is zero or negative."""


class HoldNotFoundError(WalletDomainError):
    """Raised when trying to capture or release a hold that does not exist."""


class HoldAlreadyProcessedError(WalletDomainError):
    """Raised when a hold for a payment_id was already captured or released."""


class AccountBlockedError(WalletDomainError):
    """Raised when a blocked or suspended account attempts a wallet operation."""


class DuplicateCustomerError(WalletDomainError):
    """Raised when registration reuses an already-registered mobile, email, or national ID."""


class CardDeclinedError(WalletDomainError):
    """Raised when a simulated card top-up is declined."""


class AgentNotFoundError(WalletDomainError):
    """Raised when an agent_id does not exist."""
