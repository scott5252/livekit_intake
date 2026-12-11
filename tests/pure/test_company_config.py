"""Chapter 2: config loads, and each validation rule in architecture 6.7 fails loudly."""

import pytest

from shared import company_config
from shared.company_config import ConfigError


def test_real_config_is_valid():
    assert company_config.validate_all() == ["harborview", "maple_ridge"]


def test_load_returns_typed_frozen_values():
    company = company_config.load("harborview")
    assert company.name == "Harborview Home Health"
    assert company.service_area.states == ("CO",)
    assert company.min_age == 18
    assert len(company.insurers) == 64
    assert len(company.symptoms) == 50
    assert "_default" in company.screening_questions
    with pytest.raises(AttributeError):  # frozen dataclass: FrozenInstanceError is an AttributeError
        company.name = "Something else"


def test_company_gets_default_offboarding_categories(config_copy, edit_json):
    path = config_copy / "companies/harborview/offboarding.json"
    edit_json(path, lambda d: d.update(categories=d["categories"][:1]))
    company = company_config.load("harborview")
    assert [c.id for c in company.offboarding] == ["self_harm", "overdose_poisoning", "abuse_assault"]


def _company(config_copy):
    return config_copy / "companies/harborview/company.json"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda d: d.pop("failure_message"), "missing key 'failure_message'"),
        (lambda d: d.update(failure_message="  "), "'failure_message' must not be empty"),
        (lambda d: d["greeting"].update(upfront_disclaimer=""), "'greeting.upfront_disclaimer' must not be empty"),
        (lambda d: d["closing_guidance"].update(goodbye=""), "'closing_guidance.goodbye' must not be empty"),
        (lambda d: d["greeting"].update(spanish_offer_text=""), "spanish_offer_text"),
        (lambda d: d.update(timezone="Mars/Olympus"), "not a valid time-zone name"),
        (lambda d: d["service"].update(min_age=-1), "must not be negative"),
        (lambda d: d["service"].update(min_age="18"), "wrong type"),
        (lambda d: d["overrides"].update(insurers="nope.json"), "names a file that does not exist"),
    ],
)
def test_broken_company_file_names_the_problem(config_copy, edit_json, change, expected):
    edit_json(_company(config_copy), change)
    with pytest.raises(ConfigError) as err:
        company_config.validate_all()
    assert expected in str(err.value)
    assert "company.json" in str(err.value)


def test_duplicate_symptom_id(config_copy, edit_json):
    edit_json(config_copy / "defaults/symptoms.json", lambda d: d.append(dict(d[0])))
    with pytest.raises(ConfigError, match="duplicate id 'cough'"):
        company_config.validate_all()


def test_acuity_out_of_range(config_copy, edit_json):
    edit_json(config_copy / "defaults/symptoms.json", lambda d: d[0].update(acuity=4))
    with pytest.raises(ConfigError, match="acuity 4"):
        company_config.validate_all()


def test_screening_questions_need_default(config_copy, edit_json):
    edit_json(config_copy / "defaults/screening_questions.json", lambda d: d.pop("_default"))
    with pytest.raises(ConfigError, match="_default"):
        company_config.validate_all()


def test_screening_questions_key_must_be_a_symptom(config_copy, edit_json):
    edit_json(config_copy / "defaults/screening_questions.json", lambda d: d.update(not_a_symptom=[]))
    with pytest.raises(ConfigError, match="not_a_symptom"):
        company_config.validate_all()


def test_bad_safety_action(config_copy, edit_json):
    edit_json(config_copy / "defaults/red_flags.json", lambda d: d[0].update(action="page_someone"))
    with pytest.raises(ConfigError, match="action"):
        company_config.validate_all()


def test_same_id_as_red_flag_and_offboarding(config_copy, edit_json):
    path = config_copy / "companies/harborview/offboarding.json"
    edit_json(path, lambda d: d["categories"][0].update(id="chest_pain"))
    with pytest.raises(ConfigError, match="both a red flag and an offboarding category"):
        company_config.validate_all()


def test_window_must_end_after_start(config_copy, edit_json):
    path = config_copy / "companies/harborview/schedule.json"
    edit_json(path, lambda d: d["days"][0]["windows"][0].update(end="07:00"))
    with pytest.raises(ConfigError, match="must end after it starts"):
        company_config.validate_all()


def test_phone_number_must_be_e164(config_copy, edit_json):
    edit_json(config_copy / "phone_numbers.json", lambda d: d["numbers"].update({"555-0100": "harborview"}))
    with pytest.raises(ConfigError, match=r"E\.164"):
        company_config.validate_all()


def test_phone_number_must_point_to_a_company(config_copy, edit_json):
    edit_json(config_copy / "phone_numbers.json", lambda d: d["numbers"].update({"+15555550300": "ghost"}))
    with pytest.raises(ConfigError, match="ghost"):
        company_config.validate_all()


def test_default_company_must_exist(config_copy, edit_json):
    edit_json(config_copy / "phone_numbers.json", lambda d: d.update(default_company_id="ghost"))
    with pytest.raises(ConfigError, match="default_company_id"):
        company_config.validate_all()