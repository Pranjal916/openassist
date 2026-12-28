"""The questions nobody answered and no run row was ever made for.

The reapers start from running runs, so a conversation ending on the owner's message with no run behind
it is never drained. This answers it with the one true thing: no run was recorded. It does not claim the
work failed.
"""

from __future__ import annotations

import contextlib
import sqlite3

from core.security import rails
from core.sessions import store as sessions_mod
from core.types import now_ms

__all__ = ["explain_unanswered", "FLOOR_MS"]

#: How long a question waits before it counts as abandoned; telling the owner a live question failed is worse than late.
FLOOR_MS = 60 * 60 * 1000

#: The window in which the door's boot writes the answer of a turn that ended without one (`agent.catch_up_window_ms`).
_CATCH_UP_MS = rails.agent_required_positive_int("catch_up_window_ms")

#: Said in the conversation, naming which failure this was.
REASON = ("This question was never answered. No run was recorded for it, so there is nothing "
          "to show for what happened — ask again and it will start fresh.")


def explain_unanswered(conn: sqlite3.Connection, *, floor_ms: int = FLOOR_MS) -> list[str]:
    """Answer the questions no run was recorded for; returns the sessions written.

    Called only from writer entry points (serve's start sweep, the memory service), never a read path.
    """
    # `kind IS NULL`: a task's report after a question does not answer it.
    cutoff = now_ms() - floor_ms
    rows = conn.execute(
        """
        SELECT m.id, m.session_id, m.trace_id, m.created_ms FROM messages m
          JOIN (SELECT session_id, MAX(seq) AS last FROM messages
                 WHERE kind IS NULL GROUP BY session_id) t
            ON t.session_id = m.session_id AND t.last = m.seq
         WHERE m.role = 'user' AND m.created_ms < ?
        """, (cutoff,)).fetchall()

    explained = []
    for row in rows:
        # A question with a run (`runs.anchor_message_id`) is the reapers' or the boot's to answer,
        # unless older than the window; then this sentence is still true.
        if conn.execute("SELECT 1 FROM runs WHERE anchor_message_id = ? AND (status IN ('queued', 'running') "
                        "OR COALESCE(ended_ts, started_ts) >= ?) LIMIT 1",
                        (row["id"], now_ms() - _CATCH_UP_MS)).fetchone():
            continue
        # A run in flight is pending, not unanswered. Checked per row so trace-less rows are not dropped by a join.
        if row["trace_id"]:
            live = conn.execute(
                "SELECT 1 FROM runs WHERE trace_id = ? AND status = 'running' LIMIT 1",
                (row["trace_id"],)).fetchone()
            if live:
                continue
        with contextlib.suppress(sqlite3.Error):
            sessions_mod.append(conn, row["session_id"], "assistant", REASON,
                                trace_id=row["trace_id"], status="abandoned")
            explained.append(row["session_id"])
    if explained:
        conn.commit()
    return explained
