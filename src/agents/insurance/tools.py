"""Insurance tools (architecture.md section 9.2)."""

from livekit.agents import RunContext

from agents.insurance import matcher, mock_service, prompts
from shared import review
from shared.state import CallState
from shared.tool_result import intake_tool, refuse, result

REVIEW_ITEM = "insurance"


def missing(state: CallState) -> list[str]:
    ins = state.insurance
    if ins.self_pay is None:
        return ["coverage (insured or paying themselves)"]
    if ins.self_pay:
        return []
    out = []
    if ins.insurer_id is None:
        out.append("insurer")
    if ins.member_id is None:
        out.append("member_id")
    return out


def review_value(state: CallState) -> list:
    """One fingerprint covers all three, so any change needs a new read-back."""
    ins = state.insurance
    return [ins.self_pay, ins.insurer_id, ins.member_id]


def _next(state: CallState) -> str:
    return "ask_missing" if missing(state) else "read_back"


def _select(state: CallState, insurer_id: str) -> dict:
    """Record the insurer. Returns what was recorded, for the tool result."""
    ins = state.insurance
    insurer = state.company.insurer(insurer_id)
    if ins.insurer_id != insurer_id:
        ins.member_id = None  # the old ID belonged to the old insurer
    ins.self_pay = False
    ins.insurer_id = insurer.id
    ins.insurer_name = insurer.name
    return {"insurer": insurer.name}


class InsuranceTools:
    """Tool methods for InsuranceAgent."""

    @intake_tool(prompts.FIND_INSURER)
    async def find_insurer(self, ctx: RunContext[CallState], spoken_name: str):
        state = ctx.userdata
        found = matcher.find(
            spoken_name, state.company.insurers, state.demographics.address.state
        )

        if found.needs_carrier:
            return refuse(
                "needs_carrier",
                "That is a type of plan, not a company. Ask which company runs the plan, then search for that company.",
            )
        if not found.candidates:
            if review.register_attempt(state, "insurer"):
                return self.to_transfer(state, "insurer_not_found")
            return refuse(
                "no_match",
                "No match. Ask the caller to read the company name from the top of the card.",
            )

        review.reset_attempt(state, "insurer")
        for candidate in found.candidates:
            if candidate.id not in state.lookup_ids["insurer"]:
                state.lookup_ids["insurer"].append(candidate.id)
        candidates = [{"id": c.id, "name": c.name} for c in found.candidates]
        if len(found.candidates) == 1:
            # One match: record it here, so it cannot be skipped. The read-back before saving
            # is where the caller confirms it, and they can still switch until then.
            recorded = _select(state, found.candidates[0].id)
            return result(
                recorded=recorded,
                data={
                    "candidates": candidates,
                    "hint": "Recorded. If the caller says this is not their company, search again.",
                },
                missing=missing(state),
                next_action=_next(state),
            )
        return result(
            data={"candidates": candidates},
            missing=missing(state),
            next_action="offer_choices",
        )

    @intake_tool(prompts.SELECT_INSURER)
    async def select_insurer(self, ctx: RunContext[CallState], insurer_id: str):
        state = ctx.userdata
        if insurer_id not in state.lookup_ids["insurer"]:
            return refuse(
                "unknown_insurer_id",
                "Use an id returned by find_insurer on this call. Search first.",
            )
        return result(
            recorded=_select(state, insurer_id),
            missing=missing(state),
            next_action=_next(state),
        )

    @intake_tool(prompts.RECORD_MEMBER_ID)
    async def record_member_id(self, ctx: RunContext[CallState], member_id: str):
        state, ins = ctx.userdata, ctx.userdata.insurance
        if ins.insurer_id is None:
            return refuse(
                "no_insurer",
                "Find and select the insurance company first.",
                next_action="ask_missing",
                missing=missing(state),
            )
        cleaned = matcher.normalize_member_id(member_id)
        if cleaned is None:
            if review.register_attempt(state, "member_id"):
                return self.to_transfer(state, "unable_to_collect")
            return refuse(
                "invalid_member_id",
                "A member ID has at least three letters or digits. Ask for it one character at a time.",
                missing=missing(state),
            )
        ins.member_id = cleaned
        review.reset_attempt(state, "member_id")
        return result(
            recorded={"member_id": matcher.group_member_id(cleaned)},
            missing=missing(state),
            next_action=_next(state),
        )

    @intake_tool(prompts.RECORD_SELF_PAY)
    async def record_self_pay(self, ctx: RunContext[CallState]):
        state, ins = ctx.userdata, ctx.userdata.insurance
        ins.self_pay = True
        ins.insurer_id = ins.insurer_name = ins.member_id = None
        # Nothing else to collect, so return the read-back now instead of relying on
        # the model to make a second call to review_insurance.
        return self._read_back(state, recorded={"coverage": "self_pay"})

    @intake_tool(prompts.REVIEW_INSURANCE)
    async def review_insurance(self, ctx: RunContext[CallState]):
        state = ctx.userdata
        still = missing(state)
        if still:
            return refuse(
                "missing_fields",
                "Collect these first.",
                next_action="ask_missing",
                missing=still,
            )
        if review.is_approved(state, REVIEW_ITEM, review_value(state)):
            return result(next_action="save")
        return self._read_back(state)

    def _read_back(self, state: CallState, recorded: dict | None = None):
        """Stamp the review and return what to read back, or the Transfer agent at the limit."""
        ins = state.insurance
        if review.stamp_review(state, REVIEW_ITEM, review_value(state)):
            return self.to_transfer(state, "unable_to_collect")
        if ins.self_pay:
            read_back = {"coverage": "no insurance; the caller will pay themselves"}
        else:
            read_back = {
                "insurer": ins.insurer_name,
                "member_id": matcher.group_member_id(ins.member_id),
            }
        return result(
            recorded=recorded or {},
            data={"read_back": read_back},
            next_action="await_confirmation",
        )

    @intake_tool(prompts.SAVE_INSURANCE)
    async def save_insurance(self, ctx: RunContext[CallState]):
        state = ctx.userdata
        still = missing(state)
        if still:
            return refuse(
                "missing_fields",
                "Collect these first.",
                next_action="ask_missing",
                missing=still,
            )
        if not review.is_approved(state, REVIEW_ITEM, review_value(state)):
            return refuse(
                "not_reviewed",
                "Read the coverage back, and the caller must agree in a later message, before saving.",
                next_action="read_back",
            )
        outcome = await mock_service.save_insurance(state)
        if outcome.status == "saved":
            state.insurance.saved = True
            return self.next_agent(state)
        return self.to_transfer(state, "backend_error")
