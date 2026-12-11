"""The mock's bookings file (architecture.md section 11.2).

One JSON file shared by every call process, changed only under an exclusive lock.
fcntl is not available on Windows; use WSL there.
"""

import fcntl
import json
import os
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path


def state_dir() -> Path:
    return Path(os.environ.get("MOCK_STATE_DIR", ".mock_state"))


@contextmanager
def _locked():
    """Hold the lock for one read-change-write. Yields the path of bookings.json."""
    folder = state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "bookings.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield folder / "bookings.json"
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _read(path: Path) -> dict[str, list[dict]]:
    return json.loads(path.read_text()) if path.exists() else {}


def _write(path: Path, data: dict[str, list[dict]], today: date) -> None:
    """Drop past dates and empty entries, then write."""
    kept = {k: v for k, v in data.items() if v and k.split("/", 1)[0] >= today.isoformat()}
    path.write_text(json.dumps(kept, indent=2))


def taken(key: str) -> int:
    """How many bookings exist for this date and window."""
    with _locked() as path:
        return len(_read(path).get(key, []))


def add(key: str, capacity: int, call_id: str, today: date) -> str | None:
    """Book one place. Returns a confirmation id, or None when the window is full."""
    with _locked() as path:
        data = _read(path)
        entries = data.setdefault(key, [])
        if len(entries) >= capacity:
            return None
        confirmation_id = "C-" + uuid.uuid4().hex[:8].upper()
        entries.append({"call_id": call_id, "confirmation_id": confirmation_id})
        _write(path, data, today)
        return confirmation_id


def remove(key: str, call_id: str, today: date) -> bool:
    """Remove this call's booking for one window. True if one was removed."""
    with _locked() as path:
        data = _read(path)
        entries = data.get(key, [])
        mine = next((e for e in entries if e["call_id"] == call_id), None)
        if mine is None:
            return False
        entries.remove(mine)
        _write(path, data, today)
        return True