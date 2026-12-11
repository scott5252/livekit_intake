"""ClosingAgent: the goodbye after a booked visit, then hang up.

Used by Scheduling's finish_call (ended_by="goodbye") and by the limits after a
booking (ended_by="limit"). It never mentions a transfer.
"""

import asyncio
import logging

from livekit.agents import Agent

from agents.closing import prompts
from shared import call_control
from shared.company_config import CompanyConfig
from shared.persona import build_instructions

logger = logging.getLogger("intake.closing")


class ClosingAgent(Agent):
    def __init__(self, company: CompanyConfig, ended_by: str) -> None:
        super().__init__(instructions=build_instructions(company, prompts.PROMPT))
        self._ended_by = ended_by
        self._goodbye = company.closing.goodbye
        self.closed = asyncio.Event()
        self._task: asyncio.Task | None = None

    async def on_enter(self) -> None:
        state = self.session.userdata
        if state.outcome.ended_by is None:
            state.outcome.ended_by = self._ended_by
        self._task = asyncio.create_task(self._close())

    async def _close(self) -> None:
        try:
            await self.session.generate_reply(
                instructions=self._goodbye,
                allow_interruptions=False,
                tool_choice="none",
            )
        except Exception:
            logger.exception("goodbye failed")
        finally:
            await call_control.end_call(self.session)
            self.closed.set()