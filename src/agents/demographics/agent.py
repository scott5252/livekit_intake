"""DemographicsAgent: the class and its handoff wiring (architecture.md section 9.1)."""

from livekit.agents import Agent, ChatContext

from agents.demographics import prompts
from agents.insurance.agent import InsuranceAgent
from agents.demographics.tools import DemographicsTools
from shared.base_agent import BaseIntakeAgent, handoff_context
from shared.company_config import CompanyConfig
from shared.state import CallState


class DemographicsAgent(DemographicsTools, BaseIntakeAgent):
    agent_name = "demographics"
    required_fields = frozenset(
        {"phone", "street", "city", "state", "zip", "date_of_birth", "legal_sex", "patient_first_name", "patient_last_name"}
    )
    optional_fields = frozenset({"unit"})
    hints = prompts.HINTS
    min_endpointing_delay = 1.0  # people pause while reading out a number

    def __init__(self, company: CompanyConfig, *, chat_ctx: ChatContext | None = None) -> None:
        super().__init__(company, prompts.PROMPT, chat_ctx=chat_ctx)
        self._greeting = company.greeting

    async def on_enter(self) -> None:
        greeting = self._greeting
        # Verbatim, from config. The only fixed words this agent ever speaks.
        await self.session.say(
            greeting.upfront_disclaimer,
            allow_interruptions=greeting.disclaimer_interruptible,
        )
        if greeting.offer_spanish:
            await self.session.say(
                greeting.spanish_offer_text,
                allow_interruptions=greeting.disclaimer_interruptible,
            )
        self.session.generate_reply(instructions=prompts.TRANSITION_OPENING)

    def next_agent(self, state: CallState) -> Agent:
        # Chapter 7 replaces this with InsuranceAgent.
        return InsuranceAgent(state.company, chat_ctx=handoff_context(state, "insurance"))