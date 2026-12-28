"""The words of a model call, written beside its `events` row while the owner keeps them.

`SqliteEventSink.emit` calls `keep` for a `model_call` carrying `Event.call_text`, which the loop sets only
while `retention.days` is on. Redacted by the same `core.util.redact.redact` as a tool's arguments (with this
process's bearers), over every string of the request, system prompt and response.
"""

from __future__ import annotations

import json
import sqlite3

from core.util.redact import walked

__all__ = ["keep", "scrub", "prune"]


def scrub(value):
    """`value` with every string in it redacted (`redact.walked`); lists and dicts are walked, the rest kept."""
    return walked(value)


def keep(conn: sqlite3.Connection, event_id: int, trace_id: str, ts: int, text: dict) -> None:
    """File one call's `system`, `request` and `response`, redacted, against its event row."""
    clean = scrub(text)
    conn.execute(
        "INSERT OR REPLACE INTO call_text (event_id, trace_id, ts, system, request, response) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (event_id, trace_id, ts, clean.get("system"),
         json.dumps(clean.get("request"), default=str, separators=(",", ":"))
         if clean.get("request") is not None else None,
         clean.get("response")))


def prune(conn: sqlite3.Connection, cutoff_ms: int, *, now_ms: int) -> int:
    """Empty the text of every kept call made before `cutoff_ms`; returns how many rows. The row stays, with
    `pruned_ms` set, so a pruned call differs from one never kept."""
    with conn:
        cur = conn.execute(
            "UPDATE call_text SET system = NULL, request = NULL, response = NULL, pruned_ms = ? "
            "WHERE ts < ? AND pruned_ms IS NULL", (now_ms, cutoff_ms))
    return cur.rowcount
