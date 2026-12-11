"""A scripted caller for end-to-end tests. It decides what to say from CallState, never from wording.

This is a fixture, not a simulated user: its sentences are ordinary ones a caller might say.
"""

from dataclasses import dataclass

from agents.demographics.tools import required_missing
from shared.state import CallState


@dataclass(frozen=True)
class Persona:
    details: str
    insurer: str = "Aetna"
    member_id: str = "W 1 2 3 4 5 6 7 8 1"
    symptom: str = "I've had a bad cough since Sunday."
    preference: str = "Tomorrow morning would be best."


DENVER = Persona(
    details=(
        "It's for me. My name is Sam Reed. My number is 303 555 0142 and yes, texts are fine. "
        "I live at 1425 Larimer Street in Denver, Colorado, 80202, no apartment number. "
        "My date of birth is March 9th, 1960, and I'm male."
    )
)

DALLAS = Persona(
    details=(
        "It's for me. My name is Sam Reed. My number is 214 555 0142 and yes, texts are fine. "
        "I live at 500 Main Street in Dallas, Texas, 75201, no apartment number. "
        "My date of birth is March 9th, 1960, and I'm male."
    )
)


def next_line(state: CallState, who: Persona) -> str:
    d, ins, risk, appt = state.demographics, state.insurance, state.risk, state.appointment

    if not d.saved:
        if required_missing(state):
            return who.details
        if "phone" not in state.reviews:
            return "I think that's everything. Could you read my details back?"
        return "Yes, that's all correct."

    if not ins.saved:
        if ins.insurer_id is None:
            return f"I have {who.insurer}." if not state.lookup_ids["insurer"] else f"Yes, {who.insurer}."
        if ins.member_id is None:
            return f"The member ID is {who.member_id}."
        return "Yes, that's right."

    if not risk.submitted:
        if not risk.symptoms:
            return who.symptom if not state.lookup_ids["symptom"] else "Yes, a cough."
        if not risk.screening_started:
            return "That's everything, there's nothing else."
        return "No."

    if not appt.booked_window_id:
        if not appt.offered_windows:
            return who.preference
        return "Yes, that one works. Please book it."

    return "No, that's everything. Thank you, goodbye."


async def play(session, state: CallState, who: Persona, max_turns: int = 30) -> list[str]:
    """Run caller turns until the call reaches Transfer or Closing. Returns the agents visited, in order."""
    visited = [type(session.current_agent).__name__]
    for _ in range(max_turns):
        if visited[-1] in ("TransferAgent", "ClosingAgent"):
            return visited
        await session.run(user_input=next_line(state, who))
        name = type(session.current_agent).__name__
        if name != visited[-1]:
            visited.append(name)
    raise AssertionError(f"call did not end in {max_turns} turns; visited {visited}; state {state.to_dict()}")