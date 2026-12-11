from livekit.agents import Agent, ChatContext

from agents.scheduling.agent import SchedulingAgent
from agents.risk_stratification import prompts
from agents.risk_stratification.tools import RiskTools
from shared.base_agent import BaseIntakeAgent, handoff_context
from shared.company_config import CompanyConfig
from shared.state import CallState


class RiskStratificationAgent(RiskTools, BaseIntakeAgent):
    agent_name = "risk_stratification"
    owned_topic = "symptoms"
    transition = prompts.TRANSITION

    def __init__(
        self, company: CompanyConfig, *, chat_ctx: ChatContext | None = None
    ) -> None:
        prompt = prompts.PROMPT.replace("{max_symptoms}", str(company.max_symptoms))
        super().__init__(company, prompt, chat_ctx=chat_ctx)

    def next_agent(self, state: CallState) -> Agent:
        # Chapter 10 replaces this with SchedulingAgent.
        return SchedulingAgent(state.company, chat_ctx=handoff_context(state, "scheduling"))
