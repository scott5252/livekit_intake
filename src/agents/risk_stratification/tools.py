"""Risk Stratification tools (architecture.md section 9.3)."""

from typing import Literal

from livekit.agents import RunContext

from agents.risk_stratification import mock_service, prompts, scoring, symptom_matcher
from shared.state import CallState, FollowUp, SymptomEntry
from shared.tool_result import intake_tool, refuse, result

# --- Helpers (plain functions, so pure tests can call them) ------------------------------------


def entry_view(state: CallState) -> list[dict]:
    """The recorded symptoms as the model sees them: ids issued by code, plus names."""
    out = []
    for entry in state.risk.symptoms:
        symptom = state.company.symptom(entry.symptom_id)
        out.append(
            {
                "entry_id": entry.entry_id,
                "symptom": symptom.name if symptom else entry.symptom_id,
            }
        )
    return out


def new_entry_id(state: CallState) -> str:
    """s1, s2, ... Never reused, even after a removal."""
    state.attempts["symptom_entries"] = state.attempts.get("symptom_entries", 0) + 1
    return f"s{state.attempts['symptom_entries']}"


def primary_questions(state: CallState):
    entry = next(
        (s for s in state.risk.symptoms if s.entry_id == state.risk.primary_entry_id),
        None,
    )
    return scoring.questions_for(state.company, entry.symptom_id) if entry else ()


def question_result(
    state: CallState, *, recorded: dict | None = None, restarted: bool = False
) -> dict:
    """The next question to ask, or 'save' when there is none."""
    questions = primary_questions(state)
    question = scoring.next_question(
        questions, state.risk.answers, state.company.score_threshold
    )
    data: dict = {}
    if restarted:
        data["restarted"] = (
            "The main symptom changed, so there are a few different questions. Earlier answers were cleared."
        )
    if question is None:
        return result(recorded=recorded, data=data, next_action="save")
    data["question"] = {"question_id": question.id, "text": question.text}
    return result(recorded=recorded, data=data, next_action="ask_question")


def restart_screening(state: CallState) -> None:
    """The primary symptom changed after screening began: the one case where a change discards data."""
    state.risk.answers = {}
    state.risk.score = 0


def keep_unmatched(state: CallState, words: str) -> None:
    """Keep words that matched no symptom. Before screening, start_screening writes the follow-up."""
    if already_unmatched(state, words):
        return  # the model searched for the same thing again
    state.risk.unmatched.append(words)
    if state.risk.screening_started:
        note_unmatched(state, words)


def already_unmatched(state: CallState, words: str) -> bool:
    return words.strip().lower() in {w.strip().lower() for w in state.risk.unmatched}


def note_unmatched(state: CallState, words: str) -> None:
    state.follow_ups.append(
        FollowUp(
            owner_agent="risk_stratification",
            field="symptom",
            caller_words=words,
            noted_by="risk_stratification",
        )
    )


