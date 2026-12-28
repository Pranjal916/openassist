"""Who may start a scheduled job now: only the three human-tapped routes, and every caller names `tapped`."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

from core.jobs.scheduler import queue as queue_mod


def _start_now_callers() -> list[tuple[str, str, str]]:
    """Every `start_now(...)` call under `core/` as (file, enclosing function, tapped): one entry per call."""
    root = Path(__file__).resolve().parents[2]
    found: list[tuple[str, str, str]] = []

    def visit(node: ast.AST, rel: str, stack: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, rel, stack + (child.name,))
                continue
            func = getattr(child, "func", None)
            if isinstance(child, ast.Call) and getattr(func, "attr", getattr(func, "id", "")) == "start_now":
                tapped = next((f"tapped={kw.value.value}" for kw in child.keywords
                               if kw.arg == "tapped" and isinstance(kw.value, ast.Constant)), "unnamed")
                found.append((rel, ".".join(stack) or "<module>", tapped))
            visit(child, rel, stack)

    for path in sorted((root / "core").rglob("*.py")):
        visit(ast.parse(path.read_text(encoding="utf-8")), str(path.relative_to(root)), ())
    return sorted(found)


def test_only_the_three_tapped_routes_start_a_job_now():
    assert _start_now_callers() == [
        ("core/api/v1/approvals.py", "_run_the_task", "tapped=True"),
        ("core/api/v1/notes.py", "memory_curate", "tapped=True"),
        ("core/api/v1/owner.py", "run_job_now", "tapped=True"),
    ]


def test_tapped_has_no_default():
    """A caller that forgot to say who started the run must not get the writing case by default."""
    param = inspect.signature(queue_mod.start_now).parameters["tapped"]
    assert param.default is inspect.Parameter.empty
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
