"""Chapter 3: CallState round-trips through JSON and summarizes itself for the next agent."""

import json
from pathlib import Path

from shared import company_config
from shared.state import NOT_APPLICABLE, CallState

SEEDS = Path(__file__).resolve().parents[1] / "seeds"


def load_seed(name: str) -> CallState:
    data = json.loads((SEEDS / name).read_text())
    return CallState.from_dict(data, company_config.load(data["company_id"]))


def test_seed_round_trips_unchanged():
    state = load_seed("after_demographics.json")
    again = CallState.from_dict(state.to_dict(), state.company)
    assert again.to_dict() == state.to_dict()


def test_absent_sections_load_empty():
    state = load_seed("after_demographics.json")
    assert state.insurance.insurer_id is None
    assert state.risk.symptoms == []
    assert state.appointment.booked_window_id is None


def test_to_dict_uses_plain_json_types():
    state = load_seed("after_demographics.json")
    data = state.to_dict()
    assert data["company_id"] == "harborview"
    assert data["demographics"]["dob"] == "1948-03-09"
    json.dumps(data)  # raises if anything is not JSON


def test_summary_for_a_caregiver():
    state = load_seed("after_demographics.json")
    summary = state.summary_for("insurance")
    assert "Dana Lopez" in summary
    assert "Maria Lopez" in summary
    assert "do not greet" in summary
    assert "cough" not in summary  # that note is for risk_stratification


def test_summary_includes_notes_for_that_agent_only():
    state = load_seed("after_demographics.json")
    assert "bad cough since Sunday" in state.summary_for("risk_stratification")


def test_summary_carries_caller_needs():
    state = load_seed("after_demographics.json")
    state.caller_needs.append("speak_slowly")
    assert "speak slowly" in state.summary_for("insurance")


def test_set_status_only_changes_in_progress():
    state = load_seed("after_demographics.json")
    state.set_status("transferred")
    state.set_status("abandoned")
    assert state.outcome.status == "transferred"


def test_who_for_patient_and_caregiver():
    state = load_seed("after_demographics.json")
    assert state.who() == "Dana"
    state.demographics.caller_role = "patient"
    state.demographics.caller_name = NOT_APPLICABLE
    assert state.who() == "Maria"