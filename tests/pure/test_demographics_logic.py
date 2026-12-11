"""Chapter 6: what is missing, and the mock's service-area rule."""

import pytest

from agents.demographics import mock_service
from agents.demographics.tools import missing, required_missing
from shared import company_config
from shared.state import NOT_APPLICABLE, CallState

from .test_state import load_seed


def test_empty_state_needs_everything():
    state = CallState(call_id="t", company=company_config.load("harborview"))
    assert "phone" in required_missing(state)
    assert "caller_role" in required_missing(state)
    assert "caller_name" not in required_missing(state)  # only when calling for someone else


def test_caller_details_are_required_only_for_someone_else():
    state = CallState(call_id="t", company=company_config.load("harborview"))
    state.demographics.caller_role = "other"
    assert {"caller_relationship", "caller_name"} <= set(required_missing(state))


def test_unit_is_asked_once_but_never_required():
    state = load_seed("after_demographics.json")
    state.demographics.address.unit = None
    assert required_missing(state) == []
    assert len(missing(state)) == 1 and missing(state)[0].startswith("unit")
    state.demographics.address.unit = NOT_APPLICABLE
    assert missing(state) == []


@pytest.fixture
def no_delay(monkeypatch):
    monkeypatch.setenv("MOCK_DELAY", "0")
    monkeypatch.delenv("MOCK_FAIL", raising=False)


async def test_save_completes_in_area(no_delay):
    state = load_seed("after_demographics.json")
    assert (await mock_service.save_demographics(state)).status == "completed"


@pytest.mark.parametrize(("us_state", "zip_code"), [("TX", "80202"), ("CO", "75001")])
async def test_both_state_and_zip_must_match(no_delay, us_state, zip_code):
    state = load_seed("after_demographics.json")
    state.demographics.address.state = us_state
    state.demographics.address.zip = zip_code
    assert (await mock_service.save_demographics(state)).status == "out_of_service_area"


async def test_mock_fail_forces_an_error(no_delay, monkeypatch):
    monkeypatch.setenv("MOCK_FAIL", "save_demographics")
    state = load_seed("after_demographics.json")
    outcome = await mock_service.save_demographics(state)
    assert (outcome.ok, outcome.status) == (False, "error")