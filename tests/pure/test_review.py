"""Chapter 3: reviews, limits, holds, and exits that wait for a running tool."""

from datetime import datetime, timedelta, timezone

import pytest
from livekit.agents import Agent

from shared import company_config, review
from shared.state import CallState
from shared.tool_result import refuse, result, run_tool


class FakeSession:
    """Just enough of AgentSession for request_exit."""

    def __init__(self):
        self.updated_to = None
        self.interrupted = False

    def interrupt(self, *, force=False):
        self.interrupted = True

    def update_agent(self, agent):
        self.updated_to = agent


class StubTransfer(Agent):
    def __init__(self, reason: str):
        super().__init__(instructions="stub")
        self.reason = reason


class StubClosing(Agent):
    def __init__(self, ended_by: str):
        super().__init__(instructions="stub")
        self.ended_by = ended_by


@pytest.fixture
def state():
    review.set_exit_factories(
        transfer=lambda state, reason: StubTransfer(reason),
        closing=lambda state, ended_by: StubClosing(ended_by),
    )
    return CallState(call_id="t", company=company_config.load("harborview"))


@pytest.fixture
def clock():
    """A clock the test can move. Restored afterwards."""
    current = [datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)]
    review.set_clock(lambda: current[0])

    def advance(seconds: float):
        current[0] += timedelta(seconds=seconds)

    yield advance
    review.set_clock(lambda: datetime.now(timezone.utc))


# --- Reviews ---


def test_review_is_not_approved_on_the_same_turn(state):
    state.user_turn = 3
    review.stamp_review(state, "phone", "3035550142")
    assert not review.is_approved(state, "phone", "3035550142")


def test_review_is_approved_on_a_later_turn_with_the_same_value(state):
    state.user_turn = 3
    review.stamp_review(state, "phone", "3035550142")
    state.user_turn = 4
    assert review.is_approved(state, "phone", "3035550142")


def test_review_goes_stale_when_the_value_changes(state):
    review.stamp_review(state, "zip", "80202")
    state.user_turn = 1
    assert not review.is_approved(state, "zip", "80203")


def test_hearing_the_same_value_again_is_not_counted(state):
    for _ in range(10):
        assert review.stamp_review(state, "zip", "80202") is False
    assert "readback:zip" not in state.attempts


def test_fourth_corrected_read_back_hits_the_limit(state):
    assert review.stamp_review(state, "zip", "80201") is False  # first read-back: not counted
    assert review.stamp_review(state, "zip", "80202") is False  # repeat 1
    assert review.stamp_review(state, "zip", "80203") is False  # repeat 2
    assert review.stamp_review(state, "zip", "80204") is False  # repeat 3
    assert review.stamp_review(state, "zip", "80205") is True  # refused


# --- Attempts ---


def test_register_attempt_reaches_the_default_limit_on_the_third(state):
    assert [review.register_attempt(state, "zip") for _ in range(3)] == [False, False, True]


def test_cannot_provide_limit_is_two(state):
    assert [review.register_attempt(state, "cannot:member_id") for _ in range(2)] == [False, True]


# --- No progress ---


def test_nudge_on_the_fourth_message_and_exit_on_the_seventh(state):
    actions = [review.on_user_message(state) for _ in range(7)]
    assert actions == [None, None, None, "nudge", None, None, "exit"]
    assert state.user_turn == 7


def test_progress_resets_the_count(state):
    for _ in range(5):
        review.on_user_message(state)
    state.stalled_turns = 0  # what a successful tool does
    assert review.on_user_message(state) is None


# --- Holds and silence ---


def test_hold_puts_off_check_ins_until_it_runs_out(state, clock):
    assert review.start_hold(state, "insurance")
    clock(60)
    assert review.on_user_away(state) == "hold"
    clock(31)
    assert review.on_user_away(state) == "check_in"


def test_a_caller_message_ends_the_hold(state, clock):
    review.start_hold(state, "insurance")
    review.on_user_message(state)
    assert state.hold_until is None


def test_fourth_hold_is_refused(state, clock):
    assert [review.start_hold(state, "insurance") for _ in range(4)] == [True, True, True, False]


def test_three_check_ins_then_exit(state, clock):
    assert [review.on_user_away(state) for _ in range(4)] == ["check_in", "check_in", "check_in", "exit"]


def test_silence_after_booking_goes_straight_to_goodbye(state, clock):
    state.appointment.booked_window_id = "d0-w1"
    assert review.on_user_away(state) == "goodbye"


# --- Exits ---


def test_request_exit_hands_off_to_transfer(state):
    session = FakeSession()
    assert review.request_exit(state, session, "no_response") is True
    assert isinstance(session.updated_to, StubTransfer)
    assert session.interrupted
    assert state.outcome.reason == "no_response"


def test_request_exit_after_booking_is_a_goodbye_not_a_transfer(state):
    state.appointment.booked_window_id = "d0-w1"
    session = FakeSession()
    review.request_exit(state, session, "no_response")
    assert isinstance(session.updated_to, StubClosing)
    assert session.updated_to.ended_by == "limit"


def test_request_exit_waits_for_a_running_tool(state):
    session = FakeSession()
    state.tools_running = 1
    assert review.request_exit(state, session, "unable_to_collect") is False
    assert session.updated_to is None
    assert state.pending_exit == "unable_to_collect"


def test_only_one_exit_ever_happens(state):
    session = FakeSession()
    review.request_exit(state, session, "no_response")
    session.updated_to = None
    assert review.request_exit(state, session, "unable_to_collect") is False
    assert session.updated_to is None


# --- The tool wrapper ---


async def test_a_tool_that_raises_returns_the_transfer_agent(state):
    async def boom():
        raise RuntimeError("database on fire")

    out = await run_tool(state, "record_phone", {}, boom)
    assert isinstance(out, StubTransfer)
    assert out.reason == "backend_error"
    assert state.tools_running == 0


async def test_pending_exit_replaces_the_tool_result(state):
    session = FakeSession()

    async def slow_tool():
        review.request_exit(state, session, "no_response")  # a listener fires mid-tool
        return result(next_action="continue")

    out = await run_tool(state, "save", {}, slow_tool)
    assert isinstance(out, StubTransfer)
    assert out.reason == "no_response"
    assert state.pending_exit is None


async def test_a_tools_own_handoff_beats_a_pending_exit(state):
    session = FakeSession()
    own = StubClosing("goodbye")

    async def tool():
        review.request_exit(state, session, "no_response")
        return own

    assert await run_tool(state, "finish", {}, tool) is own
    assert state.pending_exit is None


async def test_success_resets_stalled_turns_but_a_refusal_does_not(state):
    async def good():
        return result()

    async def bad():
        return refuse("invalid_zip", "five digits")

    state.stalled_turns = 3
    await run_tool(state, "bad", {}, bad)
    assert state.stalled_turns == 3
    await run_tool(state, "good", {}, good)
    assert state.stalled_turns == 0


async def test_note_tools_do_not_reset_stalled_turns(state):
    async def note():
        return result()

    state.stalled_turns = 3
    await run_tool(state, "note_for_later", {}, note, progress=False)
    assert state.stalled_turns == 3


def test_result_rejects_an_unknown_next_action():
    with pytest.raises(ValueError):
        result(next_action="do_a_dance")