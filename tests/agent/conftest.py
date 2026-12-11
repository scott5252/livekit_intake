"""Fixtures for tests that drive a real LLM in a text-mode session."""

import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from livekit.agents import AgentSession, inference

import agent as entrypoint  # noqa: F401  (importing it validates config and sets the exit factories)
from shared import call_control, company_config, review
from shared.state import CallState

SEEDS = Path(__file__).resolve().parents[1] / "seeds"
AGENT_MODEL = "google/gemma-4-31b-it"


def make_state(seed: str | None = None, company_id: str = "harborview") -> CallState:
    """An empty CallState, or one loaded from tests/seeds/<seed>."""
    company = company_config.load(company_id)
    if seed is None:
        return CallState(call_id="test", company=company)
    return CallState.from_dict(json.loads((SEEDS / seed).read_text()), company)


@asynccontextmanager
async def open_session(state: CallState):
    """A text-mode session with the same turn listener the real entrypoint attaches."""
    async with (
        inference.LLM(model=AGENT_MODEL) as llm,
        AgentSession[CallState](llm=llm, userdata=state) as session,
    ):
        review.attach(session, state)
        yield session


@pytest.fixture
def ended(monkeypatch) -> list:
    """Replace call_control.end_call. The list gets one entry per hang-up."""
    calls: list = []

    async def fake_end_call(session) -> None:
        calls.append(session)

    monkeypatch.setattr(call_control, "end_call", fake_end_call)
    return calls


@pytest.fixture(autouse=True)
def fresh_mock_state(tmp_path, monkeypatch):
    """Every test gets its own bookings folder and no artificial mock delay (used from chapter 6)."""
    monkeypatch.setenv("MOCK_STATE_DIR", str(tmp_path / "mock_state"))
    monkeypatch.setenv("MOCK_DELAY", "0")
    monkeypatch.delenv("MOCK_FAIL", raising=False)


def assistant_messages(session) -> list[str]:
    """Everything the agent has said in this session, oldest first."""
    return [
        item.text_content or ""
        for item in session.history.items
        if item.type == "message" and item.role == "assistant"
    ]


def tool_outputs(result, name: str) -> list[dict]:
    """The parsed JSON results of every call to tool `name` in one turn."""
    call_ids = {
        ev.item.call_id
        for ev in result.events
        if ev.item.type == "function_call" and ev.item.name == name
    }
    return [
        json.loads(ev.item.output)
        for ev in result.events
        if ev.item.type == "function_call_output" and ev.item.call_id in call_ids
    ]


async def wait_closed(session, timeout: float = 30) -> None:
    """Wait until the Transfer or Closing agent that took over has ended the call."""
    import asyncio

    agent = session.current_agent
    assert hasattr(agent, "closed"), (
        f"no handoff happened: {type(agent).__name__} is still in control"
    )
    await asyncio.wait_for(agent.closed.wait(), timeout=timeout)


def handoff_targets(result) -> list[str]:
    """Class names of the agents handed off to in one turn, in order."""
    return [
        type(ev.new_agent).__name__
        for ev in result.events
        if ev.item.type == "agent_handoff"
    ]

@pytest.fixture
def nine_am():
    """09:00 in Denver on a fixed date, so scheduling tests see the same windows every run."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    fixed = datetime(2026, 12, 9, 9, 0, tzinfo=ZoneInfo("America/Denver"))
    review.set_clock(lambda: fixed)
    yield fixed
    review.set_clock(lambda: datetime.now(ZoneInfo("UTC")))