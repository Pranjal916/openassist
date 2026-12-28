"""The loop seam stays narrow and has one implementation until another is tried."""

from __future__ import annotations

import ast
import subprocess
import sys

from core.agent.contract import LoopAdapter
from tests.architecture.strict_packages import ROOT

SEAM_MEMBERS = {"last_status", "last_output", "run_task"}
IMPLEMENTATIONS = {("core/agent/contract.py", "LoopAdapter"), ("core/agent/turn.py", "AgentLoop")}

PROBE = '''\
from collections.abc import AsyncIterator

from core.agent.contract import LoopAdapter
from core.agent.turn import AgentLoop
from core.types import Caps, Context, Event, Task


def the_loop_is_a_seam(loop: AgentLoop) -> LoopAdapter:
    return loop


class NoOutcome:
    def run_task(self, task: Task, ctx: Context, caps: Caps) -> AsyncIterator[Event]:
        raise NotImplementedError


def a_wrong_class_is_not(wrong: NoOutcome) -> LoopAdapter:
    return wrong
'''


def _members(source: str) -> set[str]:
    cls = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ClassDef) and n.name == "LoopAdapter")
    return {n.target.id for n in cls.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)} | {
        n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _run_task_classes(files: dict[str, str]) -> set[tuple[str, str]]:
    """Every (path, class) in `files` (path -> source) with a `run_task` method of its own."""
    return {
        (path, node.name)
        for path, source in files.items() for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ClassDef) and any(
            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "run_task" for n in node.body)
    }


def test_the_seam_holds_only_what_the_executor_reads():
    assert _members((ROOT / "core/agent/contract.py").read_text(encoding="utf-8")) == SEAM_MEMBERS


def test_agent_loop_is_the_only_implementation():
    core = {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8") for p in sorted((ROOT / "core").rglob("*.py"))}
    assert _run_task_classes(core) == IMPLEMENTATIONS


def test_the_walks_see_a_second_implementation_and_a_wider_seam():
    """Negative control: a `run_task` class elsewhere, and a new member, are both found."""
    other = "class Other:\n    async def run_task(self, task, ctx, caps):\n        yield\n"
    assert _run_task_classes({"core/x.py": other}) == {("core/x.py", "Other")}
    wider = "class LoopAdapter:\n    last_status: str\n    def run_task(self): ...\n    def close(self): ...\n"
    assert _members(wider) == {"last_status", "run_task", "close"}


def test_a_class_without_the_seam_is_not_a_loop_adapter():
    class NoOutcome:
        def run_task(self, task, ctx, caps): ...

    assert not isinstance(NoOutcome(), LoopAdapter)
    assert not isinstance(object(), LoopAdapter)


def test_mypy_accepts_the_agent_loop_as_a_loop_adapter_and_refuses_a_wrong_class(tmp_path):
    probe = tmp_path / "seam_probe.py"
    probe.write_text(PROBE, encoding="utf-8")
    out = subprocess.run(
        [sys.executable, "-m", "mypy", "--config-file", str(ROOT / "pyproject.toml"),
         "--cache-dir", str(tmp_path / ".mypy_cache"), str(probe)],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    errors = [line for line in (out.stdout + out.stderr).splitlines() if ": error" in line]
    wrong = PROBE.splitlines().index("    return wrong") + 1
    assert [line.split(": error")[0] for line in errors] == [f"{probe}:{wrong}"], out.stdout + out.stderr
