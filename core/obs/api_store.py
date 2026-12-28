"""Stores the page's error reports (`client_errors`) and prunes in the same transaction; the caller commits."""

from __future__ import annotations

import sqlite3

__all__ = ["store_client_error"]

_DAY_MS = 86_400_000
_COLUMNS = ("kind", "message", "stack", "where_at", "component_stack", "url", "user_agent")


def store_client_error(conn: sqlite3.Connection, fields: dict, *, at: int, uptime_ms: int | None, build_hash: str,
                       rows_max: int, days_max: int) -> int:
    """Insert one report and delete the rows older than `days_max` and all but the newest `rows_max`;
    returns how many were deleted."""
    conn.execute(
        "INSERT INTO client_errors (ts, kind, message, stack, where_at, component_stack, "
        "url, user_agent, uptime_ms, build_hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (at, *(fields[c] for c in _COLUMNS), uptime_ms, build_hash))
    # TWO SEEKS, NOT A SCAN (rows carry kilobyte stacks): a range on `idx_client_errors_ts`, and `id
    # <= MAX(id) - rows_max`, which a gap in the AUTOINCREMENT ids can only make keep fewer.
    aged = conn.execute("DELETE FROM client_errors WHERE ts < ?", (at - days_max * _DAY_MS,)).rowcount
    over = conn.execute("DELETE FROM client_errors WHERE id <= "
                        "(SELECT MAX(id) FROM client_errors) - ?", (rows_max,)).rowcount
    return aged + over
