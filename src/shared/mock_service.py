"""Mock backend calls that any agent can trigger (architecture.md section 11.1)."""

from shared import mock_base
from shared.mock_base import MockResult
from shared.state import CallState


async def offboard_patient(state: CallState, reason: str) -> MockResult:
    return await mock_base.call(
        "offboard_patient",
        state.call_id,
        lambda: MockResult(ok=True, status="offboarded", data={"reason": reason}),
    )