"""Every `dropped-*` decision the memory writers emit is typed in the frontend, and the Changes page
never draws one.
"""
from __future__ import annotations

import ast
import re

from tests import tree

KIND = re.compile(r"dropped-[a-z]+(?:-[a-z]+)*")
CHANGES = tree.ROOT / "frontend" / "src" / "surfaces" / "memory" / "Changes.tsx"
WIRE = tree.ROOT / "frontend" / "src" / "contract" / "wire.ts"


def _emitted() -> set[str]:
    kinds = set()
    for path in (tree.ROOT / "core" / "memory").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and KIND.fullmatch(node.value):
                kinds.add(node.value)
    return kinds


def test_the_writers_emit_dropped_kinds_at_all():
    assert {"dropped-struck", "dropped-diverged"} <= _emitted()


def test_the_changes_page_draws_sentences_and_never_a_decision_slug():
    page = CHANGES.read_text(encoding="utf-8")
    assert "decision" not in page and "DECISION_WHY" not in page
    assert "row.what" in page


def test_every_emitted_dropped_kind_is_in_the_wire_decision_union():
    wire = WIRE.read_text(encoding="utf-8")
    assert sorted(k for k in _emitted() if f'"{k}"' not in wire) == []
