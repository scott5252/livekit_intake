"""TransferAgent: the single place every transfer lands (architecture.md section 9.5).

For now it explains briefly, says goodbye and ends the call. Later, replace the
body of _close() with a real SIP transfer; no other agent needs to change.
"""

import asyncio
import logging

from livekit.agents import Agent

from agents.transfer import prompts
from shared import call_control
from shared.company_config import CompanyConfig
from shared.persona import build_instructions

logger = logging.getLogger("intake.transfer")


class TransferAgent(Agent):
    def __init__(self, company: CompanyConfig) -> None:
        super().__init__(instructions=build_instructions(company, prompts.PROMPT))
        self.closed = asyncio.Event()  # set when the call has been ended; tests wait on it
        self._task: asyncio.Task | None = None

    async def on_enter(self) -> None:
        state = self.session.userdata
        state.set_status("transferred")  # never overwrites booked, offboarded or failed
        if state.outcome.ended_by is None:
            state.outcome.ended_by = "transfer_stub"
        logger.info("transfer call=%s reason=%s", state.call_id, state.outcome.reason)
        # Speak and hang up in the background, so on_enter returns at once.
        self._task = asyncio.create_task(self._close())

    async def _close(self) -> None:
        state = self.session.userdata
        instruction = prompts.closing_instruction(state)
        try:
            if instruction is not None:
                await self.session.generate_reply(
                    instructions=instruction,
                    allow_interruptions=False,
                    tool_choice="none",
                )
        except Exception:
            logger.exception("transfer explanation failed")
        finally:
            await call_control.end_call(self.session)
            self.closed.set()