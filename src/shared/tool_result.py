"""The one result shape every tool returns, and the decorator every tool wears.

Architecture sections 8.7 (shape), 8.8 (tools_running, pending_exit) and 8.9 (exceptions).
"""

import functools
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from livekit.agents import Agent, function_tool

from shared import review
from shared.state import CallState

logger = logging.getLogger("intake.tools")

NEXT_ACTIONS = (
    "ask_missing",
    "read_back",
    "await_confirmation",
    "save",
    "ask_again",
    "offer_choices",
    "ask_question",
    "continue",
    "wait",
    "use_own_tool",
)


def result(
    *,
    ok: bool = True,
    recorded: dict | None = None,
    missing: list[str] | None = None,
    next_action: str = "continue",
    data: dict | None = None,
    error: dict | None = None,
) -> dict:
    if next_action not in NEXT_ACTIONS:
        raise ValueError(f"unknown next_action: {next_action}")
    return {
        "ok": ok,
        "recorded": recorded or {},
        "missing": missing or [],
        "next_action": next_action,
        "data": data or {},
        "error": error,
    }


def refuse(
    code: str,
    hint: str,
    *,
    next_action: str = "ask_again",
    missing: list[str] | None = None,
    data: dict | None = None,
) -> dict:
    """A result with ok=False. The hint is for the model; it is never read to the caller."""
    return result(
        ok=False,
        missing=missing,
        next_action=next_action,
        data=data,
        error={"code": code, "hint": hint},
    )


def is_handoff(value: Any) -> bool:
    if isinstance(value, Agent):
        return True
    return isinstance(value, tuple) and bool(value) and isinstance(value[0], Agent)


async def run_tool(
    state: CallState,
    name: str,
    args: dict,
    call: Callable[[], Awaitable[Any]],
    *,
    progress: bool = True,
) -> Any:
    """Run one tool body with the shared guards. Returns an Agent (handoff) or a JSON string."""
    state.tools_running += 1
    try:
        out = await call()
    except Exception:
        logger.exception("tool=%s call=%s raised", name, state.call_id)
        out = review.transfer_agent(state, "backend_error")
    finally:
        state.tools_running -= 1

    if is_handoff(out):
        state.pending_exit = None  # the tool's own handoff stands
        logger.info("tool=%s args=%s handoff=%s", name, args, type(out).__name__)
        return out

    if state.pending_exit is not None and state.tools_running == 0:
        reason, state.pending_exit = state.pending_exit, None
        logger.info("tool=%s args=%s pending_exit=%s", name, args, reason)
        return review.limit_exit_agent(state, reason)

    if out["ok"] and progress:
        state.stalled_turns = 0
    logger.info("tool=%s args=%s ok=%s next_action=%s", name, args, out["ok"], out["next_action"])
    return json.dumps(out)


def intake_tool(description: str, *, progress: bool = True):
    """Decorator for every tool method on an intake agent.

    `progress=False` is for tools that do not move the agent's own job forward
    (the note tools), so a run of tangents still counts as no progress.
    """

    def decorator(fn):
        @functools.wraps(fn)
        async def wrapper(self, ctx, *args, **kwargs):
            return await run_tool(
                ctx.userdata,
                fn.__name__,
                kwargs,
                lambda: fn(self, ctx, *args, **kwargs),
                progress=progress,
            )

        return function_tool(description=description)(wrapper)

    return decorator