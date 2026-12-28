"""The audit-chain check's one row: the only writer (`record`) and the only reader (`state`).

A leaf importing nothing of `core`, so `GET /api/v1/health` reads `state()` without pulling in the job.
"""

from __future__ import annotations

import json
import sqlite3

__all__ = ["record", "state"]


def state(conn: sqlite3.Connection) -> dict | None:
    """`{checked_ms, breaks, alert}` for the last check, or None when there has been none."""
    try:
        row = conn.execute(
            "SELECT checked_ms, breaks, alert FROM verify_chain_state WHERE id = 1").fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    return {"checked_ms": int(row[0]), "breaks": json.loads(row[1]), "alert": row[2]}


def record(conn: sqlite3.Connection, checked_ms: int, breaks: list[str], alert: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO verify_chain_state (id, checked_ms, breaks, alert) VALUES (1, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET checked_ms=excluded.checked_ms, "
            "breaks=excluded.breaks, alert=excluded.alert",
            (checked_ms, json.dumps(breaks), alert))
