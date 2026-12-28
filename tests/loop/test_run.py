"""The run pipeline's own honesty (`core.agent.loop.run`)."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _production_callers() -> list[str]:
    """Files outside tests that CALL `execute_task` (by name or through a module), never a comment or an import that names it."""
    tracked = subprocess.run(["git", "ls-files", "--", "*.py", ":(exclude)tests/**"], capture_output=True, text=True, cwd=REPO).stdout.split()
    found = []
    for name in tracked:
        if name == "core/agent/loop/run.py":
            continue
        tree = ast.parse((REPO / name).read_text(encoding="utf-8"))
        if any(isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "execute_task" for node in ast.walk(tree)):
            found.append(name)
    return sorted(found)


def test_docstring_names_every_execute_task_lane():
    doc = (REPO / "core" / "agent" / "loop" / "run.py").read_text(encoding="utf-8").split('"""')[1]
    callers = _production_callers()
    for lane in ("cli", "bootstrap", "runbus"):
        assert any(lane in f for f in callers), f"no {lane} lane calls execute_task"
        assert lane in doc, f"docstring does not name the {lane} lane"
    assert "both callers" not in doc
