"""Fixtures for pure tests: a throw-away copy of config/ that a test may break."""

import json
import shutil
from pathlib import Path

import pytest

REAL_CONFIG = Path(__file__).resolve().parents[2] / "config"


@pytest.fixture
def config_copy(tmp_path, monkeypatch) -> Path:
    """Copy config/ to a temp folder and point the loader at it."""
    target = tmp_path / "config"
    shutil.copytree(REAL_CONFIG, target)
    monkeypatch.setenv("INTAKE_CONFIG_DIR", str(target))
    return target


@pytest.fixture
def edit_json():
    """Return a helper that loads a JSON file, lets the test change it, and saves it."""

    def _edit(path: Path, change) -> None:
        data = json.loads(path.read_text())
        change(data)
        path.write_text(json.dumps(data))

    return _edit