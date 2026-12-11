"""A placeholder for an agent that a later chapter builds. It says nothing and ends the call."""

import asyncio
import logging

from livekit.agents import Agent

from shared import call_control

logger = logging.getLogger("intake")


class NotBuiltYetAgent(Agent):
    def __init__(self, name: str) -> None:
        super().__init__(instructions="Say nothing.")
        self._name = name
        self.closed = asyncio.Event()
        self._task: asyncio.Task | None = None

    async def on_enter(self) -> None:
        logger.warning("the '%s' agent is not built yet; ending the call here", self._name)
        self._task = asyncio.create_task(self._close())

    async def _close(self) -> None:
        await call_control.end_call(self.session)
        self.closed.set()