"""Chapter 4: what Transfer is told to say, for each reason (architecture 9.5)."""

import pytest

from agents.transfer.prompts import REASON_GUIDANCE, closing_instruction
from shared import company_config
from shared.state import CallState


@pytest.fixture
def state():
    return CallState(call_id="t", company=company_config.load("harborview"))


@pytest.mark.parametrize("reason", sorted(REASON_GUIDANCE))
def test_ordinary_reason_has_guidance_transfer_and_goodbye(state, reason):
    state.outcome.reason = reason
    text = closing_instruction(state)
    assert REASON_GUIDANCE[reason] in text
    assert state.company.closing.transfer in text
    assert state.company.closing.goodbye in text


def test_emergency_is_goodbye_only(state):
    state.outcome.reason = "emergency"
    text = closing_instruction(state)
    assert state.company.closing.goodbye in text
    assert state.company.closing.transfer not in text  # no promise of follow-up after "call 911"


def test_offboarding_reason_says_nothing(state):
    state.outcome.reason = "self_harm"
    assert closing_instruction(state) is None


def test_booked_visit_is_never_described_as_cancelled(state):
    state.outcome.status = "booked"
    state.outcome.reason = "human_requested"
    text = closing_instruction(state)
    assert "booked as agreed" in text
    assert REASON_GUIDANCE["human_requested"] not in text


def test_emergency_wins_over_booked(state):
    state.outcome.status = "booked"
    state.outcome.reason = "emergency"
    assert state.company.closing.transfer not in closing_instruction(state)


def test_unknown_reason_falls_back(state):
    state.outcome.reason = "something_new"
    assert REASON_GUIDANCE["backend_error"] in closing_instruction(state)