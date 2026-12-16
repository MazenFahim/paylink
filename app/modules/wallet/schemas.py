""" Pydantic request/response schemas for Person 1 (Accounts & Wallet). """

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.contracts.interfaces import AccountStatus, VerificationLevel


# ---------------------------------------------------------------------------
# Customer registration request & response schemas
# ---------------------------------------------------------------------------

class CustomerCreateRequest(BaseModel):
    """Payload to register a new customer (automatically gets a Wallet)."""

    full_name: str = Field(..., min_length=2, max_length=100)
    mobile_number: str = Field(..., min_length=10, max_length=20)
    email: EmailStr
    national_id: str = Field(..., min_length=14, max_length=14)
    password: str = Field(..., min_length=6)
    verification_level: VerificationLevel = VerificationLevel.BASIC
    push_token: str | None = Field(default=None, max_length=255)


class CustomerResponse(BaseModel):
    """Public customer profile returned by the API (never exposes password_hash!)."""

    model_config = ConfigDict(from_attributes=True)

    customer_id: str
    full_name: str
    mobile_number: str
    email: str
    verification_level: VerificationLevel
    status: AccountStatus
    daily_payment_limit: Decimal
    wallet_id: str | None = None
    push_token: str | None = None


# ---------------------------------------------------------------------------
# Wallet top-up, balance, and ledger entry schemas
# ---------------------------------------------------------------------------

class TopUpRequest(BaseModel):
    amount: Decimal = Field(..., gt=0, decimal_places=2)
    reference: str = Field("")
    description: str | None = None
    source: Literal["card", "agent_cash"] = "card"
    card_token: str | None = None
    agent_id: str | None = None


class CustomerBlockRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)
    actor_id: str = Field(default="support", min_length=1)


class AgentCreateRequest(BaseModel):
    customer_id: str = Field(..., min_length=1)
    terminal_id: str = Field(..., min_length=1, max_length=50)
    shop_name: str | None = Field(default=None, max_length=100)


class AgentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    agent_id: str
    customer_id: str
    terminal_id: str
    shop_name: str | None = None
    wallet_id: str | None = None


class WalletBalanceResponse(BaseModel):
    wallet_id: str
    available_balance: Decimal
    held_balance: Decimal
    currency: str = "EGP"

class LedgerEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    entry_id: str
    wallet_id: str
    amount: Decimal
    balance_bucket: str
    entry_type: str
    related_reference: str
    description: str | None = None
    created_at: datetime
