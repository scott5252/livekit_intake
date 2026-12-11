from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from shared.company_config import CompanyConfig

MAX_OFFERED = 2


@dataclass(frozen=True)
class Slot:
    window_id: str
    date: date
    day: str  # "today", "tomorrow", or a weekday name
    part_of_day: str  # "morning", "afternoon", "evening"
    start: str  # "08:00"
    end: str
    capacity: int

    @property
    def key(self) -> str:
        """The bookings-file key: the real date plus the window id."""
        return f"{self.date.isoformat()}/{self.window_id}"

    def spoken(self) -> dict:
        """Facts for the model to word. Not a sentence."""
        return {"window_id": self.window_id, "day": self.day, "from": _clock(self.start), "to": _clock(self.end)}


def _time(text: str) -> time:
    hours, minutes = text.split(":")
    return time(int(hours), int(minutes))


def _clock(text: str) -> str:
    """'08:00' -> '8 AM', '12:00' -> '12 PM', '16:30' -> '4:30 PM'."""
    t = _time(text)
    hour = t.hour % 12 or 12
    minutes = f":{t.minute:02d}" if t.minute else ""
    return f"{hour}{minutes} {'AM' if t.hour < 12 else 'PM'}"


def part_of_day(start: str) -> str:
    hour = _time(start).hour
    if hour < 12:
        return "morning"
    return "afternoon" if hour < 16 else "evening"


def _day_name(offset: int, on: date) -> str:
    return {0: "today", 1: "tomorrow"}.get(offset, on.strftime("%A"))


def all_slots(company: CompanyConfig, now: datetime) -> list[Slot]:
    """Every window in the schedule, dated in the company's time zone."""
    today = now.astimezone(ZoneInfo(company.timezone)).date()
    out = []
    for day in company.schedule:
        on = today + timedelta(days=day.day_offset)
        for window in day.windows:
            out.append(
                Slot(
                    window_id=window.id,
                    date=on,
                    day=_day_name(day.day_offset, on),
                    part_of_day=part_of_day(window.start),
                    start=window.start,
                    end=window.end,
                    capacity=window.capacity,
                )
            )
    return out


def upcoming(company: CompanyConfig, now: datetime) -> list[Slot]:
    """Slots that have not already ended."""
    local = now.astimezone(ZoneInfo(company.timezone))
    return [s for s in all_slots(company, now) if s.date > local.date() or _time(s.end) > local.time()]


def matching(slots: list[Slot], day: str, part: str, already_offered: set[str]) -> list[Slot]:
    """At most two slots for the caller's preference that have not been offered yet."""
    out = [
        s
        for s in slots
        if (day == "any" or s.day == day)
        and (part == "any" or s.part_of_day == part)
        and s.window_id not in already_offered
    ]
    return out[:MAX_OFFERED]