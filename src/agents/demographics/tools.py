"""Demographics tools (architecture.md section 9.1).

A mixin: DemographicsAgent inherits these methods. Every argument is optional;
an omitted argument leaves that field unchanged. A tool validates every argument
before writing any of them.
"""

from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from livekit.agents import RunContext
from pydantic import Field

from agents.demographics import mock_service, prompts, validation
from shared import review
from shared.state import NOT_APPLICABLE, CallState
from shared.tool_result import intake_tool, refuse, result

REVIEW_ITEMS = ("phone", "address", "dob")

Relationship = Literal["spouse", "parent", "child", "sibling", "friend_or_family", "clinician", "other"]


# --- What is still needed ---------------------------------------------------------------


def required_missing(state: CallState) -> list[str]:
    d, a = state.demographics, state.demographics.address
    checks = [
        ("caller_role", d.caller_role),
        ("patient_first_name", d.patient_first_name),
        ("patient_last_name", d.patient_last_name),
        ("phone", d.phone),
        ("text_consent", d.text_consent),
        ("street", a.street),
        ("city", a.city),
        ("state", a.state),
        ("zip", a.zip),
        ("date_of_birth", d.dob),
        ("legal_sex", d.legal_sex),
    ]
    if d.caller_role == "other":
        checks[1:1] = [("caller_relationship", d.caller_relationship), ("caller_name", d.caller_name)]
    return [name for name, value in checks if value is None]


def missing(state: CallState) -> list[str]:
    """Required fields still missing, plus the unit question if it has not been asked."""
    out = required_missing(state)
    if state.demographics.address.unit is None:
        out.append("unit (optional: ask once whether there is an apartment or unit number)")
    return out


# --- Read-back values ---------------------------------------------------------------------


def review_value(state: CallState, item: str):
    """The value whose fingerprint is stored for a review item."""
    d, a = state.demographics, state.demographics.address
    if item == "phone":
        return d.phone
    if item == "address":
        return [a.street, a.unit, a.city, a.state, a.zip]
    return d.dob.isoformat() if d.dob else None


def spoken_value(state: CallState, item: str) -> str:
    """The same value in a form that is easy to read aloud. Facts, not a sentence."""
    d, a = state.demographics, state.demographics.address
    if item == "phone":
        return validation.group_digits(d.phone or "")
    if item == "address":
        unit = "" if a.unit in (None, NOT_APPLICABLE) else f", {a.unit}"
        return f"{a.street}{unit}, {a.city}, {a.state} {' '.join(a.zip or '')}"
    return d.dob.strftime("%B %-d, %Y") if d.dob else ""


