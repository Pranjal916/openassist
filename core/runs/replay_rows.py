"""One checkpoint, read back: what a run's last `messages` or `pending_approval` entry held.

Split from `core.agent.loop.replay` so `core.security.approvals`, below the loop, can read it; resume planning
stays there.
"""

from __future__ import annotations

import json
import sqlite3

__all__ = ["last_checkpoint"]


def last_checkpoint(conn: sqlite3.Connection, trace_id: str, kind: str) -> dict | list | None:
    row = conn.execute(
        "SELECT payload FROM checkpoints WHERE trace_id = ? AND kind = ? ORDER BY seq DESC LIMIT 1",
        (trace_id, kind),
    ).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row[0])
    except json.JSONDecodeError:
        return None
