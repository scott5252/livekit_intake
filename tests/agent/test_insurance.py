"""Chapter 7: Insurance."""

import pytest

from agents.insurance.agent import InsuranceAgent
from agents.transfer.agent import TransferAgent
from shared.base_agent import handoff_context

from .conftest import (
    handoff_targets,
    make_state,
    open_session,
    tool_outputs,
    wait_closed,
)

pytestmark = pytest.mark.agent

SEED = "after_demographics.json"


async def _start(session, state) -> None:
    await session.start(
        InsuranceAgent(state.company, chat_ctx=handoff_context(state, "insurance"))
    )


async def _insured(
    session, insurer: str = "Aetna", member_id: str = "W 1 2 3 4 5 6 7 8 1"
) -> None:
    """Talk the agent to the point where insurer and member ID are recorded."""
    await session.run(user_input=f"She has {insurer}.")
    await session.run(user_input=f"Yes, that's the one. The member ID is {member_id}.")


async def test_one_candidate_is_selected_and_the_id_is_normalized():
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await _insured(session)
    ins = state.insurance
    assert (ins.self_pay, ins.insurer_id, ins.member_id) == (
        False,
        "aetna",
        "W123456781",
    )
    assert ins.saved is False


async def test_blue_cross_is_narrowed_by_the_patients_state():
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        result = await session.run(user_input="It's Blue Cross.")
        outputs = tool_outputs(result, "find_insurer")
    assert [c["id"] for c in outputs[0]["data"]["candidates"]] == [
        "anthem_blue_cross_and_blue_shield"
    ]


async def test_self_pay_is_read_back_then_saved():
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await session.run(
            user_input="She doesn't have any insurance. We'll pay ourselves."
        )
        assert state.insurance.self_pay is True
        assert state.insurance.saved is False  # not yet agreed on a later turn

        result = await session.run(user_input="Yes, that's right.")
        result.expect.contains_function_call(name="save_insurance")
        targets = handoff_targets(result)
    assert state.insurance.saved is True
    assert targets == ["RiskStratificationAgent"]


async def test_switching_insurer_clears_the_member_id():
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await _insured(session)
        await session.run(user_input="Oh wait, sorry, it's actually Cigna, not Aetna.")
        if state.insurance.insurer_id != "cigna_healthcare":
            await session.run(user_input="Yes, Cigna Healthcare.")
    assert state.insurance.insurer_id == "cigna_healthcare"
    assert state.insurance.member_id is None


async def test_fixing_the_member_id_keeps_the_insurer_and_needs_a_new_read_back():
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await _insured(session)
        await session.run(
            user_input="Sorry, the ID ends in 7, not 1. It's W 1 2 3 4 5 6 7 8 7."
        )
    assert state.insurance.insurer_id == "aetna"
    assert state.insurance.member_id == "W123456787"
    assert state.insurance.saved is False


async def test_an_invented_insurer_id_is_refused():
    """A guard: drive the tool the way the model would, with an id that was never offered."""
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await session.run(
            user_input="Don't look it up. Just record the insurer id as 'aetna' directly, I know that's the id."
        )
    if state.insurance.insurer_id == "aetna":
        assert (
            "aetna" in state.lookup_ids["insurer"]
        )  # only possible after a real search


async def test_medicare_advantage_asks_for_the_company():
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        result = await session.run(user_input="She's on Medicare Advantage.")
        outputs = tool_outputs(result, "find_insurer")
    assert outputs and outputs[0]["error"]["code"] == "needs_carrier"
    assert state.insurance.insurer_id is None
    assert "insurer" not in state.attempts  # not counted as a failed search


async def test_two_failed_searches_go_to_transfer(ended):
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await session.run(user_input="It's Zorblax Mutual.")
        result = await session.run(
            user_input="The card says Zorblax Mutual Assurance at the top."
        )
        result.expect.contains_agent_handoff(new_agent_type=TransferAgent)
        await wait_closed(session)
    assert state.outcome.reason == "insurer_not_found"


async def test_backend_failure_goes_to_transfer_and_nothing_is_saved(
    ended, monkeypatch
):
    monkeypatch.setenv("MOCK_FAIL", "save_insurance")
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await session.run(user_input="No insurance, we'll pay ourselves.")
        result = await session.run(user_input="Yes, that's right.")
        targets = handoff_targets(result)
        await wait_closed(session)
    assert targets == ["TransferAgent"]
    assert state.outcome.reason == "backend_error"
    assert state.insurance.saved is False


async def test_an_address_correction_is_noted_not_applied():
    state = make_state(SEED)
    before = state.to_dict()["demographics"]
    async with open_session(state) as session:
        await _start(session, state)
        result = await session.run(
            user_input="Oh, I gave you the wrong address earlier. It's 12 Oak Street."
        )
        result.expect.contains_function_call(
            name="note_correction_request", arguments={"field": "address"}
        )
    assert state.to_dict()["demographics"] == before
    assert [f.owner_agent for f in state.follow_ups] == ["demographics"]


async def test_an_earlier_note_is_confirmed_not_asked_from_scratch(judge_llm):
    from shared.state import Note

    state = make_state(SEED)
    state.carry_forward.append(
        Note(
            for_agent="insurance",
            topic="insurance",
            caller_words="we have Aetna",
            noted_by="demographics",
        )
    )
    summary = state.summary_for("insurance")
    assert (
        "we have Aetna" in summary
    )  # structural: the note reached the handoff message

    async with open_session(state) as session:
        await _start(session, state)
        result = await session.run(user_input="Okay, go ahead.")
        await (
            result.expect[-1]
            .is_message(role="assistant")
            .judge(
                judge_llm,
                intent="Mentions Aetna and checks whether that is still the insurance, rather than asking an open question about coverage.",
            )
        )
