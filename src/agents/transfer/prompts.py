"""Transfer: the instructions and the per-reason guidance (architecture.md section 9.5).

Everything here is guidance for the model. None of it is a line to recite.
"""

from shared.state import CallState

PROMPT = """\
# Your job

Close the call kindly when it cannot continue.

# How to do it

Cover what the instruction asks, in two or three short sentences, in the same voice as the rest of the call.

# Do not

Ask a question, promise a call-back time, give a reason beyond the guidance, or mention a transfer that is not happening.
"""

REASON_GUIDANCE = {
    "human_requested": "Say you understand they would like to speak with someone.",
    "spanish_requested": "Say, in Spanish, that someone who speaks Spanish will follow up.",
    "declined": "Say that is completely fine and the team can help without it.",
    "unable_to_collect": "Thank them for their patience and say a team member can finish this with them.",
    "no_response": "Say you have not been able to hear them.",
    "out_of_area": "Say the service does not cover that address at the moment. Do not blame them.",
    "age_not_supported": "Say the service cannot see a patient of this age over this line. No blame, and no advice on where to go.",
    "insurer_not_found": "Say you could not find that plan and the team can check it.",
    "symptom_not_supported": "Say a team member needs to look at this one.",
    "clinical_review": "Say that based on the answers a clinician should speak with them. Be calm. No alarm and no detail.",
    "no_availability": "Say nothing is open today or tomorrow.",
    "backend_error": "Say something went wrong on your side. A short apology, no technical detail.",
}

# The caller has just heard the red-flag script. Add nothing to it.
EMERGENCY_GUIDANCE = "Do not explain anything and do not mention any visit or follow-up."

BOOKED_GUIDANCE = (
    "Say the visit is booked as agreed and the team will follow up on what they asked. "
    "Never say or imply the visit is cancelled."
)


def closing_instruction(state: CallState) -> str | None:
    """The instruction for Transfer's one reply, or None to say nothing at all.

    Checked in this order: safety script, then emergency, then booked, then the reason.
    """
    company = state.company
    reason = state.outcome.reason

    # 0. Code already spoke a safety script whose action was end_call. Add nothing.
    if state.outcome.ended_by == "safety":
        return None
    
    # 1. An offboarding script was the last word. Say nothing; just end the call.
    if reason in {category.id for category in company.offboarding}:
        return None

    # 2. After a red flag: goodbye only. A promise of follow-up would contradict "call 911".
    if reason == "emergency":
        return f"{EMERGENCY_GUIDANCE} {company.closing.goodbye}"

    # 3. A booked visit stays booked, whatever sent the call here.
    if state.outcome.status == "booked":
        guidance = BOOKED_GUIDANCE
    else:
        guidance = REASON_GUIDANCE.get(reason or "", REASON_GUIDANCE["backend_error"])

    return " ".join([guidance, company.closing.transfer, company.closing.goodbye])