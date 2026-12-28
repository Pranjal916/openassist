"""The Makefile's `test` target takes pytest-xdist's `-n` from `PYTEST_WORKERS`, `auto` unless set."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _make(*args: str, workers: str | None = None) -> str:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_WORKERS", "MAKEFLAGS", "MFLAGS")}
    if workers is not None:
        env["PYTEST_WORKERS"] = workers
    done = subprocess.run(["make", "-n", *args], cwd=REPO, env=env, capture_output=True, text=True, check=True)
    return done.stdout


def test_the_makefile_defaults_to_auto_and_takes_the_workers_from_the_variable_or_the_environment():
    assert "-n auto " in _make("test") and "-n 4 " in _make("test", "PYTEST_WORKERS=4")
    assert "-n 3 " in _make("test", workers="3")
    assert "-n 3 " in _make("check", workers="3") and "-n auto " in _make("check")  # make check passes it down
