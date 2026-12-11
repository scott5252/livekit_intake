"""Match a spoken insurer name to the company's insurer list. Pure Python.

This is a search over a fixed list, not a judgment about what the caller meant:
the model chose the words to search for, and the caller picks from what comes back.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from shared.company_config import Insurer

FILLER = {
    "insurance",
    "plan",
    "plans",
    "my",
    "the",
    "a",
    "health",
    "card",
    "company",
    "its",
    "it's",
    "is",
    "i",
    "have",
}
MAX_CANDIDATES = 3

EXACT, ALL_TOKENS, SOME_TOKENS, FUZZY = 100, 70, 40, 30
FUZZY_RATIO = 0.82


@dataclass(frozen=True)
class Match:
    candidates: tuple[Insurer, ...]
    needs_carrier: bool = (
        False  # the best match was an entry such as "Medicare Advantage"
    )


def normalize(text: str) -> str:
    """Lower-case, drop punctuation and filler words."""
    words = re.sub(r"[^a-z0-9 ]", " ", text.lower()).split()
    kept = [w for w in words if w not in FILLER]
    return " ".join(kept or words)


def _score_one(spoken: str, label: str) -> int:
    label = normalize(label)
    if not spoken or not label:
        return 0
    if spoken == label:
        return EXACT
    spoken_tokens, label_tokens = set(spoken.split()), set(label.split())
    if spoken_tokens <= label_tokens:
        return ALL_TOKENS
    if len(spoken_tokens & label_tokens) * 2 >= len(spoken_tokens | label_tokens):
        return SOME_TOKENS
    if SequenceMatcher(None, spoken, label).ratio() >= FUZZY_RATIO:
        return FUZZY  # a speech-recognition slip such as "etna" for "aetna"
    return 0


def score(spoken: str, insurer: Insurer) -> int:
    """The best score across the insurer's name and aliases."""
    return max(_score_one(spoken, label) for label in (insurer.name, *insurer.aliases))


def _prefer_state(tier: list[Insurer], state: str | None) -> list[Insurer]:
    """Within equally good matches, prefer plans for the patient's state, then national ones."""
    in_state = [i for i in tier if state and state in i.states]
    if in_state:
        return in_state
    national = [i for i in tier if not i.states]
    return national or tier


def find(
    spoken_name: str, insurers: tuple[Insurer, ...], patient_state: str | None
) -> Match:
    spoken = normalize(spoken_name)
    scored = [(score(spoken, i), i) for i in insurers]
    best = max((s for s, _ in scored), default=0)
    if best == 0:
        return Match(candidates=())
    tier = sorted((i for s, i in scored if s == best), key=lambda i: i.name)
    tier = _prefer_state(tier, patient_state)
    if tier[0].needs_carrier and len(tier) == 1:
        return Match(candidates=(), needs_carrier=True)
    selectable = [i for i in tier if not i.needs_carrier]
    return Match(candidates=tuple(selectable[:MAX_CANDIDATES]))


def normalize_member_id(text: str) -> str | None:
    """Letters and digits only, upper-cased. None if fewer than three remain."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", text).upper()
    return cleaned if len(cleaned) >= 3 else None


def group_member_id(member_id: str) -> str:
    """'W123456789' -> 'W12 345 678 9', for reading back in small groups."""
    return " ".join(member_id[i : i + 3] for i in range(0, len(member_id), 3))
