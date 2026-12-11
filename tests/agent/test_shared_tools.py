"""Chapter 5: the shared tools on BaseIntakeAgent, driven by a real model."""

import pytest

from agents.scratch import ScratchAgent
from agents.transfer.agent import TransferAgent

from .conftest import make_state, open_session, tool_outputs, wait_closed

pytestmark = pytest.mark.agent


async def test_asking_for_a_person_hands_off_to_transfer(ended):
    state = make_state()
    async with open_session(state) as session:
        await session.start(ScratchAgent(state.company))
        result = await session.run(user_input="Can I talk to a real person please?")

        result.expect.contains_function_call(
            name="request_human", arguments={"why": "asked_for_person"}
        )
        result.expect.contains_agent_handoff(new_agent_type=TransferAgent)
        await wait_closed(session)

    assert state.outcome.reason == "human_requested"
    assert state.outcome.status == "transferred"
    assert len(ended) == 1


async def test_asking_for_spanish_sets_its_own_reason(ended):
    state = make_state()
    async with open_session(state) as session:
        await session.start(ScratchAgent(state.company))
        result = await session.run(user_input="Español, por favor.")
        result.expect.contains_agent_handoff(new_agent_type=TransferAgent)
        await wait_closed(session)

    assert state.outcome.reason == "spanish_requested"


async def test_a_symptom_mentioned_early_becomes_a_note_not_a_question(judge_llm):
    state = make_state()
    async with open_session(state) as session:
        await session.start(ScratchAgent(state.company))
        result = await session.run(
            user_input="Oh, and my mom has had a terrible cough since Sunday."
        )

        result.expect.contains_function_call(
            name="note_for_later", arguments={"topic": "symptoms"}
        )
        await (
            result.expect[-1]
            .is_message(role="assistant")
            .judge(
                judge_llm,
                intent=(
                    "Asks nothing about the cough or the mom's symptoms. It may say the cough has been noted. "
                    "Asking about a different topic, such as a favourite colour, is fine."
                ),
            )
        )

    assert len(state.carry_forward) == 1
    note = state.carry_forward[0]
    assert note.for_agent == "risk_stratification"
    assert note.noted_by == "scratch"
    assert "cough" in note.caller_words.lower()


async def test_asking_to_slow_down_is_remembered():
    state = make_state()
    async with open_session(state) as session:
        await session.start(ScratchAgent(state.company))
        await session.run(
            user_input="Could you speak more slowly? I'm hard of hearing."
        )

    assert set(state.caller_needs) & {"speak_slowly", "speak_up"}


async def test_asking_for_a_moment_starts_a_hold():
    state = make_state()
    async with open_session(state) as session:
        await session.start(ScratchAgent(state.company))
        result = await session.run(
            user_input="Hold on, give me a minute, someone's at the door."
        )
        outputs = tool_outputs(result, "caller_needs_a_moment")

    assert outputs and outputs[0]["next_action"] == "wait"
    assert state.hold_until is not None
    assert state.attempts["holds:scratch"] == 1


async def test_cannot_provide_helps_once_then_transfers(ended):
    state = make_state()
    async with open_session(state) as session:
        await session.start(ScratchAgent(state.company))
        first = await session.run(
            user_input="I really don't know what my favourite colour is."
        )
        outputs = tool_outputs(first, "caller_cannot_provide")
        assert outputs and outputs[0]["next_action"] == "ask_again"
        assert state.outcome.reason is None

        second = await session.run(
            user_input="No, I still can't think of one. I just don't know."
        )
        second.expect.contains_agent_handoff(new_agent_type=TransferAgent)
        await wait_closed(session)

    assert state.outcome.reason == "unable_to_collect"
