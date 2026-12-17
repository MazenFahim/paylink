"""Unit tests for Person 3 Payment State Machine (State Pattern)."""

import pytest

from app.modules.payments.exceptions import InvalidStateTransitionError
from app.modules.payments.state_machine import (
    PaymentStatus,
    get_state,
    validate_transition,
)


def test_happy_path_transitions() -> None:
    assert validate_transition(PaymentStatus.INITIATED, PaymentStatus.FUNDS_HELD) == PaymentStatus.FUNDS_HELD
    assert validate_transition(PaymentStatus.FUNDS_HELD, PaymentStatus.SENT_TO_BILLER) == PaymentStatus.SENT_TO_BILLER
    assert validate_transition(PaymentStatus.SENT_TO_BILLER, PaymentStatus.COMPLETED) == PaymentStatus.COMPLETED


def test_timeout_unknown_and_recovery_transitions() -> None:
    assert validate_transition(PaymentStatus.SENT_TO_BILLER, PaymentStatus.UNKNOWN) == PaymentStatus.UNKNOWN
    assert validate_transition(PaymentStatus.UNKNOWN, PaymentStatus.COMPLETED) == PaymentStatus.COMPLETED
    assert validate_transition(PaymentStatus.UNKNOWN, PaymentStatus.FAILED) == PaymentStatus.FAILED
    assert validate_transition(PaymentStatus.FAILED, PaymentStatus.REFUNDED) == PaymentStatus.REFUNDED


def test_crucial_rule_unknown_cannot_jump_directly_to_refunded() -> None:
    """Brief Section 2.5: Unknown -> Refunded is STRICTLY FORBIDDEN."""
    with pytest.raises(InvalidStateTransitionError):
        validate_transition(PaymentStatus.UNKNOWN, PaymentStatus.REFUNDED)


def test_final_states_are_immutable() -> None:
    for final_status in (PaymentStatus.COMPLETED, PaymentStatus.REJECTED, PaymentStatus.REFUNDED):
        state = get_state(final_status)
        assert state.is_final is True
        for target in PaymentStatus:
            with pytest.raises(InvalidStateTransitionError):
                validate_transition(final_status, target)


def test_cannot_skip_hold_step() -> None:
    """Cannot send to biller without holding funds first."""
    with pytest.raises(InvalidStateTransitionError):
        validate_transition(PaymentStatus.INITIATED, PaymentStatus.SENT_TO_BILLER)
