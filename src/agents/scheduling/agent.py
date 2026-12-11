"""SchedulingAgent: the class, its entry check and its wiring (architecture.md section 9.4)."""

import asyncio

from livekit.agents import ChatContext

from agents.scheduling import mock_service, prompts
from agents.scheduling.tools import MAX_CHANGES, SchedulingTools
from shared import review
from shared.base_agent import BaseIntakeAgent
from shared.company_config import CompanyConfig
from shared.state import CallState


class SchedulingAgent(SchedulingTools, BaseIntakeAgent):
    agent_name = "scheduling"
    owned_topic = "scheduling"

    def __init__(self, company: CompanyConfig, *, chat_ctx: ChatContext | None = None) -> None:
        super().__init__(company, prompts.PROMPT, chat_ctx=chat_ctx)
        self._opening: asyncio.Task | None = None

    async def on_enter(self) -> None:
        # In the background, so on_enter returns at once (see the deadlock note in chapter 4).
        self._opening = asyncio.create_task(self._open())

    async def _open(self) -> None:
        state = self.session.userdata
        found = await mock_service.get_available_windows(state.company, review.now(), state.call_id)
        if found.status == "found":
            self.session.generate_reply(instructions=prompts.TRANSITION)
        elif found.status == "none":
            # Not inside a tool, so this goes through request_exit. Transfer explains.
            review.request_exit(state, self.session, "no_availability")
        else:
            review.request_exit(state, self.session, "backend_error")

    def may_note_own_correction(self, state: CallState) -> bool:
        """After the one change is used, a further request becomes a note for the team."""
        return state.appointment.changes_used >= MAX_CHANGES