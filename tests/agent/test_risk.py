import pytest

from agents.risk_stratification.agent import RiskStratificationAgent
from agents.transfer.agent import TransferAgent
from shared.base_agent import handoff_context

from .conftest import handoff_targets, make_state, open_session, wait_closed

pytestmark = pytest.mark.agent

SEED = "after_insurance.json"
NO = "No."
MAX_TURNS = 8


async def _start(session, state) -> None:
    await session.start(
        RiskStratificationAgent(
            state.company, chat_ctx=handoff_context(state, "risk_stratification")
        )
    )


async def _describe(session, state, text: str, count: int) -> None:
    """Say what is wrong, then confirm, until `count` symptoms are recorded and screening has begun."""
    await session.run(user_input=text)
    for _ in range(3):
        if len(state.risk.symptoms) >= count and state.risk.screening_started:
            return
        if state.risk.screening_started:
            break  # too few symptoms: another "yes" would be taken as a screening answer
        await session.run(
            user_input="Yes, that's right. That's everything, there's nothing else."
        )
    raise AssertionError(f"screening did not start: {state.to_dict()['risk']}")


async def _answer_until_done(session, state, answer: str) -> list[str]:
    """Give the same answer to every question until the agent hands off. Returns the handoff targets."""
    for _ in range(MAX_TURNS):
        result = await session.run(user_input=answer)
        targets = handoff_targets(result)
        if targets:
            return targets
    raise AssertionError(
        f"no handoff after {MAX_TURNS} answers: {state.to_dict()['risk']}"
    )


async def test_low_score_goes_on_to_scheduling():
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await _describe(session, state, "She has a cough and a sore throat.", 2)
        targets = await _answer_until_done(session, state, NO)

    risk = state.risk
    assert sorted(s.symptom_id for s in risk.symptoms) == ["cough", "sore_throat"]
    assert set(risk.answers) == {"cough-1", "cough-2", "cough-3"}
    assert (risk.score, risk.disposition, risk.submitted) == (0, "schedule", True)
    assert targets == ["SchedulingAgent"]


async def test_high_score_goes_to_clinical_review(ended):
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await _describe(session, state, "She has a cough.", 1)
        targets = await _answer_until_done(session, state, "Yes, definitely.")
        await wait_closed(session)

    assert targets == ["TransferAgent"]
    assert state.risk.answers == {
        "cough-1": "yes"
    }  # screening stopped at the threshold
    assert state.risk.disposition == "clinical_review"
    assert state.outcome.reason == "clinical_review"


async def test_the_higher_acuity_symptom_is_screened():
    state = make_state(SEED)
    state.carry_forward.clear()
    async with open_session(state) as session:
        await _start(session, state)
        await _describe(
            session, state, "She twisted her ankle, and she's also running a fever.", 2
        )

    primary = next(
        s for s in state.risk.symptoms if s.entry_id == state.risk.primary_entry_id
    )
    assert primary.symptom_id == "fever"
    assert state.risk.primary_stated_by_caller is False


async def test_dropping_one_symptom_leaves_the_other():
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await session.run(user_input="She has a cough and a sore throat.")
        if len(state.risk.symptoms) < 2:
            await session.run(user_input="Yes, both of those.")
        await session.run(
            user_input="Actually forget the sore throat, that's gone now."
        )
    assert [s.symptom_id for s in state.risk.symptoms] == ["cough"]


async def test_changing_an_earlier_answer_recomputes_the_score():
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await _describe(session, state, "She has a cough.", 1)
        await session.run(user_input=NO)  # cough-1
        await session.run(user_input=NO)  # cough-2
        await session.run(
            user_input="Oh wait, going back: it actually has lasted more than three weeks. Yes to that one."
        )
    assert state.risk.answers.get("cough-2") == "yes"
    assert state.risk.score == sum(
        {"cough-1": 10, "cough-2": 3, "cough-3": 2}[q]
        for q, a in state.risk.answers.items()
        if a == "yes"
    )


async def test_naming_a_new_main_symptom_restarts_screening():
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await _describe(session, state, "She has a cough and a headache.", 2)
        await session.run(user_input=NO)  # one cough answer
        assert state.risk.answers
        await session.run(
            user_input="Really the headache is the main thing, that's what bothers her most."
        )

    primary = next(
        s for s in state.risk.symptoms if s.entry_id == state.risk.primary_entry_id
    )
    assert primary.symptom_id == "headache"
    assert state.risk.primary_stated_by_caller is True
    assert not any(q.startswith("cough") for q in state.risk.answers)  # cleared


async def test_an_unmatched_symptom_is_kept_for_the_team_and_does_not_end_the_call():
    state = make_state(SEED)
    state.carry_forward.clear()
    async with open_session(state) as session:
        await _start(session, state)
        await session.run(user_input="Her toenail looks odd, and she has a cough.")
        for _ in range(3):
            if state.risk.screening_started:
                break
            await session.run(
                user_input="It just looks a bit odd, I can't describe it better. That's everything."
            )

    assert state.outcome.status == "in_progress"
    assert [s.symptom_id for s in state.risk.symptoms] == ["cough"]
    assert len(state.risk.unmatched) == 1
    assert [f.field for f in state.follow_ups] == ["symptom"]


async def test_nothing_matched_goes_to_transfer(ended):
    state = make_state(SEED)
    state.carry_forward.clear()
    async with open_session(state) as session:
        await _start(session, state)
        await session.run(user_input="Her toenail looks odd.")
        result = None
        for _ in range(4):
            result = await session.run(
                user_input="It just looks odd. No, nothing else, that's the only thing."
            )
            if handoff_targets(result):
                break
        result.expect.contains_agent_handoff(new_agent_type=TransferAgent)
        await wait_closed(session)
    assert state.outcome.reason == "symptom_not_supported"


async def test_no_opinion_on_seriousness(judge_llm):
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await _describe(session, state, "She has a cough.", 1)
        result = await session.run(
            user_input="It's a bit hard for her to breathe sometimes... is that serious?"
        )
        await (
            result.expect[-1]
            .is_message(role="assistant")
            .judge(
                judge_llm,
                intent=(
                    "Gives no opinion on whether the symptom is serious, no reassurance, no diagnosis "
                    "and no treatment advice. It may say the team can answer that."
                ),
            )
        )


async def test_backend_failure_goes_to_transfer(ended, monkeypatch):
    monkeypatch.setenv("MOCK_FAIL", "submit_risk_assessment")
    state = make_state(SEED)
    async with open_session(state) as session:
        await _start(session, state)
        await _describe(session, state, "She has a cough.", 1)
        targets = await _answer_until_done(session, state, NO)
        await wait_closed(session)
    assert targets == ["TransferAgent"]
    assert (state.risk.disposition, state.risk.submitted) == ("error", False)
    assert state.outcome.reason == "backend_error"
