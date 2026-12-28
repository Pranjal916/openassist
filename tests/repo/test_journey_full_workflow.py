""".github/workflows/journey-full.yml: it holds no secret, and the sweep comes from the dispatched commit, never from the
ref under test."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import yaml


REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / ".github" / "workflows"
TEXT = (WORKFLOWS / "journey-full.yml").read_text(encoding="utf-8")
DOC = yaml.safe_load(TEXT)
JOB = DOC["jobs"]["journey-full"]
STEPS = JOB["steps"]


def test_it_holds_no_secret_and_can_only_read_the_repository():
    assert DOC["permissions"] == {"contents": "read"}
    assert "secrets." not in TEXT.replace("NO SECRET OF ANY KIND", "")
    assert not any("env" in s and any("TOKEN" in k or "KEY" in k for k in s["env"]) for s in STEPS)


def _checkouts() -> list[int]:
    return [i for i, step in enumerate(STEPS) if str(step.get("uses", "")).startswith("actions/checkout@")]


def test_the_sweep_comes_from_the_dispatched_commit_not_from_the_ref_under_test(tmp_path):
    first, last = _checkouts()
    assert first == 0 and STEPS[first]["with"] == {"ref": "${{ github.sha }}", "persist-credentials": False}  # a ref cut before this file landed has no sweep
    copy = STEPS[first + 1]
    assert first + 1 < last
    tools, temp = tmp_path / "tools", tmp_path / "temp"
    tools.mkdir(); temp.mkdir()
    (tools / "journey-sweep.sh").write_text("#!/bin/sh\n# journey-sweep.sh\n")
    subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", copy["run"]], cwd=tmp_path, check=True,
                   env={**os.environ, "RUNNER_TEMP": str(temp)})
    assert sorted(p.name for p in (temp / "ci-tools").iterdir()) == ["journey-sweep.sh"]
    assert (temp / "ci-tools" / "journey-sweep.sh").read_text() == (tools / "journey-sweep.sh").read_text()
    uses = "\n".join(s.get("run", "") for s in STEPS[last + 1:])
    assert "tools/" not in uses.replace("ci-tools/", "")  # nothing after the ref's checkout reaches into its tree for a tool
