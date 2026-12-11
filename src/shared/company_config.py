"""Company configuration: frozen dataclasses, a loader, and start-up validation.

Two entry points (architecture.md section 6.7):

- validate_all() runs once when the worker starts and raises ConfigError on any problem.
- load(company_id) runs once per call and returns a frozen CompanyConfig.

This module has no LiveKit imports, so it can be unit-tested directly.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

E164 = re.compile(r"^\+[1-9]\d{6,14}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
ACTIONS = ("end_call", "transfer")
OVERRIDABLE = ("insurers", "symptoms", "red_flags", "screening_questions")


class ConfigError(Exception):
    """A configuration file is missing, malformed or inconsistent."""


def config_dir() -> Path:
    """Folder holding phone_numbers.json, defaults/ and companies/.

    INTAKE_CONFIG_DIR lets tests point at a temporary copy.
    """
    override = os.environ.get("INTAKE_CONFIG_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "config"


# --- Dataclasses ------------------------------------------------------------------


@dataclass(frozen=True)
class Voice:
    tts_model: str
    voice_id: str
    stt_model: str
    stt_language: str | None


@dataclass(frozen=True)
class Greeting:
    upfront_disclaimer: str
    disclaimer_interruptible: bool
    offer_spanish: bool
    spanish_offer_text: str


@dataclass(frozen=True)
class ServiceArea:
    states: tuple[str, ...]
    zip_prefixes: tuple[str, ...]


@dataclass(frozen=True)
class ClosingGuidance:
    booked: str
    transfer: str
    goodbye: str


@dataclass(frozen=True)
class Insurer:
    id: str
    name: str
    aliases: tuple[str, ...]
    type: str
    states: tuple[str, ...]
    needs_carrier: bool


@dataclass(frozen=True)
class Symptom:
    id: str
    name: str
    aliases: tuple[str, ...]
    category: str
    acuity: int


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    weight_yes: int


@dataclass(frozen=True)
class SafetyItem:
    """One offboarding category or one red flag. Both have the same shape."""

    id: str
    enabled: bool
    description: str
    examples: tuple[str, ...]
    not_examples: tuple[str, ...]
    script: str
    action: str
    repeat_script: bool


@dataclass(frozen=True)
class Window:
    id: str
    start: str
    end: str
    capacity: int


@dataclass(frozen=True)
class ScheduleDay:
    day_offset: int
    windows: tuple[Window, ...]


@dataclass(frozen=True)
class CompanyConfig:
    company_id: str
    name: str
    spoken_name: str
    agent_first_name: str
    timezone: str
    voice: Voice
    greeting: Greeting
    failure_message: str
    service_area: ServiceArea
    min_age: int
    window_hours: int
    visit_type_phrase: str
    score_threshold: int
    max_symptoms: int
    closing: ClosingGuidance
    insurers: tuple[Insurer, ...]
    symptoms: tuple[Symptom, ...]
    red_flags: tuple[SafetyItem, ...]
    screening_questions: dict[str, tuple[Question, ...]]
    offboarding_preface: str
    offboarding: tuple[SafetyItem, ...]
    schedule: tuple[ScheduleDay, ...]

    def symptom(self, symptom_id: str) -> Symptom | None:
        return next((s for s in self.symptoms if s.id == symptom_id), None)

    def insurer(self, insurer_id: str) -> Insurer | None:
        return next((i for i in self.insurers if i.id == insurer_id), None)


@dataclass(frozen=True)
class PhoneNumbers:
    default_company_id: str
    numbers: dict[str, str]


# --- Reading and checking ---------------------------------------------------------


def _read(path: Path) -> Any:
    if not path.exists():
        raise ConfigError(f"{path}: file not found")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path}: not valid JSON ({e})") from e


def _need(d: Any, key: str, kind: type | tuple[type, ...], path: Path, where: str = "") -> Any:
    """Return d[key], or raise naming the file and the key."""
    label = f"{where}.{key}" if where else key
    if not isinstance(d, dict) or key not in d:
        raise ConfigError(f"{path}: missing key '{label}'")
    value = d[key]
    # bool is a subclass of int in Python; do not accept true/false where a number is expected.
    if isinstance(value, bool) and kind is int:
        raise ConfigError(f"{path}: '{label}' must be a number")
    if not isinstance(value, kind):
        raise ConfigError(f"{path}: '{label}' has the wrong type")
    return value


def _text(d: Any, key: str, path: Path, where: str = "") -> str:
    value = _need(d, key, str, path, where)
    if not value.strip():
        label = f"{where}.{key}" if where else key
        raise ConfigError(f"{path}: '{label}' must not be empty")
    return value


def _unique(ids: list[str], path: Path) -> None:
    seen: set[str] = set()
    for i in ids:
        if i in seen:
            raise ConfigError(f"{path}: duplicate id '{i}'")
        seen.add(i)


def _strs(d: dict, key: str, path: Path, where: str = "") -> tuple[str, ...]:
    return tuple(_need(d, key, list, path, where))


def _insurers(path: Path) -> tuple[Insurer, ...]:
    raw = _read(path)
    if not isinstance(raw, list):
        raise ConfigError(f"{path}: must be a list")
    out = [
        Insurer(
            id=_text(e, "id", path),
            name=_text(e, "name", path),
            aliases=_strs(e, "aliases", path),
            type=_text(e, "type", path),
            states=_strs(e, "states", path),
            needs_carrier=_need(e, "needs_carrier", bool, path),
        )
        for e in raw
    ]
    _unique([i.id for i in out], path)
    return tuple(out)


def _symptoms(path: Path) -> tuple[Symptom, ...]:
    raw = _read(path)
    if not isinstance(raw, list):
        raise ConfigError(f"{path}: must be a list")
    out = []
    for e in raw:
        acuity = _need(e, "acuity", int, path)
        sid = _text(e, "id", path)
        if not 1 <= acuity <= 3:
            raise ConfigError(f"{path}: symptom '{sid}' has acuity {acuity}; it must be 1 to 3")
        out.append(
            Symptom(
                id=sid,
                name=_text(e, "name", path),
                aliases=_strs(e, "aliases", path),
                category=_need(e, "category", str, path),
                acuity=acuity,
            )
        )
    _unique([s.id for s in out], path)
    return tuple(out)


def _safety_item(e: dict, path: Path, description_key: str) -> SafetyItem:
    item_id = _text(e, "id", path)
    action = _text(e, "action", path, item_id)
    if action not in ACTIONS:
        raise ConfigError(f"{path}: '{item_id}.action' must be one of {ACTIONS}, not '{action}'")
    return SafetyItem(
        id=item_id,
        enabled=_need(e, "enabled", bool, path, item_id),
        description=_text(e, description_key, path, item_id),
        examples=tuple(e.get("examples", [])),
        not_examples=tuple(e.get("not_examples", [])),
        script=_text(e, "script", path, item_id),
        action=action,
        repeat_script=_need(e, "repeat_script", bool, path, item_id),
    )


def _red_flags(path: Path) -> tuple[SafetyItem, ...]:
    raw = _read(path)
    if not isinstance(raw, list):
        raise ConfigError(f"{path}: must be a list")
    out = [_safety_item(e, path, "description") for e in raw]
    _unique([f.id for f in out], path)
    return tuple(out)


def _offboarding(path: Path) -> tuple[str, tuple[SafetyItem, ...]]:
    raw = _read(path)
    preface = _text(raw, "preface", path)
    cats = [_safety_item(e, path, "trigger") for e in _need(raw, "categories", list, path)]
    _unique([c.id for c in cats], path)
    return preface, tuple(cats)


def _questions(path: Path, symptom_ids: set[str]) -> dict[str, tuple[Question, ...]]:
    raw = _read(path)
    if not isinstance(raw, dict) or "_default" not in raw:
        raise ConfigError(f"{path}: missing key '_default'")
    out: dict[str, tuple[Question, ...]] = {}
    for key, items in raw.items():
        if key != "_default" and key not in symptom_ids:
            raise ConfigError(f"{path}: key '{key}' is neither a symptom id nor '_default'")
        qs = tuple(
            Question(
                id=_text(q, "id", path, key),
                text=_text(q, "text", path, key),
                weight_yes=_need(q, "weight_yes", int, path, key),
            )
            for q in items
        )
        _unique([q.id for q in qs], path)
        out[key] = qs
    return out


def _schedule(path: Path) -> tuple[ScheduleDay, ...]:
    raw = _read(path)
    days = []
    ids: list[str] = []
    for d in _need(raw, "days", list, path):
        windows = []
        for w in _need(d, "windows", list, path):
            wid = _text(w, "id", path)
            start, end = _text(w, "start", path, wid), _text(w, "end", path, wid)
            if not HHMM.match(start) or not HHMM.match(end):
                raise ConfigError(f"{path}: window '{wid}' times must be HH:MM")
            if end <= start:
                raise ConfigError(f"{path}: window '{wid}' must end after it starts")
            capacity = _need(w, "capacity", int, path, wid)
            windows.append(Window(id=wid, start=start, end=end, capacity=capacity))
            ids.append(wid)
        days.append(ScheduleDay(day_offset=_need(d, "day_offset", int, path), windows=tuple(windows)))
    _unique(ids, path)
    return tuple(days)


def load_phone_numbers() -> PhoneNumbers:
    path = config_dir() / "phone_numbers.json"
    raw = _read(path)
    numbers = _need(raw, "numbers", dict, path)
    for number in numbers:
        if not E164.match(number):
            raise ConfigError(f"{path}: '{number}' is not in E.164 form (for example +15555550100)")
    return PhoneNumbers(default_company_id=_text(raw, "default_company_id", path), numbers=dict(numbers))


def company_ids() -> list[str]:
    folder = config_dir() / "companies"
    if not folder.is_dir():
        raise ConfigError(f"{folder}: folder not found")
    return sorted(p.name for p in folder.iterdir() if p.is_dir())


def load(company_id: str) -> CompanyConfig:
    """Load one company. Raises ConfigError naming the file and key on any problem."""
    root = config_dir()
    folder = root / "companies" / company_id
    path = folder / "company.json"
    raw = _read(path)

    if _text(raw, "company_id", path) != company_id:
        raise ConfigError(f"{path}: 'company_id' must equal the folder name '{company_id}'")

    timezone = _text(raw, "timezone", path)
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ConfigError(f"{path}: 'timezone' is not a valid time-zone name: '{timezone}'") from e

    v = _need(raw, "voice", dict, path)
    voice = Voice(
        tts_model=_text(v, "tts_model", path, "voice"),
        voice_id=_text(v, "voice_id", path, "voice"),
        stt_model=_text(v, "stt_model", path, "voice"),
        stt_language=v.get("stt_language"),
    )

    g = _need(raw, "greeting", dict, path)
    greeting = Greeting(
        upfront_disclaimer=_text(g, "upfront_disclaimer", path, "greeting"),
        disclaimer_interruptible=_need(g, "disclaimer_interruptible", bool, path, "greeting"),
        offer_spanish=_need(g, "offer_spanish", bool, path, "greeting"),
        spanish_offer_text=_need(g, "spanish_offer_text", str, path, "greeting"),
    )
    if greeting.offer_spanish and not greeting.spanish_offer_text.strip():
        raise ConfigError(f"{path}: 'greeting.spanish_offer_text' must not be empty when offer_spanish is true")

    area = _need(raw, "service_area", dict, path)
    service = _need(raw, "service", dict, path)
    min_age = _need(service, "min_age", int, path, "service")
    if min_age < 0:
        raise ConfigError(f"{path}: 'service.min_age' must not be negative")
    visit = _need(raw, "visit", dict, path)
    risk = _need(raw, "risk", dict, path)
    c = _need(raw, "closing_guidance", dict, path)
    closing = ClosingGuidance(
        booked=_text(c, "booked", path, "closing_guidance"),
        transfer=_text(c, "transfer", path, "closing_guidance"),
        goodbye=_text(c, "goodbye", path, "closing_guidance"),
    )

    # overrides: null means "use config/defaults/<name>.json"; a string is a file in this folder.
    overrides = _need(raw, "overrides", dict, path)
    files: dict[str, Path] = {}
    for name in OVERRIDABLE:
        override = overrides.get(name)
        if override is None:
            files[name] = root / "defaults" / f"{name}.json"
        else:
            files[name] = folder / override
            if not files[name].exists():
                raise ConfigError(f"{path}: 'overrides.{name}' names a file that does not exist: {override}")

    symptoms = _symptoms(files["symptoms"])
    red_flags = _red_flags(files["red_flags"])

    # Offboarding: the company's categories, plus any default category it omits.
    _, default_cats = _offboarding(root / "defaults" / "offboarding.json")
    preface, company_cats = _offboarding(folder / "offboarding.json")
    have = {cat.id for cat in company_cats}
    categories = company_cats + tuple(cat for cat in default_cats if cat.id not in have)

    clash = {f.id for f in red_flags} & {cat.id for cat in categories}
    if clash:
        raise ConfigError(
            f"{folder / 'offboarding.json'}: id '{sorted(clash)[0]}' is used by both a red flag and an offboarding category"
        )

    return CompanyConfig(
        company_id=company_id,
        name=_text(raw, "name", path),
        spoken_name=_text(raw, "spoken_name", path),
        agent_first_name=_text(raw, "agent_first_name", path),
        timezone=timezone,
        voice=voice,
        greeting=greeting,
        failure_message=_text(raw, "failure_message", path),
        service_area=ServiceArea(
            states=_strs(area, "states", path, "service_area"),
            zip_prefixes=_strs(area, "zip_prefixes", path, "service_area"),
        ),
        min_age=min_age,
        window_hours=_need(visit, "window_hours", int, path, "visit"),
        visit_type_phrase=_text(visit, "visit_type_phrase", path, "visit"),
        score_threshold=_need(risk, "score_threshold", int, path, "risk"),
        max_symptoms=_need(risk, "max_symptoms", int, path, "risk"),
        closing=closing,
        insurers=_insurers(files["insurers"]),
        symptoms=symptoms,
        red_flags=red_flags,
        screening_questions=_questions(files["screening_questions"], {s.id for s in symptoms}),
        offboarding_preface=preface,
        offboarding=categories,
        schedule=_schedule(folder / "schedule.json"),
    )


def validate_all() -> list[str]:
    """Load everything once. Call this when the worker starts.

    Returns the list of company ids. Raises ConfigError on the first problem found.
    """
    ids = company_ids()
    for company_id in ids:
        load(company_id)

    phones = load_phone_numbers()
    path = config_dir() / "phone_numbers.json"
    if phones.default_company_id not in ids:
        raise ConfigError(f"{path}: 'default_company_id' points to a company with no folder: '{phones.default_company_id}'")
    for number, company_id in phones.numbers.items():
        if company_id not in ids:
            raise ConfigError(f"{path}: '{number}' points to a company with no folder: '{company_id}'")
    return ids