"""FastAPI HTTP endpoints for Person 1 (Accounts & Wallet).

Think of APIRouter like a Gin RouterGroup (`r.Group("/api/v1")`),
and `Depends(get_db)` like dependency injection that opens/closes a DB session per request.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.modules.wallet.exceptions import (
    AccountBlockedError,
    InvalidAmountError,
    WalletNotFoundError,
)
from app.modules.wallet.schemas import (
    CustomerCreateRequest,
    CustomerResponse,
    LedgerEntryResponse,
    TopUpRequest,
    WalletBalanceResponse,
)
from app.modules.wallet.service import WalletService

router = APIRouter(tags=["Accounts & Wallet"])


# ---------------------------------------------------------------------------
# Register Customer & Create Wallet
# ---------------------------------------------------------------------------

@router.post("/customers", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
def create_customer(
    payload: CustomerCreateRequest,
    db: Session = Depends(get_db),
) -> CustomerResponse:
    """Create a new customer account and automatically open their EGP wallet."""
    service = WalletService(db)
    user, wallet = service.create_customer(payload)
    return CustomerResponse(
        customer_id=user.customer_id,
        full_name=user.full_name,
        mobile_number=user.mobile_number,
        email=user.email,
        verification_level=user.verification_level,
        status=user.status,
        daily_payment_limit=user.daily_payment_limit,
        wallet_id=wallet.wallet_id,
    )


# ---------------------------------------------------------------------------
# Wallet endpoints: balance, top-up, and ledger history
# ---------------------------------------------------------------------------

@router.get("/wallets/{wallet_id}/balance", response_model=WalletBalanceResponse)
def get_wallet_balance(
    wallet_id: str,
    db: Session = Depends(get_db),
) -> WalletBalanceResponse:
    """Return current AVAILABLE and HELD balances computed from the append-only ledger."""
    try:
        balance = WalletService(db).get_balance(wallet_id)
    except WalletNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return WalletBalanceResponse(
        wallet_id=balance.wallet_id,
        available_balance=balance.available_balance,
        held_balance=balance.held_balance,
        currency=balance.currency,
    )


@router.post("/wallets/{wallet_id}/top-up", response_model=WalletBalanceResponse)
def top_up_wallet(
    wallet_id: str,
    payload: TopUpRequest,
    db: Session = Depends(get_db),
) -> WalletBalanceResponse:
    """Credit funds to a wallet's AVAILABLE bucket and return the updated balance."""
    try:
        balance = WalletService(db).top_up(
            wallet_id=wallet_id,
            amount=payload.amount,
            reference=payload.reference,
            description=payload.description,
        )
    except WalletNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (InvalidAmountError, AccountBlockedError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return WalletBalanceResponse(
        wallet_id=balance.wallet_id,
        available_balance=balance.available_balance,
        held_balance=balance.held_balance,
        currency=balance.currency,
    )


@router.get("/wallets/{wallet_id}/ledger", response_model=list[LedgerEntryResponse])
def get_wallet_ledger(
    wallet_id: str,
    db: Session = Depends(get_db),
) -> list[LedgerEntryResponse]:
    """Return chronological money-movement ledger entries for a wallet."""
    try:
        # FastAPI + ConfigDict(from_attributes=True) converts SQLAlchemy ORM rows to JSON
        return WalletService(db).get_ledger_entries(wallet_id)
    except WalletNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
