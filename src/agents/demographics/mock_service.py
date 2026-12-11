"""Mock backend for Demographics. Stands in for the Retell tool intake_patient_demographics."""

from shared import mock_base
from shared.mock_base import MockResult
from shared.state import CallState


def in_service_area(state: CallState) -> bool:
    """In area only when the state matches AND the ZIP starts with a listed prefix."""
    area = state.company.service_area
    address = state.demographics.address
    return address.state in area.states and any(
        (address.zip or "").startswith(prefix) for prefix in area.zip_prefixes
    )


async def save_demographics(state: CallState) -> MockResult:
    def run() -> MockResult:
        if not in_service_area(state):
            return MockResult(ok=False, status="out_of_service_area")
        return MockResult(ok=True, status="completed")

    return await mock_base.call("save_demographics", state.call_id, run)