"""The parent link, read: whether a run is a subagent, and whose it is.

Split from `core.agent.subagents.tasks` so `core.security.approvals` and `core.sessions.store`, below the loop, can
ask; `core.agent.subagents.tasks` re-imports these and still creates, runs and delivers subagents.
"""

from __future__ import annotations

import sqlite3
from core.db import migrate as migrations

__all__ = ["SCHEMA_VERSION", "schema_ready", "parent_of", "is_subagent"]

#: The migration that adds the parent link, `began_ms`, the anchor and `messages.kind`.
SCHEMA_VERSION = 92

_READY: set[str] = set()


def schema_ready(conn: sqlite3.Connection) -> bool:
    """Has this database got migration 092? Cached per file once it has.

    The room never migrates (the door does, `core/cell/app._sweep_this_role`), so it can meet a database a
    migration behind. Hot-path reads of a 092 column ask this first and read "not yet" as "no parent". True is
    cached (schemas never go backwards); False is asked again.
    """

    try:
        # By position (seq, name, file): a connection without `sqlite3.Row` must answer too.
        key = str(conn.execute("PRAGMA database_list").fetchone()[2] or ":memory:")
    except sqlite3.Error:
        return False
    if key in _READY:
        return True
    try:
        ready = migrations.applied_version(conn) >= SCHEMA_VERSION
    except sqlite3.Error:
        return False
    if ready and key != ":memory:" and key:
        _READY.add(key)
    return ready


def parent_of(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """The run's parent trace, or None — and None on a database without migration 092."""
    if not trace_id or not schema_ready(conn):
        return None
    row = conn.execute("SELECT parent_trace_id FROM runs WHERE trace_id = ?",
                       (trace_id,)).fetchone()
    return (row["parent_trace_id"] if row is not None else None) or None


def is_subagent(conn: sqlite3.Connection, trace_id: str) -> bool:
    """Does this run have a parent? False on a database without migration 092."""
    return parent_of(conn, trace_id) is not None
