"""Entrypoint: resolve the company, build the state and the session, start the first agent."""

import asyncio
import json
import logging
import os
import uuid
from pathlib import Path

from dotenv import load_dotenv
from livekit import rtc
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    TurnHandlingOptions,
    cli,
    inference,
    room_io,
)
from livekit.plugins import ai_coustics
from agents.demographics.agent import DemographicsAgent
from agents.insurance.agent import InsuranceAgent
from agents.risk_stratification.agent import RiskStratificationAgent 
from agents.scheduling.agent import SchedulingAgent
from shared.base_agent import handoff_context

load_dotenv(".env.local")

from agents.closing.agent import ClosingAgent  # noqa: E402
from agents.transfer.agent import TransferAgent  # noqa: E402
from shared import call_control, company_config, review  # noqa: E402
from shared.company_resolver import resolve  # noqa: E402
from shared.state import CallState  # noqa: E402

logger = logging.getLogger("intake")

LLM_MODEL = "google/gemma-4-31b-it"
DEFAULT_START_AGENT = "demographics"  

# Load every config file once, when the worker starts. A broken file stops it here.
COMPANY_IDS = company_config.validate_all()
PHONES = company_config.load_phone_numbers()

# shared/ never imports agents/. Hand review.py the two agents that end a call.
review.set_exit_factories(
    transfer=lambda state, reason: TransferAgent(state.company),
    closing=lambda state, ended_by: ClosingAgent(state.company, ended_by),
)


# --- Starting agents -----------------------------------------------------------------


def make_agent(name: str, state: CallState) -> Agent:
    """Build the agent named by START_AGENT."""
    if name == "demographics":
        return DemographicsAgent(state.company)
    if name == "insurance":
        return InsuranceAgent(state.company, chat_ctx=handoff_context(state, "insurance"))
    if name == "risk_stratification":
        d = state.demographics
        if d.dob is None or d.legal_sex is None:
            raise SystemExit("START_AGENT=risk_stratification needs a seed with date of birth and legal sex")
        return RiskStratificationAgent(
            state.company, chat_ctx=handoff_context(state, "risk_stratification")
        )
    if name == "scheduling":
        return SchedulingAgent(state.company, chat_ctx=handoff_context(state, "scheduling"))
    if name == "transfer":
        return TransferAgent(state.company)
    raise SystemExit(f"START_AGENT='{name}' is not a known agent")


def build_state(company_id: str, *, dialed: str | None, caller: str | None) -> CallState:
    """A fresh CallState, or one loaded from the SEED_STATE file."""
    company = company_config.load(company_id)
    seed = os.environ.get("SEED_STATE")
    if not seed:
        return CallState(
            call_id=uuid.uuid4().hex[:12], company=company, dialed_number=dialed, caller_number=caller
        )
    state = CallState.from_dict(json.loads(Path(seed).read_text()), company)
    logger.info("loaded seed %s", seed)
    return state


# --- End of call -----------------------------------------------------------------------

_logged: set[str] = set()


def end_of_call(state: CallState) -> None:
    """Runs however the call ends. Logs the final state exactly once."""
    if state.call_id in _logged:
        return
    _logged.add(state.call_id)
    if state.outcome.ended_by is None:
        state.outcome.ended_by = "caller"
        state.set_status("abandoned")
    # Development only: this log contains patient details (architecture 14.1).
    logger.info("final state: %s", json.dumps(state.to_dict()))
    logger.info("follow_ups: %s", json.dumps(state.to_dict()["follow_ups"]))


# --- A model that fails (architecture 8.9) -----------------------------------------------

_tasks: set[asyncio.Task] = set()


def on_error(ev, session: AgentSession, state: CallState) -> None:
    error = ev.error
    if getattr(error, "recoverable", True):
        logger.warning("recoverable error, the session will retry: %s", error)
        return
    logger.error("unrecoverable error call=%s: %s", state.call_id, error)
    state.outcome.reason = "backend_error"
    if state.outcome.ended_by is None:
        state.outcome.ended_by = "error"
    state.set_status("failed")
    task = asyncio.create_task(_say_failure_and_end(session, state))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _say_failure_and_end(session: AgentSession, state: CallState) -> None:
    try:
        # Verbatim, from config. If text-to-speech is what failed, nothing can be spoken.
        await session.say(state.company.failure_message, allow_interruptions=False)
    except Exception:
        logger.exception("could not speak the failure message")
    await call_control.end_call(session)


# --- The job -----------------------------------------------------------------------------


async def _sip_numbers(ctx: JobContext) -> tuple[str | None, str | None]:
    """(dialed number, caller number) from the SIP participant, if this is a phone call."""
    if ctx.is_fake_job():
        return None, None  # console mode: no room, no caller
    try:
        participant = await asyncio.wait_for(
            ctx.wait_for_participant(kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP), timeout=3
        )
    except asyncio.TimeoutError:
        return None, None  # not a phone call (for example the web Agent Console)
    attributes = participant.attributes
    return attributes.get("sip.trunkPhoneNumber"), attributes.get("sip.phoneNumber")


server = AgentServer()


@server.rtc_session(agent_name="intake-agent")
async def intake(ctx: JobContext) -> None:
    await ctx.connect()
    dialed, caller = await _sip_numbers(ctx)

    resolution = resolve(
        metadata=ctx.job.metadata,
        env_company_id=os.environ.get("COMPANY_ID"),
        dialed_number=dialed,
        phones=PHONES,
        known_ids=COMPANY_IDS,
    )
    state = build_state(resolution.company_id, dialed=dialed, caller=caller)
    ctx.log_context_fields = {"room": ctx.room.name, "call_id": state.call_id}
    logger.info("company=%s (from %s)", resolution.company_id, resolution.source)

    voice = state.company.voice
    session = AgentSession[CallState](
        userdata=state,
        llm=inference.LLM(model=LLM_MODEL),
        stt=inference.STT(model=voice.stt_model),
        tts=inference.TTS(model=voice.tts_model, voice=voice.voice_id),
        turn_handling=TurnHandlingOptions(
            turn_detection=inference.TurnDetector(),
            preemptive_generation={"enabled": True},
        ),
        user_away_timeout=review.SILENCE_SECONDS,
    )

    # Listeners are registered BEFORE the session starts, so no event is missed.
    review.attach(session, state)
    review.watch_silence(session, state)
    review.start_call_timer(session, state)

    session.on("error", lambda ev: on_error(ev, session, state))
    session.on("close", lambda ev: end_of_call(state))

    async def on_shutdown() -> None:
        end_of_call(state)

    ctx.add_shutdown_callback(on_shutdown)

    await session.start(
        agent=make_agent(os.environ.get("START_AGENT", DEFAULT_START_AGENT), state),
        room=ctx.room,
        room_options=room_io.RoomOptions(
            audio_input=room_io.AudioInputOptions(
                noise_cancellation=ai_coustics.audio_enhancement(
                    model=ai_coustics.EnhancerModel.QUAIL_VF_S
                ),
            ),
        ),
    )


if __name__ == "__main__":
    cli.run_app(server)