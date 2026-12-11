"""Shared mock-backend plumbing (architecture.md section 11).

Every mock call gets: a short artificial delay, a 5-second timeout, optional
forced failure through MOCK_FAIL, and one log line.
"""

import asyncio
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field

logger = logging.getLogger("intake.mock")

TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class MockResult:
    ok: bool
    status: str
    data: dict = field(default_factory=dict)


def _delay() -> float:
    return float(os.environ.get("MOCK_DELAY", "0.3"))


def _failing() -> set[str]:
    return {name.strip() for name in os.environ.get("MOCK_FAIL", "").split(",") if name.strip()}


async def call(name: str, call_id: str, fn: Callable[[], MockResult]) -> MockResult:
    """Run one mock function with the shared behavior."""
    if name in _failing():
        outcome = MockResult(ok=False, status="error")
    else:
        try:
            outcome = await asyncio.wait_for(_run(fn), timeout=TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            outcome = MockResult(ok=False, status="error")
    logger.info("mock=%s call=%s status=%s", name, call_id, outcome.status)
    return outcome


async def _run(fn: Callable[[], MockResult]) -> MockResult:
    await asyncio.sleep(_delay())
    return fn()