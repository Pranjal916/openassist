"""The divider a loop's summary pass leaves in the thread: "earlier turns summarised", one row for each, written after the turn that made the pass. A row is the owner-visible mark and
nothing more: it is not replayed as model context (the transcript's snapshot is). A manual `/compact` writes its own (`adapters/route.py`)."""

from __future__ import annotations

import json
import sqlite3

from core.sessions import store as sessions_mod

__all__ = ["divide"]


def divide(conn: sqlite3.Connection, session_id: str, trace_id: str) -> int:
    """How many divider rows were written: one for each summary pass of the run `trace_id` that has none yet, with the checkpoint's words. Idempotent: a turn read again, or a run
    resumed after a card, is given the rows it lacks and no more."""
    try:
        rows = conn.execute("SELECT record FROM compaction_records WHERE trace_id = ? ORDER BY rowid", (trace_id,)).fetchall()
        written = conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ? AND trace_id = ? AND kind = 'compaction'", (session_id, trace_id)).fetchone()[0]
    except sqlite3.Error:
        return 0
    words: list[str] = []
    for (raw,) in rows:
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        if record.get("rung") == "summary" and str(record.get("summary") or "").strip():
            words.append(str(record["summary"]))
    for text in words[written:]:
        sessions_mod.append(conn, session_id, "assistant", text, trace_id=trace_id, status="ok", kind="compaction")
    return len(words[written:])