class DemographicsTools:
    """Tool methods for DemographicsAgent."""

    # --- Shared endings for the record_* tools ---

    def _invalid(self, state: CallState, field: str, code: str, hint: str):
        """A value failed validation. Count it; transfer at the limit."""
        if review.register_attempt(state, field):
            return self.to_transfer(state, "unable_to_collect")
        return refuse(code, hint, missing=missing(state))

    def _recorded(self, state: CallState, recorded: dict):
        still = missing(state)
        return result(recorded=recorded, missing=still, next_action="ask_missing" if still else "read_back")

    # --- record_* ---

    @intake_tool(prompts.RECORD_CALLER)
    async def record_caller(
        self,
        ctx: RunContext[CallState],
        role: Literal["patient", "other"] | None = None,
        relationship: Relationship | None = None,
        caller_name: str | None = None,
    ):
        state, d = ctx.userdata, ctx.userdata.demographics
        if caller_name is not None and not caller_name.strip():
            return refuse("empty_name", "caller_name was empty. Ask for the caller's name.", missing=missing(state))

        recorded: dict = {}
        if role is not None:
            d.caller_role = role
            recorded["role"] = role
        if d.caller_role == "patient":
            # The one documented clearing: the patient is the caller.
            d.caller_relationship = NOT_APPLICABLE
            d.caller_name = NOT_APPLICABLE
        else:
            if relationship is not None:
                d.caller_relationship = relationship
                recorded["relationship"] = relationship
            if caller_name is not None:
                d.caller_name = caller_name.strip()
                recorded["caller_name"] = d.caller_name
        return self._recorded(state, recorded)

    @intake_tool(prompts.RECORD_PATIENT_NAME)
    async def record_patient_name(
        self,
        ctx: RunContext[CallState],
        first_name: str | None = None,
        last_name: str | None = None,
    ):
        state, d = ctx.userdata, ctx.userdata.demographics
        for value in (first_name, last_name):
            if value is not None and not value.strip():
                return refuse("empty_name", "A name was empty. Ask for it again.", missing=missing(state))
        recorded: dict = {}
        if first_name is not None:
            d.patient_first_name = first_name.strip()
            recorded["first_name"] = d.patient_first_name
        if last_name is not None:
            d.patient_last_name = last_name.strip()
            recorded["last_name"] = d.patient_last_name
        return self._recorded(state, recorded)

    @intake_tool(prompts.RECORD_PHONE)
    async def record_phone(
        self,
        ctx: RunContext[CallState],
        phone: Annotated[str | None, Field(description="The digits as heard, in any format.")] = None,
        text_consent: Annotated[
            bool | None, Field(description="True if text messages to this number are okay.")
        ] = None,
    ):
        state, d = ctx.userdata, ctx.userdata.demographics
        digits = None
        if phone is not None:
            digits = validation.normalize_phone(phone)
            if digits is None:
                return self._invalid(
                    state, "phone", "invalid_phone",
                    "A phone number needs ten digits. Ask for it again, a few digits at a time.",
                )
        recorded: dict = {}
        if digits is not None:
            d.phone = digits
            review.reset_attempt(state, "phone")
            recorded["phone"] = validation.group_digits(digits)
        if text_consent is not None:
            d.text_consent = text_consent
            recorded["text_consent"] = text_consent
        return self._recorded(state, recorded)

    @intake_tool(prompts.RECORD_ADDRESS)
    async def record_address(
        self,
        ctx: RunContext[CallState],
        street: str | None = None,
        unit: str | None = None,
        no_unit: bool | None = None,
        city: str | None = None,
        state: Annotated[str | None, Field(description="US state, as a name or a two-letter code.")] = None,
        zip_code: Annotated[str | None, Field(description="Five-digit ZIP code.")] = None,
    ):
        call_state, a = ctx.userdata, ctx.userdata.demographics.address

        # Validate everything first. If one value is bad, nothing is written.
        state_code = None
        if state is not None:
            state_code = validation.normalize_state(state)
            if state_code is None:
                return self._invalid(
                    call_state, "state", "invalid_state",
                    "That is not a US state. Ask which state the address is in.",
                )
        zip_value = None
        if zip_code is not None:
            zip_value = validation.normalize_zip(zip_code)
            if zip_value is None:
                return self._invalid(
                    call_state, "zip", "invalid_zip",
                    "A ZIP code is exactly five digits. Ask for it again, one digit at a time.",
                )

        recorded: dict = {}
        if street is not None and street.strip():
            a.street = street.strip()
            recorded["street"] = a.street
        if no_unit:
            a.unit = NOT_APPLICABLE
            recorded["unit"] = "none"
        elif unit is not None and unit.strip():
            a.unit = unit.strip()
            recorded["unit"] = a.unit
        if city is not None and city.strip():
            a.city = city.strip()
            recorded["city"] = a.city
        if state_code is not None:
            a.state = state_code
            review.reset_attempt(call_state, "state")
            recorded["state"] = state_code
        if zip_value is not None:
            a.zip = zip_value
            review.reset_attempt(call_state, "zip")
            recorded["zip"] = zip_value
        return self._recorded(call_state, recorded)

    @intake_tool(prompts.RECORD_IDENTITY)
    async def record_identity(
        self,
        ctx: RunContext[CallState],
        date_of_birth: Annotated[
            str | None, Field(description="The patient's date of birth as YYYY-MM-DD.")
        ] = None,
        legal_sex: Literal["male", "female"] | None = None,
    ):
        state, d = ctx.userdata, ctx.userdata.demographics
        dob = None
        if date_of_birth is not None:
            today = review.now().astimezone(ZoneInfo(state.company.timezone)).date()
            dob, code = validation.parse_dob(date_of_birth, today)
            if dob is None:
                hint = (
                    "That date is in the future. Ask for the date of birth again."
                    if code == "future_date"
                    else "That is not a real date. Ask for the year, then the month, then the day."
                )
                return self._invalid(state, "date_of_birth", code, hint)
        recorded: dict = {}
        if dob is not None:
            d.dob = dob
            review.reset_attempt(state, "date_of_birth")
            recorded["date_of_birth"] = dob.isoformat()
        if legal_sex is not None:
            d.legal_sex = legal_sex
            recorded["legal_sex"] = legal_sex
        return self._recorded(state, recorded)

    # --- Read-back and save ---

    @intake_tool(prompts.REVIEW_DETAILS)
    async def review_details(self, ctx: RunContext[CallState]):
        state = ctx.userdata
        still = required_missing(state)
        if still:
            return refuse(
                "missing_fields", "Collect these before the read-back.",
                next_action="ask_missing", missing=still,
            )
        to_read: dict[str, str] = {}
        for item in REVIEW_ITEMS:
            value = review_value(state, item)
            if review.is_approved(state, item, value):
                continue  # already read back and agreed, and unchanged since
            if review.stamp_review(state, item, value):
                return self.to_transfer(state, "unable_to_collect")  # corrected too many times
            to_read[item] = spoken_value(state, item)
        if not to_read:
            return result(next_action="save")
        return result(data={"read_back": to_read}, next_action="await_confirmation")

    @intake_tool(prompts.CONFIRM_AND_SAVE)
    async def confirm_and_save(self, ctx: RunContext[CallState]):
        state, d = ctx.userdata, ctx.userdata.demographics
        still = required_missing(state)
        if still:
            return refuse(
                "missing_fields", "Collect these first.", next_action="ask_missing", missing=still
            )
        stale = [i for i in REVIEW_ITEMS if not review.is_approved(state, i, review_value(state, i))]
        if stale:
            return refuse(
                "not_reviewed",
                "These must be read back, and the caller must agree in a later message, before saving.",
                next_action="read_back",
                data={"needs_read_back": stale},
            )

        # Minimum age: code decides this, not the model.
        today = review.now().astimezone(ZoneInfo(state.company.timezone)).date()
        if validation.age_on(d.dob, today) < state.company.min_age:
            return self.to_transfer(state, "age_not_supported")

        outcome = await mock_service.save_demographics(state)
        if outcome.status == "completed":
            d.saved = True  # set only after the backend says so
            return self.next_agent(state)
        if outcome.status == "out_of_service_area":
            return self.to_transfer(state, "out_of_area")
        return self.to_transfer(state, "backend_error")