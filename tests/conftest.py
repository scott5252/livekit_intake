"""Shared pytest setup.

- Loads .env.local so tests can reach LiveKit Inference.
- Skips tests marked `agent` when credentials are missing, with a clear reason.
"""
import os

import pytest
from dotenv import load_dotenv
from livekit.agents import inference

load_dotenv(".env.local")

JUDGET_MODEL = "openai/gpt-4.1-mini"
AGENT_MODEL = "google/gemma-4-31b-it"

def _have_credentials() -> bool:
    return all(os.environ.get(k) for k in ("LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"))

def pytest_collection_modifyitems(config, items):
    if _have_credentials():
        return
    skip = pytest.mark.skip(reason="needs LIVEKIT_API_KEY and LIVEKIT_API_SECRET (see .env.local)")
    for item in items:
        if "agent" in item.keywords:
            item.add_marker(skip)

@pytest.fixture
async def judge_llm():
    """an LLM used only to judge replies. It is not the agent's own model."""
    async with inference.LLM(model=JUDGET_MODEL) as llm:
        yield llm