"""Reviews, limits, holds and safe exits (architecture.md sections 7.3, 8.5, 8.8).

No LiveKit imports: the session and agents are used through a few method names
only, so everything here can be tested with small fakes.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from shared.state import CallState, Review

logger = logging.getLogger("intake.review")

# --- Limits: starting values, kept in one place so they can be tuned ----------------

DEFAULT_ATTEMPTS = 3  # a value fails validation
LIMITS = {
    "cannot": 2,  # second "cannot provide" for the same field
    "insurer": 2,  # searches with no candidates
    "symptom": 2,  # second no-match for a symptom
    "windows": 5,  # find_windows calls before a booking
    "readback": 4,  # the 4th corrected read-back of one item is refused
}
MAX_HOLDS_PER_AGENT = 3
HOLD_SECONDS = 90
SILENCE_SECONDS = 10
MAX_CHECK_INS = 3
NUDGE_AT = 4
STALL_LIMIT = 6
MAX_CALL_SECONDS = 30 * 60

NUDGE_NOTE = "The caller has not been able to give what you need. Offer help once, simply."
CHECK_IN_INSTRUCTION = "The caller has gone quiet. Ask briefly and kindly whether they are still there."

# --- Clock: replaceable in tests ---------------------------------------------------

_clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)  # noqa: E731


def now() -> datetime:
    return _clock()


def set_clock(fn: Callable[[], datetime]) -> None:
    global _clock
    _clock = fn


# --- Exit agents: injected by the entrypoint, so shared/ never imports agents/ -------

_make_transfer: Callable[[CallState, str], Any] | None = None
_make_closing: Callable[[CallState, str], Any] | None = None


def set_exit_factories(
    *, transfer: Callable[[CallState, str], Any], closing: Callable[[CallState, str], Any]
) -> None:
    """transfer(state, reason) and closing(state, ended_by) each return an Agent."""
    global _make_transfer, _make_closing
    _make_transfer, _make_closing = transfer, closing


def transfer_agent(state: CallState, reason: str) -> Any:
    """Set the reason and build the Transfer agent. Used by tools."""
    if _make_transfer is None:
        raise RuntimeError("review.set_exit_factories() has not been called")
    state.outcome.reason = reason
    state.attempts["exit"] = 1
    return _make_transfer(state, reason)


def limit_exit_agent(state: CallState, reason: str) -> Any:
    """The exit for a limit (silence, no progress, call length).

    Before a booking: Transfer. After a booking: the goodbye, never Transfer.
    """
    if state.booked:
        if _make_closing is None:
            raise RuntimeError("review.set_exit_factories() has not been called")
        state.attempts["exit"] = 1
        return _make_closing(state, "limit")
    return transfer_agent(state, reason)


def request_exit(state: CallState, session: Any, reason: str) -> bool:
    """The only way code OUTSIDE a tool ends an agent's part of the call.

    Returns True if the exit happened now, False if it was deferred or ignored.
    """
    if state.attempts.get("exit"):
        return False  # an exit is already under way
    if state.tools_running > 0:
        state.pending_exit = reason  # the tool decorator will perform it
        return False
    agent = limit_exit_agent(state, reason)
    try:
        # Spike 6: update_agent alone lets the current reply finish. Stop it first.
        session.interrupt(force=True)
    except Exception:  # nothing was playing, or the session is closing
        logger.debug("interrupt before exit did nothing", exc_info=True)
    session.update_agent(agent)
    return True


# --- Attempts -----------------------------------------------------------------------


def limit_for(key: str) -> int:
    return LIMITS.get(key.split(":", 1)[0], DEFAULT_ATTEMPTS)


def register_attempt(state: CallState, key: str) -> bool:
    """Add one to attempts[key]. True when the limit for that key is reached."""
    state.attempts[key] = state.attempts.get(key, 0) + 1
    return state.attempts[key] >= limit_for(key)


def reset_attempt(state: CallState, key: str) -> None:
    state.attempts.pop(key, None)


# --- Read-back reviews --------------------------------------------------------------


def fingerprint(value: Any) -> str:
    """A short hash of a value. Two equal values always give the same fingerprint."""
    text = json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def stamp_review(state: CallState, item: str, value: Any) -> bool:
    """Record that `item` is being read back. True when the repeat limit is hit.

    A repeat is counted only when a review exists AND the value has changed since.
    A caller who just asks to hear it again is not counted.
    """
    fp = fingerprint(value)
    existing = state.reviews.get(item)
    if existing is not None and existing.fingerprint == fp:
        return False
    if existing is not None and register_attempt(state, f"readback:{item}"):
        return True
    state.reviews[item] = Review(item=item, fingerprint=fp, reviewed_on_turn=state.user_turn)
    return False


def is_approved(state: CallState, item: str, value: Any) -> bool:
    """True only if it was read back, the value is unchanged, and a later turn has passed."""
    review = state.reviews.get(item)
    return (
        review is not None
        and review.fingerprint == fingerprint(value)
        and state.user_turn > review.reviewed_on_turn
    )


# --- Caller turns and the no-progress rule -------------------------------------------


def on_user_message(state: CallState) -> str | None:
    """Called once per committed caller message. Returns "nudge", "exit" or None."""
    state.user_turn += 1
    state.hold_until = None  # a hold ends the moment the caller speaks
    reset_attempt(state, "silence")
    if state.stalled_turns >= STALL_LIMIT:
        return "exit"  # six full turns passed with no progress
    state.stalled_turns += 1
    return "nudge" if state.stalled_turns == NUDGE_AT else None


# --- Holds and silence ---------------------------------------------------------------


def start_hold(state: CallState, agent_name: str) -> bool:
    """Begin a 90-second hold. False when this agent has used all its holds."""
    key = f"holds:{agent_name}"
    if state.attempts.get(key, 0) >= MAX_HOLDS_PER_AGENT:
        return False
    state.attempts[key] = state.attempts.get(key, 0) + 1
    state.hold_until = now() + timedelta(seconds=HOLD_SECONDS)
    return True


def hold_seconds_left(state: CallState) -> float:
    if state.hold_until is None:
        return 0.0
    return max(0.0, (state.hold_until - now()).total_seconds())


def on_user_away(state: CallState) -> str:
    """Decide what to do when the caller is silent. "hold", "goodbye", "check_in" or "exit"."""
    if hold_seconds_left(state) > 0:
        return "hold"
    if state.booked:
        return "goodbye"  # the visit is booked; just close
    done = state.attempts.get("silence", 0)
    if done >= MAX_CHECK_INS:
        return "exit"
    state.attempts["silence"] = done + 1
    return "check_in"


def call_too_long(state: CallState) -> bool:
    return (now() - state.started_at).total_seconds() >= MAX_CALL_SECONDS


# --- Wiring to a session (used by the entrypoint and by agent tests) ------------------


async def _nudge(session: Any) -> None:
    agent = session.current_agent
    ctx = agent.chat_ctx.copy()
    ctx.add_message(role="system", content=NUDGE_NOTE)
    await agent.update_chat_ctx(ctx)


def attach(session: Any, state: CallState) -> None:
    """Register the caller-turn listener. Call this BEFORE session.start()."""

    def on_item(ev: Any) -> None:
        item = ev.item
        if getattr(item, "type", None) != "message" or getattr(item, "role", None) != "user":
            return
        action = on_user_message(state)
        if action == "exit":
            request_exit(state, session, "unable_to_collect")
        elif action == "nudge":
            task = asyncio.create_task(_nudge(session))
            _background.add(task)
            task.add_done_callback(_background.discard)

    session.on("conversation_item_added", on_item)


_background: set[asyncio.Task] = set()

def watch_silence(session: Any, state: CallState) -> None:
    """Check in on a silent caller; give up after three (architecture 8.3). Call before session.start()."""
    current: dict[str, asyncio.Task | None] = {"task": None}

    async def loop() -> None:
        while True:
            action = on_user_away(state)
            if action == "hold":
                await asyncio.sleep(hold_seconds_left(state))
            elif action == "check_in":
                await session.generate_reply(instructions=CHECK_IN_INSTRUCTION)
                await asyncio.sleep(SILENCE_SECONDS)
            else:  # "exit" before a booking, "goodbye" after one
                request_exit(state, session, "no_response")
                return

    def on_state(ev: Any) -> None:
        task = current["task"]
        if ev.new_state == "away":
            if task is None or task.done():
                current["task"] = asyncio.create_task(loop())
        elif task is not None:
            task.cancel()  # the caller spoke
            current["task"] = None

    session.on("user_state_changed", on_state)


def start_call_timer(session: Any, state: CallState) -> asyncio.Task:
    """End a call that has gone on too long (architecture 8.8)."""

    async def run() -> None:
        await asyncio.sleep(MAX_CALL_SECONDS)
        request_exit(state, session, "unable_to_collect")

    task = asyncio.create_task(run())
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task

def closing_agent(state: CallState, ended_by: str) -> Any:
    """The goodbye after a booked visit. Used by Scheduling's finish_call."""
    if _make_closing is None:
        raise RuntimeError("review.set_exit_factories() has not been called")
    state.attempts["exit"] = 1
    return _make_closing(state, ended_by)