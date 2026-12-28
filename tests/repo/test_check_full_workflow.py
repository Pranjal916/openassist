""".github/workflows/check-full.yml: the check step exits with make's status and keeps its transcript, and a
ref on no branch of origin is refused before any of it runs."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.repo import ref_guard

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / ".github" / "workflows"
DOC = yaml.safe_load((WORKFLOWS / "check-full.yml").read_text(encoding="utf-8"))
JOB = DOC["jobs"]["check-full"]
STEPS = JOB["steps"]


def _index(predicate) -> int:
    found = [i for i, step in enumerate(STEPS) if predicate(step)]
    assert len(found) == 1, f"expected exactly one matching step, found {len(found)}"
    return found[0]


def test_a_ref_on_no_branch_of_origin_is_refused_before_anything_of_it_runs(tmp_path):
    """A dispatch may name a fork's pull ref (refs/pull/7/head, kept at refs/remotes/pull/7/head) or a bare sha:
    neither runs. The step is run in a real repository laid out as checkout leaves it."""
    guard = _index(lambda s: s.get("name") == "the ref is on a branch of origin")
    assert guard == 1 and guard < _index(lambda s: s.get("id") == "check")
    assert ref_guard.guard_exits(STEPS[guard]["run"], tmp_path) == {"origin": 0, "pull": 1, "bare": 1}


@pytest.mark.parametrize("rc", [0, 2])
def test_the_check_step_writes_the_transcript_and_exits_with_makes_status(tmp_path, rc):
    sha = "0123456789abcdef0123456789abcdef01234567"
    bin_ = tmp_path / "bin"; bin_.mkdir()
    green = f'echo "check: GREEN HEAD={sha} tree=clean"; ' if rc == 0 else "echo boom >&2; "
    (bin_ / "make").write_text(f'#!/usr/bin/env bash\n[ "$*" = "check" ] || exit 99\n'
                               f'echo "check: HEAD={sha} tree=clean"; {green}exit {rc}\n')
    (bin_ / "make").chmod(0o755)
    step = STEPS[_index(lambda s: s.get("id") == "check")]
    assert step["shell"] == "bash"
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path)}
    done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]], env=env,
                          capture_output=True, text=True)
    assert done.returncode == rc
    lines = (tmp_path / "check.log").read_text().splitlines()
    assert lines[0] == f"check: HEAD={sha} tree=clean" and lines[-1] == f"EXIT={rc}"
    assert (lines[-2] == f"check: GREEN HEAD={sha} tree=clean") is (rc == 0)
