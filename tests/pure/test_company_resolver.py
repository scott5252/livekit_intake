"""Chapter 2: the company is chosen in the order of architecture 6.1."""

import logging

from shared.company_config import PhoneNumbers
from shared.company_resolver import resolve, to_e164

PHONES = PhoneNumbers(
    default_company_id="harborview",
    numbers={"+15555550100": "harborview", "+15555550200": "maple_ridge"},
)
IDS = ["harborview", "maple_ridge"]


def _resolve(metadata=None, env=None, dialed=None):
    return resolve(metadata=metadata, env_company_id=env, dialed_number=dialed, phones=PHONES, known_ids=IDS)


def test_metadata_wins_over_everything():
    r = _resolve(metadata='{"company_id": "maple_ridge"}', env="harborview", dialed="+15555550100")
    assert (r.company_id, r.source) == ("maple_ridge", "metadata")


def test_env_wins_over_dialed_number():
    r = _resolve(env="maple_ridge", dialed="+15555550100")
    assert (r.company_id, r.source) == ("maple_ridge", "env")


def test_dialed_number_is_used_when_nothing_else_is_given():
    r = _resolve(dialed="+15555550200")
    assert (r.company_id, r.source) == ("maple_ridge", "dialed_number")


def test_dialed_number_is_normalized():
    assert _resolve(dialed="1 (555) 555-0200").company_id == "maple_ridge"


def test_default_when_nothing_is_given():
    r = _resolve()
    assert (r.company_id, r.source) == ("harborview", "default")


def test_unknown_metadata_company_falls_back_and_logs_an_error(caplog):
    with caplog.at_level(logging.ERROR):
        r = _resolve(metadata='{"company_id": "ghost"}', dialed="+15555550200")
    assert (r.company_id, r.source) == ("harborview", "default")
    assert "ghost" in caplog.text


def test_unknown_dialed_number_falls_back_and_logs_a_warning(caplog):
    with caplog.at_level(logging.WARNING):
        r = _resolve(dialed="+15555559999")
    assert r.source == "default"
    assert "+15555559999" in caplog.text


def test_metadata_that_is_not_json_is_ignored():
    assert _resolve(metadata="not json", env="maple_ridge").source == "env"


def test_to_e164():
    assert to_e164("3035550142") == "+13035550142"
    assert to_e164("+1 303 555 0142") == "+13035550142"
    assert to_e164("12") is None
    assert to_e164(None) is None