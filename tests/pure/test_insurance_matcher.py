"""Chapter 7: insurer matching and member-ID normalization."""

import pytest

from agents.insurance import matcher
from shared import company_config

INSURERS = company_config.load("harborview").insurers


def ids(spoken: str, state: str | None) -> list[str]:
    return [c.id for c in matcher.find(spoken, INSURERS, state).candidates]


def test_exact_alias_gives_one_candidate():
    assert ids("United", "CO") == ["unitedhealthcare"]


def test_filler_words_are_ignored():
    assert ids("my insurance is Aetna", "CO") == ["aetna"]


def test_blue_cross_in_colorado_is_one_plan():
    assert ids("Blue Cross", "CO") == ["anthem_blue_cross_and_blue_shield"]


def test_blue_cross_in_washington_offers_two():
    assert sorted(ids("Blue Cross", "WA")) == ["premera_blue_cross_of_washington", "regence_blueshield_washington"]


def test_never_more_than_three_candidates():
    assert len(ids("Blue Cross", None)) <= 3


def test_a_speech_recognition_slip_still_matches():
    assert ids("Etna", "CO") == ["aetna"]


def test_no_match():
    found = matcher.find("Zorblax Mutual", INSURERS, "CO")
    assert found.candidates == () and not found.needs_carrier


def test_medicare_advantage_needs_a_carrier_and_cannot_be_selected():
    found = matcher.find("Medicare Advantage", INSURERS, "CO")
    assert found.needs_carrier and found.candidates == ()


def test_plain_medicare_is_selectable():
    assert ids("Medicare", "CO") == ["medicare"]


@pytest.mark.parametrize(
    ("spoken", "stored"),
    [("w12 345-678", "W12345678"), ("abc", "ABC"), ("a-1", None), ("", None)],
)
def test_normalize_member_id(spoken, stored):
    assert matcher.normalize_member_id(spoken) == stored


def test_group_member_id():
    assert matcher.group_member_id("W123456789") == "W12 345 678 9"