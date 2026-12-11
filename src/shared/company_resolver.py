"""Choose the company for one call (architecture.md section 6.1).

Order: job metadata, then the COMPANY_ID environment variable, then the dialed
number, then the default. An unknown id or number falls back to the default and
is logged. Pure Python: the entrypoint passes in the raw values.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from shared.company_config import PhoneNumbers

logger = logging.getLogger("intake.company")


@dataclass(frozen=True)
class Resolution:
    company_id: str
    source: str  # "metadata", "env", "dialed_number" or "default"


def to_e164(number: str | None) -> str | None:
    """Normalize a US phone number to E.164. Returns None if it cannot be."""
    if not number:
        return None
    digits = re.sub(r"\D", "", number)
    if number.strip().startswith("+") and 7 <= len(digits) <= 15:
        return "+" + digits
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return None


def _from_metadata(metadata: str | None) -> str | None:
    if not metadata:
        return None
    try:
        data = json.loads(metadata)
    except json.JSONDecodeError:
        logger.warning("job metadata is not JSON; ignoring it")
        return None
    value = data.get("company_id") if isinstance(data, dict) else None
    return value if isinstance(value, str) and value else None


def resolve(
    *,
    metadata: str | None,
    env_company_id: str | None,
    dialed_number: str | None,
    phones: PhoneNumbers,
    known_ids: list[str],
) -> Resolution:
    for source, candidate in (
        ("metadata", _from_metadata(metadata)),
        ("env", env_company_id or None),
    ):
        if candidate is None:
            continue
        if candidate in known_ids:
            return Resolution(candidate, source)
        logger.error("unknown company_id '%s' from %s; using the default company", candidate, source)
        return Resolution(phones.default_company_id, "default")

    dialed = to_e164(dialed_number)
    if dialed is not None:
        company_id = phones.numbers.get(dialed)
        if company_id is not None:
            return Resolution(company_id, "dialed_number")
        logger.warning("dialed number %s is not in phone_numbers.json; using the default company", dialed)

    return Resolution(phones.default_company_id, "default")