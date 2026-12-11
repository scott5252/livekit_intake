"""InsuranceAgent: the class and its handoff wiring (architecture.md section 9.2)."""

from livekit.agents import Agent, ChatContext

from agents.risk_stratification.agent import RiskStratificationAgent
from agents.insurance import prompts
from agents.insurance.tools import InsuranceTools
from agents.not_built import NotBuiltYetAgent
from shared.base_agent import BaseIntakeAgent, handoff_context
from shared.company_config import CompanyConfig
from shared.state import CallState


class InsuranceAgent(InsuranceTools, BaseIntakeAgent):
    agent_name = "insurance"
    owned_topic = "insurance"
    required_fields = frozenset({"insurer", "member_id"})
    hints = prompts.HINTS
    transition = prompts.TRANSITION
    min_endpointing_delay = 1.0  # people pause while reading a member ID

    def __init__(
        self, company: CompanyConfig, *, chat_ctx: ChatContext | None = None
    ) -> None:
        super().__init__(company, prompts.PROMPT, chat_ctx=chat_ctx)

    def next_agent(self, state: CallState) -> Agent:
        # Chapter 9 replaces this with RiskStratificationAgent.
        return RiskStratificationAgent(
            state.company, chat_ctx=handoff_context(state, "risk_stratification")
        )
