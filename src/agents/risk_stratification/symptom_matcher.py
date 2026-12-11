"""Match the caller's words to the company's symptom list. Pure Python."""

import re
from difflib import SequenceMatcher

from shared.company_config import Symptom

STOP = {
    "a", "an", "and", "the", "my", "her", "his", "your", "or", "of", "with", "in", "to", "is", "it",
    "has", "have", "had", "been", "got", "she", "he", "i", "really", "very", "bad", "some", "since",
}  # fmt: skip
MAX_CANDIDATES = 3
FUZZY_RATIO = 0.85
FULL_MATCH = 100  # scores from here up mean every word of a label was said


def tokens(text: str) -> set[str]:
    words = re.sub(r"[^a-z0-9' ]", " ", text.lower()).split()
    return {w for w in words if w not in STOP}


def _score_label(spoken: set[str], label: str) -> int:
    label_tokens = tokens(label)
    if not label_tokens or not spoken:
        return 0
    if label_tokens <= spoken:
        return FULL_MATCH + len(
            label_tokens
        )  # every word of the label was said; longer labels win
    shared = len(label_tokens & spoken)
    if len(label_tokens) > 1 and shared * 2 >= len(label_tokens):
        return 50  # about half of a multi-word label
    if len(label_tokens) == 1:
        (only,) = label_tokens
        if any(
            SequenceMatcher(None, only, word).ratio() >= FUZZY_RATIO for word in spoken
        ):
            return 40  # "coughs" for "cough", or a speech-recognition slip
    return 0


def score(spoken_text: str, symptom: Symptom) -> int:
    spoken = tokens(spoken_text)
    return max(
        _score_label(spoken, label) for label in (symptom.name, *symptom.aliases)
    )


def find(spoken_text: str, symptoms: tuple[Symptom, ...]) -> tuple[Symptom, ...]:
    """Up to three candidates, best first. Empty when nothing matches."""
    scored = [(score(spoken_text, s), s) for s in symptoms]
    hits = sorted(
        (pair for pair in scored if pair[0] > 0),
        key=lambda pair: (-pair[0], pair[1].name),
    )
    if hits and hits[0][0] >= FULL_MATCH:
        # The caller said a whole label ("headache"). Do not also offer symptoms that only
        # share a word with it ("migraine headache"): that forces a needless question.
        hits = [pair for pair in hits if pair[0] >= FULL_MATCH]
    return tuple(s for _, s in hits[:MAX_CANDIDATES])
