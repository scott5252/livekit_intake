"""Mock backend for Insurance."""

from shared import mock_base
from shared.mock_base import MockResult
from shared.state import CallState


async def save_insurance(state: CallState) -> MockResult:
    return await mock_base.call(
        "save_insurance", state.call_id, lambda: MockResult(ok=True, status="saved")
    )
