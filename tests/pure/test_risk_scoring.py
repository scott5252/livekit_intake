from agents.risk_stratification import scoring, symptom_matcher
from shared import company_config
from shared.state import Risk, SymptomEntry

COMPANY = company_config.load("harborview")
COUGH = scoring.questions_for(COMPANY, "cough")


def ids(text: str) -> list[str]:
    return [s.id for s in symptom_matcher.find(text, COMPANY.symptoms)]


def test_a_phrase_matches_the_symptom_inside_it():
    assert ids("she's had a bad cough since Sunday")[0] == "cough"


def test_an_alias_matches():
    assert ids("I twisted my ankle")[0] == "sprain"


def test_a_whole_label_hides_partial_matches():
    assert ids("headache") == ["headache"]  # not also "migraine headache"
    assert ids("she gets migraine headaches") == ["migraine"]


def test_nothing_matches():
    assert ids("my toenail looks odd") == []


def test_never_more_than_three():
    assert len(ids("pain")) <= 3


def test_unknown_symptom_uses_the_default_questions():
    assert (
        scoring.questions_for(COMPANY, "sprain")
        == COMPANY.screening_questions["_default"]
    )


def test_points():
    ten = COUGH[0]
    assert ten.weight_yes == 10
    assert (
        scoring.points(ten, "yes"),
        scoring.points(ten, "no"),
        scoring.points(ten, "unsure"),
    ) == (10, 0, 5)
    assert scoring.points(COUGH[1], "unsure") == 2  # half of 3, rounded up


def test_total_is_recomputed_from_all_answers():
    answers = {"cough-2": "no", "cough-3": "yes"}
    assert scoring.total(COUGH, answers) == 2
    answers["cough-2"] = "yes"  # an earlier answer changes
    assert scoring.total(COUGH, answers) == 5
    answers["cough-2"] = "no"
    assert scoring.total(COUGH, answers) == 2  # and back: no drift


def test_questions_stop_at_the_threshold():
    assert scoring.next_question(COUGH, {}, 10).id == "cough-1"
    assert scoring.next_question(COUGH, {"cough-1": "no"}, 10).id == "cough-2"
    assert scoring.next_question(COUGH, {"cough-1": "yes"}, 10) is None
    assert scoring.next_question(COUGH, {q.id: "no" for q in COUGH}, 10) is None


def _risk(*symptom_ids: str) -> Risk:
    return Risk(
        symptoms=[
            SymptomEntry(f"s{n}", sid, sid) for n, sid in enumerate(symptom_ids, 1)
        ]
    )


def test_primary_is_the_highest_acuity():
    assert scoring.choose_primary(_risk("sprain", "fever"), COMPANY) == "s2"


def test_primary_tie_goes_to_the_first_mentioned():
    assert scoring.choose_primary(_risk("cough", "sore_throat"), COMPANY) == "s1"


def test_primary_of_nothing_is_none():
    assert scoring.choose_primary(_risk(), COMPANY) is None
