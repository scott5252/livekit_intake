"""Chapter 6: structure checks for Demographics."""

from datetime import date

import pytest

from agents.demographics import validation as v

TODAY = date(2026, 12, 9)


@pytest.mark.parametrize(
    ("spoken", "stored"),
    [
        ("303 555 0142", "3035550142"),
        ("(303) 555-0142", "3035550142"),
        ("1-303-555-0142", "3035550142"),
        ("555 0142", None),
        ("303 555 01422", None),
    ],
)
def test_normalize_phone(spoken, stored):
    assert v.normalize_phone(spoken) == stored


@pytest.mark.parametrize(
    ("spoken", "code"),
    [("Colorado", "CO"), ("co", "CO"), ("new york", "NY"), ("Narnia", None), ("ZZ", None)],
)
def test_normalize_state(spoken, code):
    assert v.normalize_state(spoken) == code


@pytest.mark.parametrize(
    ("spoken", "stored"),
    [("80202", "80202"), ("02134", "02134"), ("8020", None), ("80202-1234", None), ("eighty", None)],
)
def test_normalize_zip(spoken, stored):
    assert v.normalize_zip(spoken) == stored


def test_parse_dob():
    assert v.parse_dob("1948-03-09", TODAY) == (date(1948, 3, 9), None)
    assert v.parse_dob("1948-02-30", TODAY) == (None, "invalid_date")
    assert v.parse_dob("48-03-09", TODAY) == (None, "invalid_date")
    assert v.parse_dob("2030-01-01", TODAY) == (None, "future_date")


def test_age_on_counts_whole_years():
    assert v.age_on(date(2008, 12, 9), TODAY) == 18
    assert v.age_on(date(2008, 12, 10), TODAY) == 17


def test_group_digits():
    assert v.group_digits("3035550142") == "303 555 0142"