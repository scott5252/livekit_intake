"""Scheduling tools (architecture.md section 9.4)."""

from typing import Literal

from livekit.agents import RunContext

from agents.scheduling import mock_service, prompts, slots
from shared import review
from shared.state import CallState, FollowUp
from shared.tool_result import intake_tool, refuse, result

MAX_CHANGES = 1


def check_window(state: CallState, window_id: str) -> dict | None:
    """The two guards shared by book_window and change_booking. None when the window may be booked."""
    offered_on = state.appointment.offered_windows.get(window_id)
    if offered_on is None:
        return refuse(
            "not_offered", "Only a window returned by find_windows on this call can be booked. Search first.",
            next_action="offer_choices",
        )
    if state.user_turn <= offered_on:
        return refuse(
            "not_heard_yet",
            "This window was only just offered. Offer it to the caller and wait for them to agree.",
            next_action="await_confirmation",
        )
    return None


class SchedulingTools:
    """Tool methods for SchedulingAgent."""

    async def _fresh_options(self, state: CallState) -> list[dict]:
        """Up to two bookable windows, for a result that has to offer alternatives."""
        found = await mock_service.get_available_windows(state.company, review.now(), state.call_id)
        if not found.ok:
            return []
        options = found.data["slots"][: slots.MAX_OFFERED]
        for slot in options:
            state.appointment.offered_windows.setdefault(slot.window_id, state.user_turn)
        return [s.spoken() for s in options]

    @intake_tool(prompts.FIND_WINDOWS)
    async def find_windows(
        self,
        ctx: RunContext[CallState],
        day: Literal["today", "tomorrow", "any"] = "any",
        part_of_day: Literal["morning", "afternoon", "evening", "any"] = "any",
    ):
        state, appt = ctx.userdata, ctx.userdata.appointment

        # Before a booking, searches are limited. After one, changes_used is the bound instead.
        if not state.booked:
            if state.attempts.get("windows", 0) >= review.LIMITS["windows"]:
                return self.to_transfer(state, "no_availability")
            state.attempts["windows"] = state.attempts.get("windows", 0) + 1

        found = await mock_service.get_available_windows(state.company, review.now(), state.call_id)
        if not found.ok:
            return self.to_transfer(state, "backend_error")

        options = slots.matching(found.data["slots"], day, part_of_day, set(appt.offered_windows))
        if not options:
            return refuse(
                "no_other_windows",
                "No window matches that has not been offered already. Say so, and ask about another day "
                "or time of day, or go back to one already offered.",
                data={"already_offered": sorted(appt.offered_windows)},
            )
        for slot in options:
            appt.offered_windows[slot.window_id] = state.user_turn  # stamped with the caller turn
        return result(data={"windows": [s.spoken() for s in options]}, next_action="offer_choices")

    @intake_tool(prompts.BOOK_WINDOW)
    async def book_window(self, ctx: RunContext[CallState], window_id: str):
        state, appt = ctx.userdata, ctx.userdata.appointment
        if state.booked:
            return refuse(
                "already_booked", "A visit is already booked. To move it, use change_booking.",
                next_action="continue",
            )
        refused = check_window(state, window_id)
        if refused:
            return refused

        outcome = await mock_service.book_window(state, window_id, review.now())
        if outcome.status == "booked":
            # Set only now, after the backend said so.
            appt.booked_window_id = window_id
            appt.confirmation_id = outcome.data["confirmation_id"]
            state.outcome.status = "booked"
            return result(
                recorded={"booked": outcome.data["slot"].spoken()},
                data={"closing_guidance": state.company.closing.booked},
                next_action="continue",
            )
        if outcome.status == "no_longer_available":
            appt.offered_windows.pop(window_id, None)
            return refuse(
                "no_longer_available", "That window has just been taken. Apologize briefly and offer these.",
                next_action="offer_choices", data={"windows": await self._fresh_options(state)},
            )
        return self.to_transfer(state, "backend_error")

    @intake_tool(prompts.CHANGE_BOOKING)
    async def change_booking(self, ctx: RunContext[CallState], window_id: str):
        state, appt = ctx.userdata, ctx.userdata.appointment
        if not state.booked:
            return refuse("not_booked", "Nothing is booked yet. Use book_window.", next_action="continue")
        if window_id == appt.booked_window_id:
            return result(next_action="continue")  # the same window: nothing to do
        if appt.changes_used >= MAX_CHANGES:
            return refuse(
                "change_limit",
                "The one allowed change is used. Call note_correction_request, tell the caller the team "
                "will follow up, and keep the current booking.",
                next_action="continue",
            )
        refused = check_window(state, window_id)
        if refused:
            return refused

        # Book the new window FIRST. The old one is released only after that succeeds.
        outcome = await mock_service.book_window(state, window_id, review.now())
        if outcome.status == "no_longer_available":
            appt.offered_windows.pop(window_id, None)
            return refuse(
                "no_longer_available",
                "That window has just been taken. The original booking still stands. Say so and offer these.",
                next_action="offer_choices", data={"windows": await self._fresh_options(state)},
            )
        if outcome.status != "booked":
            return self.to_transfer(state, "backend_error")  # status stays "booked"; the original stands

        old_window = appt.booked_window_id
        appt.booked_window_id = window_id
        appt.confirmation_id = outcome.data["confirmation_id"]
        appt.changes_used += 1

        cancelled = await mock_service.cancel_window(state, old_window, review.now())
        if not cancelled.ok:
            # The caller keeps the new window. A person releases the old one.
            state.follow_ups.append(
                FollowUp(
                    owner_agent="scheduling", field="appointment",
                    caller_words=f"old window {old_window} could not be released after a change",
                    noted_by="scheduling",
                )
            )
        return result(
            recorded={"booked": outcome.data["slot"].spoken()},
            data={"closing_guidance": state.company.closing.booked},
            next_action="continue",
        )

    @intake_tool(prompts.FINISH_CALL)
    async def finish_call(self, ctx: RunContext[CallState]):
        state = ctx.userdata
        if not state.booked:
            return refuse("not_booked", "No visit is booked yet. Agree a window first.", next_action="continue")
        return review.closing_agent(state, "goodbye")