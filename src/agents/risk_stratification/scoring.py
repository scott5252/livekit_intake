import math

from shared.company_config import CompanyConfig, Question
from shared.state import Risk

ANSWERS = ("yes", "no", "unsure")


def questions_for(company: CompanyConfig, symptom_id: str) -> tuple[Question, ...]:
    """The symptom's own questions, or the _default list."""
    return (
        company.screening_questions.get(symptom_id)
        or company.screening_questions["_default"]
    )


def points(question: Question, answer: str) -> int:
    if answer == "yes":
        return question.weight_yes
    if answer == "unsure":
        return math.ceil(question.weight_yes / 2)
    return 0


def total(questions: tuple[Question, ...], answers: dict[str, str]) -> int:
    """Recomputed from every answer, every time. Never adjusted by a difference."""
    return sum(points(q, answers[q.id]) for q in questions if q.id in answers)


def next_question(
    questions: tuple[Question, ...], answers: dict[str, str], threshold: int
) -> Question | None:
    """The first unanswered question, or None when done or when the threshold is reached."""
    if total(questions, answers) >= threshold:
        return None
    return next((q for q in questions if q.id not in answers), None)


def choose_primary(risk: Risk, company: CompanyConfig) -> str | None:
    """The entry_id to screen: highest acuity; on a tie, the one mentioned first."""
    best_id, best_acuity = None, -1
    for entry in risk.symptoms:  # in the order they were mentioned
        symptom = company.symptom(entry.symptom_id)
        acuity = symptom.acuity if symptom else 0
        if acuity > best_acuity:  # strictly greater, so the first of a tie is kept
            best_id, best_acuity = entry.entry_id, acuity
    return best_id
