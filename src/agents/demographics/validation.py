"""Structure checks for Demographics. Pure Python.

Code validates structure (ten digits, five digits, a real date). It never
decides what the caller meant; that is the model's job.
"""

import re
from datetime import date

US_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA",
    "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}  # fmt: skip
STATE_CODES = set(US_STATES.values())
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def normalize_phone(text: str) -> str | None:
    """Ten digits, or None. A leading 1 is dropped."""
    digits = re.sub(r"\D", "", text)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else None


def normalize_state(text: str) -> str | None:
    """A two-letter code from a code or a full name, or None."""
    cleaned = text.strip()
    if cleaned.upper() in STATE_CODES:
        return cleaned.upper()
    return US_STATES.get(cleaned.lower())


def normalize_zip(text: str) -> str | None:
    """Exactly five digits, or None. Leading zeros are kept."""
    cleaned = text.strip()
    return cleaned if re.fullmatch(r"\d{5}", cleaned) else None


def parse_dob(text: str, today: date) -> tuple[date | None, str | None]:
    """(date, None) on success, or (None, error code)."""
    if not ISO_DATE.match(text.strip()):
        return None, "invalid_date"
    try:
        value = date.fromisoformat(text.strip())
    except ValueError:
        return None, "invalid_date"  # for example 1948-02-30
    if value > today:
        return None, "future_date"
    return value, None


def age_on(dob: date, today: date) -> int:
    """Age in whole years."""
    had_birthday = (today.month, today.day) >= (dob.month, dob.day)
    return today.year - dob.year - (0 if had_birthday else 1)


def group_digits(digits: str) -> str:
    """3035550142 -> '303 555 0142', for reading back in small groups."""
    if len(digits) == 10:
        return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
    return " ".join(digits)