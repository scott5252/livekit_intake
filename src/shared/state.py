"""CallState: everything known about one call (architecture.md section 7).

Created by the entrypoint and passed to AgentSession as userdata. Pure Python.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone

from shared.company_config import CompanyConfig

# "Asked, and there is none". Different from None, which means "not collected yet".
NOT_APPLICABLE = "not_applicable"

AGENT_FOR_TOPIC = {
    "insurance": "insurance",
    "symptoms": "risk_stratification",
    "scheduling": "scheduling",
}

NEED_SENTENCES = {
    "speak_slowly": "The caller has asked you to speak slowly.",
    "speak_up": "The caller has trouble hearing; keep sentences short and clear.",
    "repeat_often": "The caller has asked you to repeat things; offer to repeat.",
    "short_questions": "Ask short, simple questions, one at a time.",
}


@dataclass
class Address:
    street: str | None = None
    unit: str | None = None
    city: str | None = None
    state: str | None = None
    zip: str | None = None


@dataclass
class Demographics:
    caller_role: str | None = None
    caller_relationship: str | None = None
    caller_name: str | None = None
    patient_first_name: str | None = None
    patient_last_name: str | None = None
    phone: str | None = None
    text_consent: bool | None = None
    address: Address = field(default_factory=Address)
    dob: date | None = None
    legal_sex: str | None = None
    saved: bool = False


@dataclass
class Insurance:
    self_pay: bool | None = None
    insurer_id: str | None = None
    insurer_name: str | None = None
    member_id: str | None = None
    saved: bool = False


@dataclass
class SymptomEntry:
    entry_id: str
    symptom_id: str
    caller_words: str


@dataclass
class Risk:
    symptoms: list[SymptomEntry] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    pending_miss: str | None = (
        None  # words that missed once; noted for the team if not resolved
    )
    pending_miss_turn: int = 0  # the caller turn of that miss
    primary_entry_id: str | None = None
    primary_stated_by_caller: bool = False
    screening_started: bool = False
    answers: dict[str, str] = field(default_factory=dict)
    score: int = 0
    disposition: str | None = None
    submitted: bool = False


@dataclass
class Appointment:
    offered_windows: dict[str, int] = field(
        default_factory=dict
    )  # window_id -> caller turn
    booked_window_id: str | None = None
    confirmation_id: str | None = None
    changes_used: int = 0


@dataclass
class Outcome:
    status: str = "in_progress"
    reason: str | None = None
    ended_by: str | None = None


@dataclass
class Note:
    for_agent: str
    topic: str
    caller_words: str
    noted_by: str


@dataclass
class FollowUp:
    owner_agent: str
    field: str
    caller_words: str
    noted_by: str


@dataclass
class Review:
    item: str
    fingerprint: str
    reviewed_on_turn: int


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class CallState:
    # Trusted values: set by code only. No tool lets the model write them.
    call_id: str
    company: CompanyConfig
    dialed_number: str | None = None
    caller_number: str | None = None
    started_at: datetime = field(default_factory=_utc_now)

    # One section per agent.
    demographics: Demographics = field(default_factory=Demographics)
    insurance: Insurance = field(default_factory=Insurance)
    risk: Risk = field(default_factory=Risk)
    appointment: Appointment = field(default_factory=Appointment)
    outcome: Outcome = field(default_factory=Outcome)

    # Written by any agent.
    carry_forward: list[Note] = field(default_factory=list)
    follow_ups: list[FollowUp] = field(default_factory=list)
    caller_needs: list[str] = field(default_factory=list)

    # Bookkeeping, advanced by code in review.py and tool_result.py.
    reviews: dict[str, Review] = field(default_factory=dict)
    attempts: dict[str, int] = field(default_factory=dict)
    lookup_ids: dict[str, list[str]] = field(
        default_factory=lambda: {"insurer": [], "symptom": []}
    )
    user_turn: int = 0
    stalled_turns: int = 0
    hold_until: datetime | None = None
    tools_running: int = 0
    pending_exit: str | None = None

    # --- Small helpers ------------------------------------------------------------

    @property
    def booked(self) -> bool:
        return self.appointment.booked_window_id is not None

    def set_status(self, status: str) -> None:
        """Change status only while it is in_progress (architecture section 7)."""
        if self.outcome.status == "in_progress":
            self.outcome.status = status

    def who(self) -> str:
        """How to refer to the caller: their first name if we know it."""
        d = self.demographics
        if d.caller_role == "patient":
            return d.patient_first_name or "the caller"
        if d.caller_name and d.caller_name != NOT_APPLICABLE:
            return d.caller_name.split()[0]
        return "the caller"

    # --- What the next agent is told (section 7.1) ---------------------------------

    def summary_for(self, agent_name: str) -> str:
        d = self.demographics
        patient = " ".join(p for p in (d.patient_first_name, d.patient_last_name) if p)
        parts: list[str] = []

        if d.caller_role == "patient" and patient:
            parts.append(f"The caller is the patient, {patient}.")
        elif d.caller_role == "other":
            who = (
                d.caller_name
                if d.caller_name and d.caller_name != NOT_APPLICABLE
                else "someone"
            )
            relation = (d.caller_relationship or "other").replace("_", " ")
            parts.append(
                f"The caller is {who} (relationship to the patient: {relation})."
            )
            if patient:
                parts.append(f"The patient is {patient}.")

        if d.saved:
            parts.append(
                "Contact details and address are already collected. Do not ask for them again."
            )
        if self.insurance.saved:
            parts.append("Insurance is already collected. Do not ask about it again.")
        if self.risk.submitted:
            parts.append(
                "Symptoms and screening questions are done. Do not ask about them again."
            )
            primary = self.primary_symptom_name()
            if primary:
                parts.append(f"The visit is for: {primary}.")

        parts.append(
            "The conversation is already under way; do not greet or introduce yourself."
        )

        who = self.who()
        for note in self.carry_forward:
            if note.for_agent == agent_name:
                parts.append(
                    f'Earlier in the call {who} mentioned: "{note.caller_words}". '
                    "Confirm this with them instead of asking from scratch."
                )

        for need in self.caller_needs:
            sentence = NEED_SENTENCES.get(need)
            if sentence:
                parts.append(sentence)

        return " ".join(parts)

    def primary_symptom_name(self) -> str | None:
        entry = next(
            (s for s in self.risk.symptoms if s.entry_id == self.risk.primary_entry_id),
            None,
        )
        if entry is None:
            return None
        symptom = self.company.symptom(entry.symptom_id)
        return symptom.name if symptom else None

    # --- Saving and loading (section 7.5) -------------------------------------------

    def to_dict(self) -> dict:
        """Plain JSON types. Never changes the state."""
        demographics = asdict(self.demographics)
        demographics["dob"] = (
            self.demographics.dob.isoformat() if self.demographics.dob else None
        )
        return {
            "call_id": self.call_id,
            "company_id": self.company.company_id,
            "dialed_number": self.dialed_number,
            "caller_number": self.caller_number,
            "started_at": self.started_at.isoformat(),
            "demographics": demographics,
            "insurance": asdict(self.insurance),
            "risk": asdict(self.risk),
            "appointment": asdict(self.appointment),
            "outcome": asdict(self.outcome),
            "carry_forward": [asdict(n) for n in self.carry_forward],
            "follow_ups": [asdict(f) for f in self.follow_ups],
            "caller_needs": list(self.caller_needs),
            "reviews": {k: asdict(v) for k, v in self.reviews.items()},
            "attempts": dict(self.attempts),
            "lookup_ids": {k: list(v) for k, v in self.lookup_ids.items()},
            "user_turn": self.user_turn,
            "stalled_turns": self.stalled_turns,
            "hold_until": self.hold_until.isoformat() if self.hold_until else None,
        }

    @classmethod
    def from_dict(cls, data: dict, company: CompanyConfig) -> CallState:
        """Rebuild from to_dict() output. Sections that are absent load as empty."""
        d = dict(data.get("demographics") or {})
        address = Address(**(d.pop("address", None) or {}))
        dob = d.pop("dob", None)
        demographics = Demographics(
            **d, address=address, dob=date.fromisoformat(dob) if dob else None
        )

        r = dict(data.get("risk") or {})
        symptoms = [SymptomEntry(**s) for s in r.pop("symptoms", [])]
        risk = Risk(**r, symptoms=symptoms)

        started = data.get("started_at")
        hold = data.get("hold_until")
        lookup = {"insurer": [], "symptom": []}
        lookup.update(data.get("lookup_ids") or {})

        return cls(
            call_id=data.get("call_id", "unknown"),
            company=company,
            dialed_number=data.get("dialed_number"),
            caller_number=data.get("caller_number"),
            started_at=datetime.fromisoformat(started) if started else _utc_now(),
            demographics=demographics,
            insurance=Insurance(**(data.get("insurance") or {})),
            risk=risk,
            appointment=Appointment(**(data.get("appointment") or {})),
            outcome=Outcome(**(data.get("outcome") or {})),
            carry_forward=[Note(**n) for n in data.get("carry_forward", [])],
            follow_ups=[FollowUp(**f) for f in data.get("follow_ups", [])],
            caller_needs=list(data.get("caller_needs", [])),
            reviews={k: Review(**v) for k, v in (data.get("reviews") or {}).items()},
            attempts=dict(data.get("attempts") or {}),
            lookup_ids=lookup,
            user_turn=data.get("user_turn", 0),
            stalled_turns=data.get("stalled_turns", 0),
            hold_until=datetime.fromisoformat(hold) if hold else None,
        )
