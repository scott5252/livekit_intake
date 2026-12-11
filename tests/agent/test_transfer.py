"""Chapter 4: Transfer sets the outcome, speaks once (or not at all) and ends the call."""

import asyncio

import pytest

from agents.closing.agent import ClosingAgent
from agents.transfer.agent import TransferAgent

from .conftest import assistant_messages, make_state, open_session

pytestmark = pytest.mark.agent


async def _run_to_end(agent, session) -> None:
    await session.start(agent)
    await asyncio.wait_for(agent.closed.wait(), timeout=30)


async def test_transfer_explains_and_ends_the_call(ended):
    state = make_state()
    state.outcome.reason = "out_of_area"
    async with open_session(state) as session:
        await _run_to_end(TransferAgent(state.company), session)
        said = assistant_messages(session)

    assert state.outcome.status == "transferred"
    assert state.outcome.ended_by == "transfer_stub"
    assert len(ended) == 1
    assert len(said) == 1 and said[0].strip()


async def test_transfer_says_nothing_after_a_safety_script(ended):
    state = make_state()
    state.outcome.status = "offboarded"
    state.outcome.reason = "self_harm"
    async with open_session(state) as session:
        await _run_to_end(TransferAgent(state.company), session)
        said = assistant_messages(session)

    assert said == []
    assert state.outcome.status == "offboarded"  # not overwritten
    assert len(ended) == 1


async def test_transfer_never_overwrites_booked(ended):
    state = make_state()
    state.outcome.status = "booked"
    state.appointment.booked_window_id = "d0-w1"
    state.outcome.reason = "human_requested"
    async with open_session(state) as session:
        await _run_to_end(TransferAgent(state.company), session)

    assert state.outcome.status == "booked"


async def test_closing_says_goodbye_and_ends_the_call(ended):
    state = make_state()
    state.outcome.status = "booked"
    async with open_session(state) as session:
        await _run_to_end(ClosingAgent(state.company, "goodbye"), session)
        said = assistant_messages(session)

    assert state.outcome.ended_by == "goodbye"
    assert len(said) == 1
    assert len(ended) == 1