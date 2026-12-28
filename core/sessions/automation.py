"""Whether a machine started a conversation (a walk, a test, a bench): it stays out of the owner's memory.

The mark is the session's declared `attribution` (`core.types.DECLARABLE`): a driven browser declares
`test_poke` (`frontend/src/kernel/lib/attribution.ts`), a script in its `POST /sessions` body. It can only
withhold a write; `core.sessions.store.claim` lifts it. Walkers: `docs/maintainers/README.md`, "The machine lanes".

A run's conversation is its own, or its parent's for a background task (`runs.parent_trace_id`), up to
`_MAX_DEPTH` steps. A run with no conversation (a job, a route's own call) is not a machine's chat.
"""

from __future__ import annotations

import sqlite3

__all__ = ["HEADER", "MACHINE_ATTRIBUTIONS", "NOT_KEPT", "by_automation", "declared"]

#: Header a machine-driven client sends (`frontend/src/kernel/lib/api.ts`, or a walk script), valued with its
#: attribution. Memory routes refuse a write carrying it (`core.api.v1._base.refuse_automation_writes`).
HEADER = "X-OpenAssist-Automation"

#: The declared buckets that mean a machine started the conversation (`core.types.ATTRIBUTIONS`); `unverified` is a person's doubt, not a machine.
MACHINE_ATTRIBUTIONS = ("smoke", "test_poke")

#: What a memory write in such a conversation answers, to the model and in the turn's prompt.
NOT_KEPT = ("Not kept: this conversation was started by automation (a walk or a test), and automation writes nothing to the "
            "owner's memory. Nothing was written.")

_MAX_DEPTH = 8


def declared(value: str | None) -> bool:
    """True when a request's `HEADER` names a machine's attribution."""
    return (value or "").strip().lower() in MACHINE_ATTRIBUTIONS


def by_automation(conn: sqlite3.Connection, *, session_id: str | None = None, trace_id: str | None = None) -> bool:
    """True when `session_id`, or the conversation `trace_id` ran in, carries a machine's attribution."""
    try:
        if not session_id and trace_id:
            session_id = _conversation_of(conn, trace_id)
        if not session_id:
            return False
        row = conn.execute("SELECT attribution FROM sessions WHERE id = ?", (session_id,)).fetchone()
    except sqlite3.Error:
        return False
    return row is not None and row[0] in MACHINE_ATTRIBUTIONS


def _conversation_of(conn: sqlite3.Connection, trace_id: str) -> str | None:
    for _ in range(_MAX_DEPTH):
        row = conn.execute("SELECT conversation_id, parent_trace_id FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
        if row is None:
            return None
        if row[0]:
            return str(row[0])
        if not row[1]:
            return None
        trace_id = str(row[1])
    return None
