"""The plugin tools a run's turn was offered, stored on its row (`runs.offered_plugin_tools`, migration 152).

A later read answers from the turn, not from what is installed then. The loop writes it as each leg begins
(`record`); `GET /tools?trace=` reads it (`of_run`). No plugin offered is `[]`; nothing stored reads as None.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterable

__all__ = ["of_run", "record"]

log = logging.getLogger(__name__)


def record(conn: sqlite3.Connection, trace_id: str, names: Iterable[str]) -> None:
    """Store `names` (the wire names of the plugin tools this leg was offered, in the order they are sent) on the run, replacing an earlier leg's. Never raises: a turn whose list could not
    be written runs, and its reader falls back."""
    try:
        with conn:
            conn.execute("UPDATE runs SET offered_plugin_tools = ? WHERE trace_id = ?", (json.dumps(list(names)), trace_id))
    except sqlite3.Error as exc:
        log.warning("the plugin tools offered to run %s were not stored: %s", trace_id, exc)


def of_run(conn: sqlite3.Connection, trace_id: str) -> tuple[str, ...] | None:
    """The plugin tools the run's turn was offered, or None when none is stored (and for a stored value that is not a list of names, which is no list)."""
    try:
        row = conn.execute("SELECT offered_plugin_tools FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
        stored = json.loads(row[0]) if row and row[0] else None
    except (sqlite3.Error, ValueError):
        return None
    return tuple(stored) if isinstance(stored, list) and all(isinstance(name, str) for name in stored) else None
