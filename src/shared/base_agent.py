"""BaseIntakeAgent: what the four intake agents share (architecture.md sections 7.1, 8.5).

Shared tools, the handoff helper, and to_transfer(). TransferAgent and ClosingAgent
do not extend this class: they have no tools.
"""

from typing import ClassVar, Literal

from livekit.agents import Agent, ChatContext, RunContext

from shared import persona, review, safety
from shared.company_config import CompanyConfig
from shared.persona import build_instructions
from shared.state import AGENT_FOR_TOPIC, CallState, FollowUp, Note
from shared.tool_result import intake_tool, refuse, result

WHY_TO_REASON = {
    "asked_for_person": "human_requested",
    "asked_for_spanish": "spanish_requested",
    "not_getting_anywhere": "unable_to_collect",
}

# Which agent owns each thing a caller might ask to correct.
FIELD_OWNER = {
    "name": "demographics",
    "phone": "demographics",
    "address": "demographics",
    "date_of_birth": "demographics",
    "legal_sex": "demographics",
    "insurance": "insurance",
    "symptoms": "risk_stratification",
    "appointment": "scheduling",
}

CorrectionField = Literal[
    "name", "phone", "address", "date_of_birth", "legal_sex", "insurance", "symptoms", "appointment"
]


def handoff_context(state: CallState, next_agent: str) -> ChatContext:
    """The one message the next agent starts with (architecture 7.1)."""
    state.stalled_turns = 0  # a handoff is progress
    ctx = ChatContext()
    ctx.add_message(role="system", content=state.summary_for(next_agent))
    return ctx


class BaseIntakeAgent(Agent):
    # Each subclass sets these.
    agent_name: ClassVar[str] = ""
    owned_topic: ClassVar[str | None] = None  # the note_for_later topic this agent collects itself
    required_fields: ClassVar[frozenset[str]] = frozenset()
    optional_fields: ClassVar[frozenset[str]] = frozenset()
    hints: ClassVar[dict[str, str]] = {}  # help for caller_cannot_provide, per field
    transition: ClassVar[str | None] = None  # guidance for the first line after a handoff
    min_endpointing_delay: ClassVar[float | None] = None  # seconds; longer for agents that collect numbers

    def __init__(
        self,
        company: CompanyConfig,
        prompt: str,
        *,
        chat_ctx: ChatContext | None = None,
        tools: list | None = None,
    ) -> None:
        options: dict = {}
        if chat_ctx is not None:
            options["chat_ctx"] = chat_ctx
        options["tools"] = [*(tools or []), *safety.build_tools(company)]
        if self.min_endpointing_delay is not None:
            options["turn_handling"] = {"endpointing": {"min_delay": self.min_endpointing_delay}}
        super().__init__(
            instructions=build_instructions(company, prompt, shared_tools=True),
            **options,
        )

    async def on_enter(self) -> None:
        if self.transition:
            # Not awaited: on_enter may be running inside the tool call that handed off.
            self.session.generate_reply(instructions=self.transition)

    # --- Helpers ---------------------------------------------------------------------

    def to_transfer(self, state: CallState, reason: str) -> Agent:
        """Set the reason and return the Transfer agent, for a tool to return."""
        return review.transfer_agent(state, reason)

    def may_note_own_correction(self, state: CallState) -> bool:
        """Scheduling overrides this once its single change is used (chapter 10)."""
        return False

    # --- Shared tools ----------------------------------------------------------------

    @intake_tool(persona.REQUEST_HUMAN)
    async def request_human(
        self,
        ctx: RunContext[CallState],
        why: Literal["asked_for_person", "asked_for_spanish", "not_getting_anywhere"],
    ):
        return self.to_transfer(ctx.userdata, WHY_TO_REASON[why])

    @intake_tool(persona.CALLER_DECLINED)
    async def caller_declined(self, ctx: RunContext[CallState], what: str):
        return self.to_transfer(ctx.userdata, "declined")

    @intake_tool(persona.CALLER_CANNOT_PROVIDE)
    async def caller_cannot_provide(self, ctx: RunContext[CallState], field: str):
        state = ctx.userdata
        if field in self.optional_fields:
            return result(next_action="continue")  # optional: move on without it
        if field not in self.required_fields:
            return refuse(
                "unknown_field",
                f"field must be one of: {', '.join(sorted(self.required_fields))}",
                next_action="continue",
            )
        if review.register_attempt(state, f"cannot:{field}"):
            return self.to_transfer(state, "unable_to_collect")
        hint = self.hints.get(field, "Offer to wait while they look, or ask if someone nearby knows.")
        return refuse(
            "cannot_provide",
            f"{hint} If they still cannot give it, call caller_cannot_provide again for this field.",
            next_action="ask_again",
        )

    @intake_tool(persona.CALLER_NEEDS_A_MOMENT, progress=False)
    async def caller_needs_a_moment(self, ctx: RunContext[CallState]):
        if review.start_hold(ctx.userdata, self.agent_name):
            return result(next_action="wait")
        return result(next_action="continue")  # all holds used; the silence rule applies

    @intake_tool(persona.NOTE_CALLER_NEEDS, progress=False)
    async def note_caller_needs(
        self,
        ctx: RunContext[CallState],
        need: Literal["speak_slowly", "speak_up", "repeat_often", "short_questions"],
    ):
        state = ctx.userdata
        if need not in state.caller_needs:
            state.caller_needs.append(need)
        return result(recorded={"need": need}, next_action="continue")

    @intake_tool(persona.NOTE_FOR_LATER, progress=False)
    async def note_for_later(
        self,
        ctx: RunContext[CallState],
        topic: Literal["insurance", "symptoms", "scheduling"],
        caller_words: str,
    ):
        state = ctx.userdata
        if topic == self.owned_topic:
            return refuse(
                "own_topic", "This is part of your own job. Record it with your own tool.",
                next_action="use_own_tool",
            )
        state.carry_forward.append(
            Note(
                for_agent=AGENT_FOR_TOPIC[topic],
                topic=topic,
                caller_words=caller_words,
                noted_by=self.agent_name,
            )
        )
        return result(recorded={"topic": topic}, next_action="continue")

    @intake_tool(persona.NOTE_CORRECTION_REQUEST, progress=False)
    async def note_correction_request(
        self, ctx: RunContext[CallState], field: CorrectionField, caller_words: str
    ):
        state = ctx.userdata
        owner = FIELD_OWNER[field]
        if owner == self.agent_name and not self.may_note_own_correction(state):
            return refuse(
                "own_field", "This is part of your own job. Change it with your own tool.",
                next_action="use_own_tool",
            )
        state.follow_ups.append(
            FollowUp(owner_agent=owner, field=field, caller_words=caller_words, noted_by=self.agent_name)
        )
        return result(recorded={"field": field}, next_action="continue")