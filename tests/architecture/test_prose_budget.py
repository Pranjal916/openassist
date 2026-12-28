"""The share of prose in core/ and hostd/ only falls, and no docstring outgrows the cap.

Prose is docstring lines plus full-line comments, over non-blank lines.
`prose_budget.json` holds the share as a ceiling, lowered by each diet commit, and the
docstrings still over the cap, each at its length the day it was listed. A docstring that drops to the
cap leaves the list; a new one over the cap is cut to the rule, never listed.
"""

from __future__ import annotations

import ast
import io
import json
import tokenize
from pathlib import Path

from tests.architecture.strict_packages import HERE, ROOT

TREES = ("core", "hostd")
BUDGET = json.loads((HERE / "prose_budget.json").read_text(encoding="utf-8"))
SLACK = 0.5  # percentage points under the ceiling before the test asks for a lower one
GENERATED = {"core/security/sentinel_wire.py"}  # written by a generator, outside the totals


DEFS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _doc(node: ast.AST) -> ast.Expr | None:
    body = getattr(node, "body", None)
    first = body[0] if body else None
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
        return first
    return None


def _docstrings(tree: ast.Module) -> list[tuple[str, ast.Expr]]:
    """Every module, class and function docstring with its qualified name."""
    found = [("<module>", doc)] if (doc := _doc(tree)) else []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, DEFS):
                if doc := _doc(child):
                    found.append((prefix + child.name, doc))
                walk(child, f"{prefix}{child.name}.")
            else:
                walk(child, prefix)

    walk(tree, "")
    return found


def measure(paths: list[Path]) -> tuple[int, int, dict[str, int]]:
    """Non-blank lines, prose lines, and each docstring's length keyed `path::qualname`."""
    non_blank = prose = 0
    lengths: dict[str, int] = {}
    for path in paths:
        src = path.read_text(encoding="utf-8")
        lines = src.splitlines()
        marked: set[int] = set()
        rel = path.relative_to(ROOT).as_posix()
        for name, expr in _docstrings(ast.parse(src)):
            end = expr.end_lineno or expr.lineno
            marked.update(range(expr.lineno, end + 1))
            key = f"{rel}::{name}"
            lengths[key] = max(lengths.get(key, 0), end - expr.lineno + 1)
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.COMMENT and lines[tok.start[0] - 1].lstrip().startswith("#"):
                marked.add(tok.start[0])
        for number, line in enumerate(lines, 1):
            if line.strip():
                non_blank += 1
                prose += number in marked
    return non_blank, prose, lengths


def source_files() -> list[Path]:
    return sorted(
        p for tree in TREES for p in (ROOT / tree).rglob("*.py")
        if "__pycache__" not in p.parts and p.relative_to(ROOT).as_posix() not in GENERATED
    )


def violations(percent: float, lengths: dict[str, int], budget: dict) -> list[str]:
    found = []
    ceiling, cap, listed = budget["prose_percent"], budget["docstring_cap"], budget["over_cap"]
    if percent > ceiling:
        found.append(f"prose is {percent:.2f}% of core/ and hostd/ lines, over the budget of {ceiling}%: cut prose")
    elif percent < ceiling - SLACK:
        found.append(f"prose fell to {percent:.2f}%: lower prose_percent in prose_budget.json to {percent + 0.01:.2f}")
    for key, length in sorted(lengths.items()):
        limit = listed.get(key, cap)
        if length > limit:
            found.append(f"{key} has a {length}-line docstring, over its ceiling of {limit}: state the rule, not the story")
    for key in sorted(listed):
        if lengths.get(key, 0) <= cap:
            found.append(f"{key} is no longer over {cap} lines: drop it from over_cap in prose_budget.json")
    return found


def test_prose_stays_within_its_budget():
    non_blank, prose, lengths = measure(source_files())
    found = violations(100 * prose / non_blank, lengths, BUDGET)
    assert not found, "\n".join(found)


def test_the_budget_bites():
    budget = {"prose_percent": 25.0, "docstring_cap": 12, "over_cap": {"a.py::f": 20, "b.py::g": 30}}
    assert violations(26.0, {"a.py::f": 21, "b.py::g": 8, "c.py::h": 13}, budget) == [
        "prose is 26.00% of core/ and hostd/ lines, over the budget of 25.0%: cut prose",
        "a.py::f has a 21-line docstring, over its ceiling of 20: state the rule, not the story",
        "c.py::h has a 13-line docstring, over its ceiling of 12: state the rule, not the story",
        "b.py::g is no longer over 12 lines: drop it from over_cap in prose_budget.json",
    ]
    assert violations(24.0, {"a.py::f": 20, "b.py::g": 30}, budget) == [
        "prose fell to 24.00%: lower prose_percent in prose_budget.json to 24.01"]
    assert violations(24.8, {"a.py::f": 13, "b.py::g": 29}, budget) == []
