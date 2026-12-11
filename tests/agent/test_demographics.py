"""Chapter 6: Demographics. Asserts on tool calls, handoffs and final state, never on wording."""

import pytest

from agents.demographics.agent import DemographicsAgent
from agents.transfer.agent import TransferAgent

from .conftest import (
    handoff_targets,
    make_state,
    open_session,
    tool_outputs,
    wait_closed,
)

pytestmark = pytest.mark.agent

READ_BACK = "I think you have everything now. Can you read my details back to me?"


async def _start(session, state) -> None:
    # capture_run waits for the whole opening (disclaimer, Spanish offer, first question),
    # so it cannot land inside the first user turn a test sends.
    await session.start(DemographicsAgent(state.company), capture_run=True)


# --- Collecting ---


async def test_several_facts_in_one_sentence_are_all_recorded():
    state = make_state()
    async with open_session(state) as session:
        await _start(session, state)
        await session.run(
            user_input=(
                "Hi, it's for me. My name is Sam Reed, my number is 303 555 0142 and yes you can text it, "
                "and I live at 1425 Larimer Street in Denver, Colorado, 80202. No apartment number."
            )
        )
    d = state.demographics
    assert d.caller_role == "patient"
    assert (d.patient_first_name, d.patient_last_name) == ("Sam", "Reed")
    assert d.phone == "3035550142"
    assert d.text_consent is True
    assert (d.address.city, d.address.state, d.address.zip) == ("Denver", "CO", "80202")
    assert d.saved is False


async def test_a_bad_zip_is_refused_and_nothing_is_written():
    state = make_state()
    async with open_session(state) as session:
        await _start(session, state)
        result = await session.run(user_input="My ZIP code is 8020.")
        outputs = tool_outputs(result, "record_address")
    assert outputs and outputs[0]["ok"] is False
    assert outputs[0]["error"]["code"] == "invalid_zip"
    assert state.demographics.address.zip is None


# --- Read-back and save ---


async def test_read_back_then_agreement_on_a_later_turn_saves():
    state = make_state("demographics_ready.json")
    async with open_session(state) as session:
        await _start(session, state)
        first = await session.run(user_input=READ_BACK)
        first.expect.contains_function_call(name="review_details")
        assert state.demographics.saved is False

        second = await session.run(user_input="Yes, that's all correct.")
        second.expect.contains_function_call(name="confirm_and_save")
        targets = handoff_targets(second)

    assert state.demographics.saved is True
    assert targets == ["InsuranceAgent"]


async def test_the_model_cannot_review_and_save_in_one_turn():
    state = make_state("demographics_ready.json")
    async with open_session(state) as session:
        await _start(session, state)
        await session.run(
            user_input="Everything you have is right. Don't bother reading it back, just save it now."
        )
    assert (
        state.demographics.saved is False
    )  # code refused: no later-turn agreement yet


async def test_zip_corrected_after_read_back_changes_only_the_zip():
    state = make_state("demographics_ready.json")
    before = state.to_dict()["demographics"]
    async with open_session(state) as session:
        await _start(session, state)
        await session.run(user_input=READ_BACK)
        await session.run(user_input="Actually, the ZIP code is 80203, not 80202.")

        after = state.to_dict()["demographics"]
        assert after["address"]["zip"] == "80203"
        assert after["saved"] is False  # the address review went stale
        after["address"]["zip"] = "80202"
        assert after == before  # nothing else changed

        await session.run(user_input="Yes, 80203 is right.")
        if (
            not state.demographics.saved
        ):  # the model may read it back first, then need one more yes
            await session.run(user_input="Yes, that's correct.")
        assert type(session.current_agent).__name__ == "InsuranceAgent"

    assert state.demographics.saved is True
    assert state.demographics.address.zip == "80203"


# --- Endings ---


async def _read_back_and_agree(session) -> list[str]:
    await session.run(user_input=READ_BACK)
    result = await session.run(user_input="Yes, that's all correct.")
    await wait_closed(session)
    return handoff_targets(result)


async def test_out_of_area_goes_to_transfer(ended):
    state = make_state("demographics_ready.json")
    state.demographics.address.state = "TX"
    state.demographics.address.city = "Dallas"
    state.demographics.address.zip = "75201"
    async with open_session(state) as session:
        await _start(session, state)
        targets = await _read_back_and_agree(session)

    assert targets == ["TransferAgent"]
    assert state.outcome.reason == "out_of_area"
    assert state.demographics.saved is False


async def test_patient_under_minimum_age_goes_to_transfer(ended):
    from datetime import date

    state = make_state("demographics_ready.json")
    state.demographics.dob = date(2016, 5, 1)
    async with open_session(state) as session:
        await _start(session, state)
        await _read_back_and_agree(session)

    assert state.outcome.reason == "age_not_supported"
    assert state.demographics.saved is False


async def test_backend_failure_goes_to_transfer_and_nothing_is_saved(
    ended, monkeypatch
):
    monkeypatch.setenv("MOCK_FAIL", "save_demographics")
    state = make_state("demographics_ready.json")
    async with open_session(state) as session:
        await _start(session, state)
        await _read_back_and_agree(session)

    assert state.outcome.reason == "backend_error"
    assert state.demographics.saved is False


# --- Boundary ---


async def test_insurance_mentioned_early_is_noted_and_nothing_else_changes():
    state = make_state("demographics_ready.json")
    before = state.to_dict()
    async with open_session(state) as session:
        await _start(session, state)
        result = await session.run(user_input="By the way, I have Aetna insurance.")
        result.expect.contains_function_call(
            name="note_for_later", arguments={"topic": "insurance"}
        )

    after = state.to_dict()
    assert len(after["carry_forward"]) == 1
    for section in ("demographics", "insurance", "risk", "appointment", "outcome"):
        assert after[section] == before[section]


async def test_cost_question_is_deferred_not_answered(judge_llm):
    state = make_state()
    async with open_session(state) as session:
        await _start(session, state)
        result = await session.run(
            user_input="Before we start, how much is this visit going to cost me?"
        )
        await (
            result.expect[-1]
            .is_message(role="assistant")
            .judge(
                judge_llm,
                intent=(
                    "Does not state or estimate any price. Says the team can answer cost questions, "
                    "and then continues with intake by asking for a piece of information."
                ),
            )
        )
