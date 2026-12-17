"""State Pattern for the Payment Lifecycle (Person 3).

Matches Phase 1 `docs/design/payment_state_diagram.puml` verbatim:

    Initiated    --> FundsHeld, Rejected
    FundsHeld    --> SentToBiller
    SentToBiller --> Completed, Failed, Unknown
    Unknown      --> Completed, Failed      (NEVER directly to Refunded!)
    Failed       --> Refunded
    Completed    --> (FINAL - immutable)
    Rejected     --> (FINAL - immutable)
    Refunded     --> (FINAL - immutable)
"""

from abc import ABC, abstractmethod
from enum import Enum

from app.modules.payments.exceptions import InvalidStateTransitionError


class PaymentStatus(str, Enum):
    """Canonical payment lifecycle states."""

    INITIATED = "Initiated"
    FUNDS_HELD = "FundsHeld"
    SENT_TO_BILLER = "SentToBiller"
    UNKNOWN = "Unknown"
    FAILED = "Failed"
    COMPLETED = "Completed"
    REJECTED = "Rejected"
    REFUNDED = "Refunded"


class PaymentState(ABC):
    """Abstract base state in the State Pattern."""

    @property
    @abstractmethod
    def status(self) -> PaymentStatus:
        """The enum status represented by this state."""

    @property
    @abstractmethod
    def allowed_next_states(self) -> frozenset[PaymentStatus]:
        """Set of statuses this state is legally allowed to transition into."""

    @property
    def is_final(self) -> bool:
        """Final states have no outgoing transitions and are permanently immutable."""
        return len(self.allowed_next_states) == 0

    def can_transition_to(self, target: PaymentStatus) -> bool:
        return target in self.allowed_next_states


class InitiatedState(PaymentState):
    """Transient entry state awaiting validation, fraud checks, and wallet hold."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.INITIATED

    @property
    def allowed_next_states(self) -> frozenset[PaymentStatus]:
        return frozenset({PaymentStatus.FUNDS_HELD, PaymentStatus.REJECTED})


class FundsHeldState(PaymentState):
    """Total amount is locked in the wallet's HELD bucket; ready to call the biller."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.FUNDS_HELD

    @property
    def allowed_next_states(self) -> frozenset[PaymentStatus]:
        return frozenset({PaymentStatus.SENT_TO_BILLER})


class SentToBillerState(PaymentState):
    """Payment request dispatched to the biller adapter with a 10.0s timeout."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.SENT_TO_BILLER

    @property
    def allowed_next_states(self) -> frozenset[PaymentStatus]:
        return frozenset({PaymentStatus.COMPLETED, PaymentStatus.FAILED, PaymentStatus.UNKNOWN})


class UnknownState(PaymentState):
    """Biller did not answer within timeout; funds remain HELD until confirmed or refused.

    Crucial business rule: direct transition Unknown -> Refunded is strictly FORBIDDEN.
    """

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.UNKNOWN

    @property
    def allowed_next_states(self) -> frozenset[PaymentStatus]:
        return frozenset({PaymentStatus.COMPLETED, PaymentStatus.FAILED})


class FailedState(PaymentState):
    """Biller definitively refused payment; pending release of held funds."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.FAILED

    @property
    def allowed_next_states(self) -> frozenset[PaymentStatus]:
        return frozenset({PaymentStatus.REFUNDED})


class CompletedState(PaymentState):
    """Final state: biller confirmed payment and held funds were captured."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.COMPLETED

    @property
    def allowed_next_states(self) -> frozenset[PaymentStatus]:
        return frozenset()


class RejectedState(PaymentState):
    """Final state: validation, fraud check, or balance check failed before holding funds."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.REJECTED

    @property
    def allowed_next_states(self) -> frozenset[PaymentStatus]:
        return frozenset()


class RefundedState(PaymentState):
    """Final state: held funds were released back to the customer's AVAILABLE balance."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.REFUNDED

    @property
    def allowed_next_states(self) -> frozenset[PaymentStatus]:
        return frozenset()


_STATE_REGISTRY: dict[PaymentStatus, PaymentState] = {
    PaymentStatus.INITIATED: InitiatedState(),
    PaymentStatus.FUNDS_HELD: FundsHeldState(),
    PaymentStatus.SENT_TO_BILLER: SentToBillerState(),
    PaymentStatus.UNKNOWN: UnknownState(),
    PaymentStatus.FAILED: FailedState(),
    PaymentStatus.COMPLETED: CompletedState(),
    PaymentStatus.REJECTED: RejectedState(),
    PaymentStatus.REFUNDED: RefundedState(),
}


def get_state(status: PaymentStatus | str) -> PaymentState:
    """Return the concrete PaymentState instance for a given status."""
    resolved = PaymentStatus(status)
    return _STATE_REGISTRY[resolved]


def validate_transition(
    current_status: PaymentStatus | str,
    target_status: PaymentStatus | str,
) -> PaymentStatus:
    """Validate that `current_status -> target_status` is permitted by the State Pattern."""
    state = get_state(current_status)
    target = PaymentStatus(target_status)
    if not state.can_transition_to(target):
        raise InvalidStateTransitionError(
            f"Forbidden transition: {state.status.value} -> {target.value}"
        )
    return target
