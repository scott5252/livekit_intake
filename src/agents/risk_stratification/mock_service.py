"""Mock backend for Risk Stratification."""

from shared import mock_base
from shared.mock_base import MockResult
from shared.state import CallState


async def submit_risk_assessment(state: CallState) -> MockResult:
    return await mock_base.call(
        "submit_risk_assessment",
        state.call_id,
        lambda: MockResult(ok=True, status="submitted"),
    )
