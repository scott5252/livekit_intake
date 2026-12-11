"""Hanging up, in one place (architecture.md section 9.5).

Kept in its own module so tests can replace end_call: there is no job and no
room in a test session.
"""

import logging

from livekit.agents import AgentSession, get_job_context

logger = logging.getLogger("intake.call")


async def end_call(session: AgentSession) -> None:
    """End the call. Await any last speech BEFORE calling this."""
    # 1. Close the session, letting anything still queued finish.
    session.shutdown(drain=True)

    # 2. Delete the room, which hangs up the phone caller.
    ctx = get_job_context(required=False)
    if ctx is None:
        return  # a test session: there is no job
    try:
        await ctx.delete_room()  # in console mode the SDK skips this and logs a warning
    except Exception:
        logger.exception("could not delete the room")