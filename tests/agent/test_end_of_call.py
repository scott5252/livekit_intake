"""Chapter 4: the end-of-call hook and the error handler. No LLM is called here."""

import asyncio
import logging
from types import SimpleNamespace

import agent as entrypoint

from .conftest import make_state


class FakeSession:
    def __init__(self):
        self.said = []

    def say(self, text, *, allow_interruptions=True):
        self.said.append((text, allow_interruptions))
        done = asyncio.get_running_loop().create_future()
        done.set_result(None)
        return done


def test_hang_up_is_logged_as_abandoned(caplog):
    state = make_state()
    state.call_id = "hangup-1"
    with caplog.at_level(logging.INFO):
        entrypoint.end_of_call(state)
    assert state.outcome.status == "abandoned"
    assert state.outcome.ended_by == "caller"
    assert "final state" in caplog.text


def test_end_of_call_logs_once_and_keeps_an_existing_ending(caplog):
    state = make_state()
    state.call_id = "ended-1"
    state.outcome.status = "transferred"
    state.outcome.ended_by = "transfer_stub"
    with caplog.at_level(logging.INFO):
        entrypoint.end_of_call(state)
        entrypoint.end_of_call(state)
    assert state.outcome.status == "transferred"
    assert caplog.text.count("final state") == 1


async def test_unrecoverable_error_speaks_the_failure_message_and_ends(ended):
    state = make_state()
    session = FakeSession()
    entrypoint.on_error(SimpleNamespace(error=SimpleNamespace(recoverable=False)), session, state)
    await asyncio.sleep(0.05)  # let the background task run

    assert session.said == [(state.company.failure_message, False)]
    assert state.outcome.status == "failed"
    assert state.outcome.ended_by == "error"
    assert state.outcome.reason == "backend_error"
    assert len(ended) == 1


async def test_recoverable_error_is_ignored(ended):
    state = make_state()
    session = FakeSession()
    entrypoint.on_error(SimpleNamespace(error=SimpleNamespace(recoverable=True)), session, state)
    await asyncio.sleep(0.05)
    assert session.said == []
    assert state.outcome.status == "in_progress"
    assert ended == []