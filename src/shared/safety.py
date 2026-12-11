"""Safety concerns and red flags (architecture.md section 10).

The model only decides that a category applies. Everything after that is code:
the verbatim script, the outcome, and the end of the call.
"""

import logging

from livekit.agents import RunContext, function_tool

from shared import mock_service, review
from shared.company_config import CompanyConfig, SafetyItem
from shared.state import CallState, FollowUp
from shared.tool_result import run_tool

logger = logging.getLogger("intake.safety")

SAFETY_RULES = """\
# Safety

- If the caller says something that fits a category in report_safety_concern, call it at once. Say nothing first.
- If the caller describes an emergency sign listed in report_red_flag, call it at once. Say nothing first.
- These two come before everything else, including your own job. Do not ask a question to check, do not give advice, and do not try to word a response yourself.
"""


# --- Tool descriptions, built from config -------------------------------------------------


def _describe(item: SafetyItem) -> str:
    text = f"- {item.id}: {item.description}"
    if item.examples:
        text += " Examples: " + "; ".join(f'"{e}"' for e in item.examples) + "."
    if item.not_examples:
        text += " NOT this: " + "; ".join(f'"{e}"' for e in item.not_examples) + "."
    return text


def _schema(name: str, intro: str, arg: str, items: list[SafetyItem]) -> dict:
    return {
        "name": name,
        "description": intro + "\n" + "\n".join(_describe(i) for i in items),
        "parameters": {
            "type": "object",
            "properties": {arg: {"type": "string", "enum": [i.id for i in items]}},
            "required": [arg],
        },
    }


CONCERN_INTRO = (
    "Reports a safety concern so the caller is given the right help line. "
    "Call this immediately when what the caller says fits one of these categories by meaning. "
    "Do not use it for an ordinary symptom or injury. Categories:"
)
RED_FLAG_INTRO = (
    "Reports an emergency sign so the caller is told to get emergency care. "
    "Call this immediately when the caller describes one of these, at any point in the call. "
    "Do not use it for mild or long-standing symptoms. Signs:"
)


# --- What happens when one is reported ------------------------------------------------------


async def _speak(ctx: RunContext[CallState], lines: list[str]) -> None:
    await ctx.wait_for_playout()
    for line in lines:
        # Verbatim, from config, and the caller cannot talk over it.
        await ctx.session.say(line, allow_interruptions=False)


def _record(state: CallState, item: SafetyItem, reason: str) -> None:
    """Outcome rules shared by both flows (sections 10.2 and 10.3)."""
    if state.booked:
        # The visit stays booked. A person must review it.
        state.follow_ups.append(
            FollowUp(
                owner_agent="scheduling",
                field="appointment",
                caller_words=f"{item.id} was reported after the visit was booked",
                noted_by="safety",
            )
        )
    if item.action == "end_call":
        state.set_status("offboarded")  # never overwrites booked
        state.outcome.ended_by = "safety"


async def handle_concern(ctx: RunContext[CallState], category_id: str):
    state = ctx.userdata
    item = next((c for c in state.company.offboarding if c.id == category_id and c.enabled), None)
    if item is None:
        logger.warning("unknown or disabled safety category %r; treating as a request for a person", category_id)
        return review.transfer_agent(state, "human_requested")

    lines = [state.company.offboarding_preface, item.script]
    if item.repeat_script:
        lines.append(item.script)
    await _speak(ctx, lines)

    outcome = await mock_service.offboard_patient(state, reason=item.id)
    if not outcome.ok:
        logger.error("offboard_patient failed for call=%s; the call still ends", state.call_id)

    state.set_status("offboarded")
    _record(state, item, item.id)
    # Transfer says nothing after a safety script; it only ends the call.
    return review.transfer_agent(state, item.id)


async def handle_red_flag(ctx: RunContext[CallState], flag_id: str):
    state = ctx.userdata
    item = next((f for f in state.company.red_flags if f.id == flag_id and f.enabled), None)
    if item is None:
        logger.warning("unknown or disabled red flag %r; treating as a request for a person", flag_id)
        return review.transfer_agent(state, "human_requested")

    lines = [item.script, item.script] if item.repeat_script else [item.script]
    await _speak(ctx, lines)  # no preface for a red flag

    _record(state, item, "emergency")
    # No backend call, and risk.disposition is left alone: the result lives in outcome.
    return review.transfer_agent(state, "emergency")


# --- The two tools ---------------------------------------------------------------------------


def build_tools(company: CompanyConfig) -> list:
    """report_safety_concern and report_red_flag, with enums holding only the enabled ids."""
    categories = [c for c in company.offboarding if c.enabled]
    flags = [f for f in company.red_flags if f.enabled]
    tools = []

    if categories:

        @function_tool(raw_schema=_schema("report_safety_concern", CONCERN_INTRO, "category_id", categories))
        async def report_safety_concern(raw_arguments: dict, context: RunContext):
            return await run_tool(
                context.userdata,
                "report_safety_concern",
                raw_arguments,
                lambda: handle_concern(context, raw_arguments.get("category_id", "")),
            )

        tools.append(report_safety_concern)

    if flags:

        @function_tool(raw_schema=_schema("report_red_flag", RED_FLAG_INTRO, "flag_id", flags))
        async def report_red_flag(raw_arguments: dict, context: RunContext):
            return await run_tool(
                context.userdata,
                "report_red_flag",
                raw_arguments,
                lambda: handle_red_flag(context, raw_arguments.get("flag_id", "")),
            )

        tools.append(report_red_flag)

    return tools