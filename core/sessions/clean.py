"""Start clean: the model's context begins after the owner's last Start clean; the owner still sees every
turn.

`POST /sessions/{id}/start-clean` files a closed owner row (`core.security.standing_grants`) whose `span_id`
carries the `seq` of the newest message then; `history` reads it back. A row because the schema has no column
for it (docs/specs/4-loop.md, "Start clean").
"""

from __future__ import annotations

import sqlite3

from core.types import now_ms

__all__ = ["NONE", "RULE", "SPAN", "span_for", "floor", "since", "carry"]

#: The rule Start clean's audit row is filed under; Today's ask report leaves it out.
RULE = "SESSION:start-clean"
SPAN = "start-clean"
#: `floor` of a conversation that was never started clean: below the first `seq`, which is 0.
NONE = -1


def span_for(conn: sqlite3.Connection, session_id: str) -> str:
    """The `span_id` of the row Start clean files now: `start-clean@<seq of the newest message>`, bare for an empty chat."""
    newest = conn.execute("SELECT MAX(seq) FROM messages WHERE session_id = ?", (session_id,)).fetchone()[0]
    return SPAN if newest is None else f"{SPAN}@{newest}"


def floor(conn: sqlite3.Connection, session_id: str) -> int:
    """The `seq` of the newest message the model no longer sees: -1 when the owner never started this conversation clean, because `seq` begins at 0 and the opening message of a
    chat started clean at once is hidden by a line at 0. A caller keeps the messages whose `seq` is above it."""
    row = conn.execute("SELECT span_id FROM approvals WHERE trace_id = ? AND rule = ? ORDER BY id DESC LIMIT 1",
                       (f"session:{session_id}", RULE)).fetchone()
    _, _, newest = (row[0] if row else "").partition("@")
    return int(newest) if newest.isdigit() else NONE


def since(conn: sqlite3.Connection, session_id: str) -> int:
    """The id of the conversation's newest Start clean row, 0 when it was never started clean: what a chat's kept pages are filed under
    (`core/agent/web/cache.py`), so Start clean, filed by the console, empties the agent's cache for that chat."""
    row = conn.execute("SELECT MAX(id) FROM approvals WHERE trace_id = ? AND rule = ?", (f"session:{session_id}", RULE)).fetchone()
    return int(row[0] or 0)


def carry(conn: sqlite3.Connection, parent_id: str, child_id: str, hidden_seq: int) -> None:
    """File the parent's Start clean line on a fork, at `hidden_seq` (the fork's `seq` of the newest copied
    message the parent hides), so a fork never hands the model turns Start clean removed. Same shape as
    `record_start_clean`."""
    at = now_ms()
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, decided_at, decision, decided_by, decided_via, decided_reason) "
        "VALUES (?, ?, '', '', ?, ?, ?, ?, ?, 'denied', ?, 'revoked', ?)",
        (f"session:{child_id}", f"{SPAN}@{hidden_seq}", RULE, "this fork keeps the line its conversation was started clean at", at, child_id, at,
         f"fork:{parent_id}", "a fork of a conversation started clean begins clean too"))
    conn.commit()
