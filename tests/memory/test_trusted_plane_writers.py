"""The nightly extract and curate writers never ask the sentinel, and no writer spells MEMORY.md's heading itself."""

from __future__ import annotations

import ast
from pathlib import Path

from tests import tree

#: The two modules that ask the sentinel to decide a call. `core.security.turn` is not one: the
#: job's `begin_turn` mints its capability and decides nothing.
SENTINEL_DOORS = ("core.security.gateway_client", "core.security.gateway_execute")

WRITERS = [*sorted((tree.ROOT / "core" / "memory").rglob("*.py")),
           tree.ROOT / "core" / "jobs" / "builtin.py"]


def _doors_imported(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            names = [base, *(f"{base}.{a.name}" for a in node.names)]
        found += [n for n in names if n.startswith(SENTINEL_DOORS)]
    return found


def test_no_extract_or_curate_writer_imports_a_door_to_the_sentinel():
    assert WRITERS and any(p.name == "curate.py" for p in WRITERS)
    offenders = {str(p.relative_to(tree.ROOT)): _doors_imported(p)
                 for p in WRITERS if _doors_imported(p)}
    assert not offenders, 'a nightly writer reaches the sentinel'


def test_the_check_sees_a_module_that_does_reach_the_sentinel():
    """Negative control: the loop's gate imports `authorize` from the client."""
    assert _doors_imported(tree.ROOT / "core" / "agent" / "gate.py")


def test_no_writer_spells_the_memory_heading_itself():
    """`folder.MEMORY_HEADING` is the one spelling; a second one would open MEMORY.md under a heading readers miss."""
    from core.memory.adapters import folder
    own = tree.ROOT / "core" / "memory" / "adapters" / "folder.py"
    spelled = set()
    for path in (tree.ROOT / "core").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if path != own else ():
            literal = isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.strip().lower() == "# memory"
            bare_heading = isinstance(node, ast.keyword) and node.arg == "heading" \
                and isinstance(node.value, ast.Constant) and "memory" in path.parts
            if literal or bare_heading:
                spelled.add(str(path.relative_to(tree.ROOT)))
    assert folder.MEMORY_HEADING.strip().lower() == "# memory" and sorted(spelled) == []
