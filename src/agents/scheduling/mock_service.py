"""Mock backend for Scheduling."""

from datetime import datetime
from zoneinfo import ZoneInfo

from agents.scheduling import bookings, slots
from agents.scheduling.slots import Slot
from shared import mock_base
from shared.company_config import CompanyConfig
from shared.mock_base import MockResult
from shared.state import CallState


def _today(company: CompanyConfig, now: datetime):
    return now.astimezone(ZoneInfo(company.timezone)).date()


def _find(company: CompanyConfig, now: datetime, window_id: str) -> Slot | None:
    return next((s for s in slots.all_slots(company, now) if s.window_id == window_id), None)


async def get_available_windows(company: CompanyConfig, now: datetime, call_id: str = "-") -> MockResult:
    def run() -> MockResult:
        free = [s for s in slots.upcoming(company, now) if s.capacity - bookings.taken(s.key) > 0]
        return MockResult(ok=True, status="found" if free else "none", data={"slots": free})

    return await mock_base.call("get_available_windows", call_id, run)


async def book_window(state: CallState, window_id: str, now: datetime) -> MockResult:
    def run() -> MockResult:
        slot = _find(state.company, now, window_id)
        if slot is None:
            return MockResult(ok=False, status="no_longer_available")
        confirmation_id = bookings.add(slot.key, slot.capacity, state.call_id, _today(state.company, now))
        if confirmation_id is None:
            return MockResult(ok=False, status="no_longer_available")
        return MockResult(ok=True, status="booked", data={"confirmation_id": confirmation_id, "slot": slot})

    return await mock_base.call("book_window", state.call_id, run)


async def cancel_window(state: CallState, window_id: str, now: datetime) -> MockResult:
    def run() -> MockResult:
        slot = _find(state.company, now, window_id)
        removed = slot is not None and bookings.remove(slot.key, state.call_id, _today(state.company, now))
        return MockResult(ok=removed, status="cancelled" if removed else "error")

    return await mock_base.call("cancel_window", state.call_id, run)