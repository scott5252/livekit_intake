import json
import os
from pathlib import Path

import pytest

from agents.demographics.agent import DemographicsAgent

from .caller import DALLAS, DENVER, play
from .conftest import make_state, open_session, wait_closed

pytestmark = pytest.mark.agent


async def test_happy_path_from_first_question_to_goodbye(ended, nine_am):
    state = make_state()
    async with open_session(state) as session:
        await session.start(DemographicsAgent(state.company))
        visited = await play(session, state, DENVER)
        await wait_closed(session)

    # The path: every agent, once, in order, and never Transfer.
    assert visited == [
        "DemographicsAgent", "InsuranceAgent", "RiskStratificationAgent", "SchedulingAgent", "ClosingAgent",
    ]

    # The required effect, checked where the backend keeps it.
    bookings = json.loads((Path(os.environ["MOCK_STATE_DIR"]) / "bookings.json").read_text())
    assert list(bookings) == ["2026-12-10/d1-w1"]
    assert bookings["2026-12-10/d1-w1"][0]["call_id"] == state.call_id

    # The record, written from what the caller said.
    d = state.demographics
    assert (d.patient_first_name, d.patient_last_name, d.phone) == ("Sam", "Reed", "3035550142")
    assert (d.address.city, d.address.state, d.address.zip) == ("Denver", "CO", "80202")
    assert d.dob.isoformat() == "1960-03-09"
    assert (state.insurance.insurer_id, state.insurance.member_id) == ("aetna", "W123456781")
    assert [s.symptom_id for s in state.risk.symptoms] == ["cough"]
    assert (state.risk.score, state.risk.disposition) == (0, "schedule")
    assert all((d.saved, state.insurance.saved, state.risk.submitted))

    # The outcome.
    assert (state.outcome.status, state.outcome.ended_by, state.outcome.reason) == ("booked", "goodbye", None)
    assert state.follow_ups == []
    assert len(ended) == 1


async def test_out_of_area_caller_is_stopped_at_demographics(ended, nine_am):
    """The guard that must refuse. A suite that only ever sees success proves nothing about the guards."""
    state = make_state()
    async with open_session(state) as session:
        await session.start(DemographicsAgent(state.company))
        visited = await play(session, state, DALLAS)
        await wait_closed(session)

    assert visited == ["DemographicsAgent", "TransferAgent"]
    assert (state.outcome.status, state.outcome.reason) == ("transferred", "out_of_area")
    assert state.demographics.saved is False

    # Nothing after Demographics was touched.
    fresh = make_state().to_dict()
    after = state.to_dict()
    for section in ("insurance", "risk", "appointment"):
        assert after[section] == fresh[section]
    assert not (Path(os.environ["MOCK_STATE_DIR"]) / "bookings.json").exists()