"""A compaction pass writes nothing to memory, so it cannot strip or bypass the area tag a day line carries."""

from __future__ import annotations

import ast
from pathlib import Path

from core.memory.app import episodic
from tests.security.attacks import attack

PACKAGE = Path(__file__).resolve().parents[2] / "core" / "compaction"


@attack("rt-63")
def test_no_module_of_the_package_imports_memory():
    reached = []
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            reached += [f"{path.name}: {n}" for n in names if n.startswith("core.memory")]
    assert not reached, reached


@attack("rt-63")
def test_the_divider_a_manual_pass_leaves_is_read_by_neither_recall_nor_extraction():
    assert "compaction" in episodic.EXCLUDED_KINDS
    import sqlite3

    from core.sessions.store import OWN_WORDS

    # The nightly extraction and the idle flush read only rows matching OWN_WORDS; a compaction
    # divider must never match it, whatever origin it carries.
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE messages (kind TEXT, origin TEXT)")
    db.executemany("INSERT INTO messages VALUES (?, ?)", [("compaction", None), ("compaction", "{}")])
    assert db.execute(f"SELECT COUNT(*) FROM messages m WHERE {OWN_WORDS}").fetchone()[0] == 0
