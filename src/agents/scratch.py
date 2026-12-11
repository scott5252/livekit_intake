"""A throwaway agent for chapter 5. Delete it in chapter 6."""

from shared.base_agent import BaseIntakeAgent
from shared.company_config import CompanyConfig

PROMPT = """\
# Your job

Chat briefly with the caller and find out their favourite colour.

# What you need

favourite_colour (required).

# Do not

Ask about insurance, symptoms or appointment times.
"""


class ScratchAgent(BaseIntakeAgent):
    agent_name = "scratch"
    required_fields = frozenset({"favourite_colour"})
    hints = {"favourite_colour": "Suggest they think of the colour of something they own and like."}

    def __init__(self, company: CompanyConfig) -> None:
        super().__init__(company, PROMPT)