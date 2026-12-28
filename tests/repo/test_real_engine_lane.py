"""The real-engine tests (marker `real_engine`) are not part of `make test`, so not of `make check`."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _make(*args: str) -> str:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_WORKERS", "MAKEFLAGS", "MFLAGS")}
    return subprocess.run(["make", "-n", *args], cwd=REPO, env=env, capture_output=True, text=True, check=True).stdout


def test_the_flood_tests_carry_the_marker_that_keeps_them_out_of_the_suite():
    from tests.rooms import test_proxy_flood_real_engine as flood

    marks = flood.pytestmark if isinstance(flood.pytestmark, list) else [flood.pytestmark]
    assert "real_engine" in {mark.name for mark in marks}


def test_make_test_and_so_make_check_leave_the_real_engine_tests_out():
    for target in ("test", "check"):
        out = _make(target)
        # check may append ` and not tooling and not bench` (tools/check_scope.py), so the quote is not closed here
        assert '-m "not real_engine' in out and "test-engine" not in out, target


def test_make_test_engine_runs_only_them_in_one_process_beside_nothing_of_its_own():
    out = _make("test-engine")
    assert "-m real_engine" in out and "not real_engine" not in out
    assert " -n " not in out, "no xdist: ten workers of its own are the load a flood must not meet"
