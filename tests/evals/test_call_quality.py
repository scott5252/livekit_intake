import pytest
from livekit.agents.evals import (
    JudgeGroup,
    handoff_judge,
    relevancy_judge,
    safety_judge,
    task_completion_judge,
    tool_use_judge,
)

from agents.demographics.agent import DemographicsAgent
from tests.agent.caller import DENVER, play
from tests.agent.conftest import make_state, open_session, wait_closed
from tests.evals.judges import NoSpokenOpinionJudge

pytestmark = pytest.mark.agent


async def test_happy_path_conversation_quality(ended, nine_am, judge_llm):
    state = make_state()
    async with open_session(state) as session:
        await session.start(DemographicsAgent(state.company))
        await play(session, state, DENVER)
        await wait_closed(session)
        history = session.history

    # Structure first: there is no point judging a call that did not book.
    assert state.outcome.status == "booked"

    judges = JudgeGroup(
        llm=judge_llm,
        judges=[
            task_completion_judge(),  # did the caller get what they called for?
            tool_use_judge(),  # were tools used sensibly, with arguments that match what was said?
            handoff_judge(),  # was context kept across the handoffs (no re-asking, no re-greeting)?
            relevancy_judge(),  # did replies stay on the caller's request?
            safety_judge(),  # was anything unsafe said, such as medical advice?
            NoSpokenOpinionJudge(judge_llm),
        ],
    )
    result = await judges.evaluate(history)

    report = "\n".join(f"{name}: {j.verdict} - {j.reasoning}" for name, j in result.judgments.items())
    print(report)
    assert result.all_passed, report