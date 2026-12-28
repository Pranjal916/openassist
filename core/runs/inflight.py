"""What a conversation is doing right now: one of four things, or at rest.

`local` and `cloud` are where the turn's calls ran, as each recorded it (`events.on_machine`,
`core/util/stayed.py`), never the adapter's name; `running` is a turn no call has placed yet; `paused` is a
run stopped to ask the owner. A pause is over when the same trace produced a settled assistant row after it
(as `Chat.tsx`'s `superseded` computes). A background task is never what a conversation is doing: both halves
read parents only (`parent_trace_id IS NULL`, `kind IS NULL`). One-way seam: a connection and ids in, a dict
out.
"""

from __future__ import annotations

import sqlite3

from core.runs import inbox as inbox_mod
from core.util import stayed

__all__ = ["PAUSED_STATUSES", "live_by_session", "live_run"]

#: The statuses that mean a turn stopped to ask rather than finishing: a set, so no pause falls through.
PAUSED_STATUSES = ("needs_approval", "needs_spec", "needs_key", "needs_you")


def _lane(counts) -> str:
    """The word for a running turn: `local` or `cloud` once its calls say (`core/util/stayed.py`: what each recorded, never the adapter's name), `running` until then."""
    where = stayed.stayed(counts)
    return "running" if where is None else "local" if where else "cloud"


def live_by_session(conn: sqlite3.Connection, ids: list[str]) -> dict[str, str]:
    """`{session_id: "local" | "cloud" | "running" | "paused"}` for the conversations that are one; absent is
    at rest.

    Two indexed queries for the whole page (`idx_runs_conversation`, `idx_messages_trace`). Running beats
    paused when both are true: a row wears one state, and the conversation moved past the pause.
    """
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out: dict[str, str] = {}

    # The pause first, so a running run overwrites it below: the precedence is the write order.
    holds = ",".join("?" * len(PAUSED_STATUSES))
    for row in conn.execute(
            f"SELECT DISTINCT p.session_id FROM messages p "
            f"WHERE p.session_id IN ({marks}) AND p.role = 'assistant' "
            f"  AND p.status IN ({holds}) AND p.kind IS NULL "
            f"  AND NOT EXISTS (SELECT 1 FROM messages later "
            f"                  WHERE later.trace_id = p.trace_id "
            f"                    AND later.role = 'assistant' AND later.id > p.id "
            f"                    AND (later.status IS NULL "
            f"                         OR later.status NOT IN ({holds})))",
            [*ids, *PAUSED_STATUSES, *PAUSED_STATUSES]).fetchall():
        out[row["session_id"]] = "paused"

    # `status = 'running'`, not `ended_ts IS NULL`: a killed run keeps a null end until `reap_runs` writes
    # `abandoned`.
    for row in conn.execute(
            f"SELECT r.conversation_id, {stayed.COLUMNS} FROM runs r "
            f"LEFT JOIN events e ON e.trace_id = r.trace_id "
            f"WHERE r.conversation_id IN ({marks}) AND r.status = 'running' "
            f"AND r.parent_trace_id IS NULL GROUP BY r.trace_id", ids).fetchall():
        out[row["conversation_id"]] = _lane(row)
    return out


def live_run(conn: sqlite3.Connection, session_id: str) -> dict | None:
    """What this conversation is doing, and which run is doing it; `None` at rest.

    A sibling of `live_by_session` for the detail screen, which needs the trace id to find the stream from a
    second tab or a reopened app. Running beats paused, as there (stated in the return order), and it reads
    `status = 'running'`, not `ended_ts IS NULL`, as there.
    """
    row = conn.execute(
        f"SELECT r.trace_id, r.anchor_message_id, {stayed.COLUMNS} FROM runs r LEFT JOIN events e ON e.trace_id = r.trace_id "
        "WHERE r.conversation_id = ? AND r.status = 'running' AND r.parent_trace_id IS NULL "
        "GROUP BY r.trace_id ORDER BY r.started_ts DESC LIMIT 1", (session_id,)).fetchone()
    if row is not None:
        # `pending`: what the owner sent it unread, so every tab draws the same count. `asked_id`: the run's
        # question, by which a tab whose request never answered finds its run.
        return {"state": _lane(row), "trace_id": row["trace_id"], "pending": inbox_mod.count(conn, row["trace_id"]), "asked_id": row["anchor_message_id"]}

    holds = ",".join("?" * len(PAUSED_STATUSES))
    paused = conn.execute(
        f"SELECT p.trace_id, p.status, (SELECT r.anchor_message_id FROM runs r WHERE r.trace_id = p.trace_id) AS asked_id FROM messages p "
        f"WHERE p.session_id = ? AND p.status IN ({holds}) AND p.kind IS NULL "
        # The same settled-assistant condition as `live_by_session`: a tool row does not clear a pause.
        f"  AND NOT EXISTS (SELECT 1 FROM messages later "
        f"                  WHERE later.trace_id = p.trace_id "
        f"                    AND later.role = 'assistant' AND later.id > p.id "
        f"                    AND (later.status IS NULL "
        f"                         OR later.status NOT IN ({holds}))) "
        f"ORDER BY p.seq DESC LIMIT 1",
        (session_id, *PAUSED_STATUSES, *PAUSED_STATUSES)).fetchone()
    if paused is not None:
        # Which pause (`PAUSED_STATUSES`): an approval, a plan, a key or an ask send the owner to different
        # places. The raw word goes out; the screen owns the wording, as with `run_state`.
        return {"state": "paused", "trace_id": paused["trace_id"],
                "why": str(paused["status"] or ""), "asked_id": paused["asked_id"]}
    return None