class RiskTools:
    """Tool methods for RiskStratificationAgent."""

    def _after_symptom_change(
        self, state: CallState, recorded: dict, primary_before: tuple
    ):
        """Shared ending for record/remove/set_primary: restart screening only if the primary changed."""
        risk = state.risk
        if not risk.screening_started:
            return result(
                recorded=recorded,
                data={"symptoms": entry_view(state)},
                next_action="continue",
            )
        if self._primary_key(state) != primary_before:
            restart_screening(state)
            return question_result(state, recorded=recorded, restarted=True)
        return question_result(
            state, recorded=recorded
        )  # carry on with the pending question

    @staticmethod
    def _primary_key(state: CallState) -> tuple:
        """(entry id, symptom id) of the primary entry. Changes when it is replaced, removed or re-chosen."""
        entry = next(
            (
                s
                for s in state.risk.symptoms
                if s.entry_id == state.risk.primary_entry_id
            ),
            None,
        )
        return (entry.entry_id, entry.symptom_id) if entry else (None, None)

    # --- Symptoms ---

    @intake_tool(prompts.MATCH_SYMPTOM)
    async def match_symptom(self, ctx: RunContext[CallState], spoken_text: str):
        state = ctx.userdata
        candidates = symptom_matcher.find(spoken_text, state.company.symptoms)
        risk = state.risk
        if not candidates:
            if risk.pending_miss is not None or already_unmatched(state, spoken_text):
                # Second miss: keep the words for a person, and carry on. Never ends the call.
                risk.pending_miss = None
                keep_unmatched(state, spoken_text)
                return result(
                    recorded={"noted_for_team": spoken_text},
                    data={
                        "hint": "Tell the caller the team will look at that one, and ask if there is anything else."
                    },
                    next_action="continue",
                )
            risk.pending_miss, risk.pending_miss_turn = spoken_text, state.user_turn
            return refuse(
                "no_match",
                "No match, and nothing is noted yet. Ask one short question to understand the symptom better, "
                "then search again with the answer. If the caller cannot say more, search again with the same words.",
            )

        # A match on a LATER turn is taken as the clarified symptom. A match on the same turn is a
        # different symptom from the same sentence ("her toenail looks odd, and she has a cough").
        if state.user_turn > risk.pending_miss_turn:
            risk.pending_miss = None
        for candidate in candidates:
            if candidate.id not in state.lookup_ids["symptom"]:
                state.lookup_ids["symptom"].append(candidate.id)
        return result(
            data={"candidates": [{"id": c.id, "name": c.name} for c in candidates]},
            next_action="offer_choices",
        )

    @intake_tool(prompts.RECORD_SYMPTOM)
    async def record_symptom(
        self,
        ctx: RunContext[CallState],
        symptom_id: str,
        caller_words: str,
        entry_id: str | None = None,
    ):
        state, risk = ctx.userdata, ctx.userdata.risk
        if symptom_id not in state.lookup_ids["symptom"]:
            return refuse(
                "unknown_symptom_id",
                "Use an id returned by match_symptom on this call. Search first.",
            )
        before = self._primary_key(state)

        if entry_id is None:
            if any(s.symptom_id == symptom_id for s in risk.symptoms):
                return self._after_symptom_change(
                    state, {}, before
                )  # already recorded: no-op
            if len(risk.symptoms) >= state.company.max_symptoms:
                return refuse(
                    "max_symptoms",
                    "The limit of symptoms is reached. To change one, pass its entry_id. Otherwise carry on.",
                    next_action="continue",
                    data={"symptoms": entry_view(state)},
                )
            entry = SymptomEntry(
                entry_id=new_entry_id(state),
                symptom_id=symptom_id,
                caller_words=caller_words,
            )
            risk.symptoms.append(entry)
        else:
            entry = next((s for s in risk.symptoms if s.entry_id == entry_id), None)
            if entry is None:
                return refuse(
                    "unknown_entry_id",
                    "No such entry.",
                    next_action="continue",
                    data={"symptoms": entry_view(state)},
                )
            entry.symptom_id = symptom_id
            entry.caller_words = caller_words
        return self._after_symptom_change(
            state, {"entry_id": entry.entry_id, "symptom_id": symptom_id}, before
        )

    @intake_tool(prompts.REMOVE_SYMPTOM)
    async def remove_symptom(self, ctx: RunContext[CallState], entry_id: str):
        state, risk = ctx.userdata, ctx.userdata.risk
        entry = next((s for s in risk.symptoms if s.entry_id == entry_id), None)
        if entry is None:
            return refuse(
                "unknown_entry_id",
                "No such entry.",
                next_action="continue",
                data={"symptoms": entry_view(state)},
            )
        before = self._primary_key(state)
        risk.symptoms.remove(entry)  # exactly one

        if risk.primary_entry_id == entry_id:
            risk.primary_stated_by_caller = False
            risk.primary_entry_id = scoring.choose_primary(risk, state.company)
        if not risk.symptoms:
            # Nothing left to screen. Back to asking what is wrong.
            risk.screening_started = False
            restart_screening(state)
            return result(
                recorded={"removed": entry_id},
                missing=["a symptom"],
                next_action="ask_missing",
            )
        return self._after_symptom_change(state, {"removed": entry_id}, before)

    @intake_tool(prompts.SET_PRIMARY_SYMPTOM)
    async def set_primary_symptom(self, ctx: RunContext[CallState], entry_id: str):
        state, risk = ctx.userdata, ctx.userdata.risk
        if not any(s.entry_id == entry_id for s in risk.symptoms):
            return refuse(
                "unknown_entry_id",
                "No such entry.",
                next_action="continue",
                data={"symptoms": entry_view(state)},
            )
        before = self._primary_key(state)
        risk.primary_entry_id = entry_id
        risk.primary_stated_by_caller = True
        return self._after_symptom_change(state, {"primary": entry_id}, before)

    # --- Screening ---

    @intake_tool(prompts.START_SCREENING)
    async def start_screening(self, ctx: RunContext[CallState]):
        state, risk = ctx.userdata, ctx.userdata.risk
        if risk.screening_started:
            return question_result(
                state
            )  # already started: return the pending question
        if risk.pending_miss is not None:
            # The caller has nothing to add about a symptom that missed once: it stays unmatched.
            keep_unmatched(state, risk.pending_miss)
            risk.pending_miss = None
        if not risk.symptoms and not risk.unmatched:
            return refuse(
                "nothing_described",
                "Ask what is going on today.",
                next_action="ask_missing",
                missing=["a symptom"],
            )
        if not risk.symptoms:
            return self.to_transfer(state, "symptom_not_supported")

        for words in risk.unmatched:
            note_unmatched(state, words)
        if not risk.primary_stated_by_caller or risk.primary_entry_id is None:
            risk.primary_entry_id = scoring.choose_primary(risk, state.company)
        risk.screening_started = True
        return question_result(state)

    @intake_tool(prompts.RECORD_SCREENING_ANSWER)
    async def record_screening_answer(
        self,
        ctx: RunContext[CallState],
        question_id: str,
        answer: Literal["yes", "no", "unsure"],
    ):
        state, risk = ctx.userdata, ctx.userdata.risk
        if not risk.screening_started:
            return refuse(
                "not_started", "Call start_screening first.", next_action="continue"
            )
        questions = primary_questions(state)
        if question_id not in {q.id for q in questions}:
            return refuse(
                "unknown_question_id",
                "That question is not in the current list.",
                next_action="ask_question",
                data=question_result(state)["data"],
            )
        risk.answers[question_id] = answer
        risk.score = scoring.total(
            questions, risk.answers
        )  # recomputed from all answers
        return question_result(
            state, recorded={"question_id": question_id, "answer": answer}
        )

    @intake_tool(prompts.SUBMIT_ASSESSMENT)
    async def submit_assessment(self, ctx: RunContext[CallState]):
        state, risk = ctx.userdata, ctx.userdata.risk
        if not risk.screening_started:
            return refuse(
                "not_started", "Call start_screening first.", next_action="continue"
            )
        questions = primary_questions(state)
        risk.score = scoring.total(questions, risk.answers)
        pending = scoring.next_question(
            questions, risk.answers, state.company.score_threshold
        )
        if pending is not None:
            return refuse(
                "questions_remaining",
                "Ask this question first.",
                next_action="ask_question",
                data={"question": {"question_id": pending.id, "text": pending.text}},
            )

        # Only the score at this moment decides.
        disposition = (
            "clinical_review"
            if risk.score >= state.company.score_threshold
            else "schedule"
        )
        outcome = await mock_service.submit_risk_assessment(state)
        if outcome.status != "submitted":
            risk.disposition = "error"
            return self.to_transfer(state, "backend_error")
        risk.disposition = disposition
        risk.submitted = True
        if disposition == "clinical_review":
            return self.to_transfer(state, "clinical_review")
        return self.next_agent(state)
