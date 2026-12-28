"""Closing a run whose process is gone: the write half of `core.views.surfaces.activity`, a read model that must
never take a write lock. Called by the boot sweeps. `STALL_FLOOR_S` lives here, once.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3

from core import runtime
from core.types import now_ms
from core.sessions import store as sessions_mod
from core.agent.loop import replay as replay_mod
from core.agent.loop.progress import abandoned
from core.runs import cancel as cancel_mod
from core.agent.subagents import tasks as subagents_mod

__all__ = ["reap_runs", "reap_orphans", "reap_unstarted", "close_run", "STALL_FLOOR_S", "NEVER_STARTED"]

_log = logging.getLogger(__name__)

# Silent longer than this is stalled (ten minutes, past any slow model call); a larger run cap replaces it.
STALL_FLOOR_S = 600


def _explain_to_the_reader(conn: sqlite3.Connection, trace_id: str, reason: str,
                           status: str = "abandoned") -> str | None:
    """Put the reaper's explanation in the conversation, rewriting a stale pause bubble first (`settle_turn`).

    Returns the session written into, or None (a job has no conversation).
    """

    # A background task's thread row is the door's alone to write.

    if subagents_mod.parent_of(conn, trace_id) is not None:
        return None

    if sessions_mod.settle_turn(conn, trace_id, reason, status):
        row = conn.execute(
            "SELECT session_id FROM messages WHERE trace_id = ? LIMIT 1", (trace_id,)
        ).fetchone()
        return row["session_id"] if row else None

    row = conn.execute("SELECT conversation_id, anchor_message_id FROM runs WHERE trace_id = ?",
                       (trace_id,)).fetchone()
    session_id = row["conversation_id"] if row else None
    if not session_id:
        return None

    # Only if the turn has no answer yet: a contradicting bubble is worse than silence.
    answered = conn.execute(
        "SELECT 1 FROM messages WHERE trace_id = ? AND role = 'assistant' LIMIT 1",
        (trace_id,)).fetchone()
    if answered:
        return None
    with contextlib.suppress(sqlite3.Error):
        # Beside the question it answers (`append_answer`); a folded answer the owner read stays above the reason.
        folded = replay_mod.last_checkpoint(conn, trace_id, "folded")
        said = f"{folded}\n\n{reason}" if isinstance(folded, str) and folded else reason
        sessions_mod.append_answer(conn, session_id, said, trace_id=trace_id, status=status, asked_id=row["anchor_message_id"])
        return session_id
    return None


def close_run(conn: sqlite3.Connection, trace_id: str, reason: str, *, was: str = "running",
              explain: bool = True) -> str | None:
    """Close one run whose process is gone, from status `was`: `cancelled` with a stop on it, else `abandoned`
    with `reason` appended. Returns the status written, or None when the row settled first or the database
    refused (logged per trace, so a sweep never stops).

    A `running` leg also gets its terminal row (`record_crash_terminal`). `explain=False` leaves the thread
    to its writer.
    """
    try:
        # Commit this sweep's earlier closes first: `settle_orphaned_stop` rolls back on error.
        conn.commit()
        stopped = cancel_mod.settle_orphaned_stop(conn, trace_id)
    except sqlite3.Error as exc:
        _log.error("reap.close_run: could not settle the stop on trace %s: %s", trace_id, exc)
        return None
    if stopped:
        # The row's own sentence: a restart's stop (`cancel.BY_RESTART`) says the restart, an owner's says the owner.
        said = None
        with contextlib.suppress(sqlite3.Error):
            said = conn.execute("SELECT output FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
        reason, status = (said["output"] if said and said["output"] else cancel_mod.stopped_underneath_a_dead_process()), cancel_mod.STATUS
    else:
        status = "abandoned"
        try:
            claimed = conn.execute(
                "UPDATE runs SET status = 'abandoned', ended_ts = ?, "
                "output = CASE WHEN output IS NULL OR output = '' THEN ? "
                "             ELSE output || char(10) || char(10) || ? END "
                "WHERE trace_id = ? AND status = ?",
                (now_ms(), reason, reason, trace_id, was))
        except sqlite3.Error as exc:
            _log.error("reap.close_run: could not close trace %s: %s", trace_id, exc)
            return None
        if claimed.rowcount == 0:  # it settled since the SELECT: not ours to explain
            return None
    try:
        if was == "running":
            replay_mod.record_crash_terminal(conn, trace_id)
    except sqlite3.Error as exc:
        _log.error("reap.close_run: could not record the crashed leg's wall clock for trace %s: %s",
                   trace_id, exc)
    try:
        if explain:
            _explain_to_the_reader(conn, trace_id, reason, status)
    except sqlite3.Error as exc:
        _log.error("reap.close_run: could not append the reaper's explanation for trace %s: %s",
                   trace_id, exc)
    try:
        # A MESSAGE THE OWNER SENT A RUN THAT DIED IS NEVER LEFT AS "SENT": nothing will read it, so the thread says it was not delivered.
        sessions_mod.strand_steers(conn, trace_id)
    except sqlite3.Error as exc:
        _log.error("reap.close_run: could not mark what was sent to trace %s as not delivered: %s", trace_id, exc)
    conn.commit()
    return status


def reap_runs(conn: sqlite3.Connection, *, floor_s: int = STALL_FLOOR_S) -> list[str]:
    """Close runs whose process is gone; never from the activity read path, which would take a write lock.

    `abandoned`, not `failed`: only silence is known (a stop request gives `cancelled`). A queued foreground
    run is judged only with nothing running in its conversation, since it may be waiting its turn.
    """

    now = now_ms()
    rows = conn.execute(
        "SELECT trace_id, status, conversation_id, started_ts, cap_max_wall_s, "
        "       (SELECT MAX(ts) FROM events e WHERE e.trace_id = r.trace_id) AS last_event "
        "FROM runs r WHERE status = 'running' "
        "   OR (status = 'queued' AND parent_trace_id IS NULL) ORDER BY status = 'queued'"
    ).fetchall()

    reaped = []
    for row in rows:
        limit_ms = int(max(float(row["cap_max_wall_s"] or 0), floor_s) * 1000)
        heartbeat = int(row["last_event"] or row["started_ts"])
        if (now - heartbeat) <= limit_ms:
            continue
        if row["status"] == "queued" and row["conversation_id"] and conn.execute(
                "SELECT 1 FROM runs WHERE conversation_id = ? AND status = 'running' LIMIT 1",
                (row["conversation_id"],)).fetchone():
            continue
        reason = ("This stopped reporting and was never closed, so it was closed here and did not finish. "
                  "What it had already done is in the event log.")
        if close_run(conn, row["trace_id"], reason, was=row["status"]):
            reaped.append(row["trace_id"])
    return reaped


#: What a turn says that was still waiting for its conversation when the room restarted: it never began, so it never did anything.
NEVER_STARTED = ("This turn was waiting to start when the assistant restarted, so it never ran. "
                 "Ask again and it will start fresh.")


def reap_unstarted(conn: sqlite3.Connection, *, explain: bool = True) -> list[str]:
    """The room's boot: close foreground turns a previous room held `queued` with nothing running ahead.

    They have no operations row to judge by; a stop on one gives `cancelled`. `explain=False` as in `reap_orphans`."""
    rows = conn.execute(
        "SELECT trace_id FROM runs r WHERE status = 'queued' AND parent_trace_id IS NULL AND started_ts < ? "
        "AND NOT EXISTS (SELECT 1 FROM runs f WHERE f.conversation_id = r.conversation_id AND f.status = 'running')",
        (runtime.process_started_ms(),)).fetchall()
    return [row["trace_id"] for row in rows
            if close_run(conn, row["trace_id"], NEVER_STARTED, was="queued", explain=explain)]


def reap_orphans(conn: sqlite3.Connection, *, subagents_only: bool = False, explain: bool = True) -> list[str]:
    """Close runs whose owning process is gone, on evidence (`progress.abandoned` on its `operations` row), not a timer.

    Only runs with such a row; the scheduler has its own recovery. `subagents_only` covers background tasks,
    queued ones judged by their parent's operation; the room's boot sweep uses it with `explain=False`.
    """

    if subagents_only:
        rows = conn.execute(
            "SELECT r.trace_id AS trace_id, r.status AS status, o.pid AS pid, "
            "       o.writer AS writer, o.started_ms AS started_ms FROM runs r "
            "JOIN operations o ON o.trace_id = r.trace_id "
            "WHERE r.parent_trace_id IS NOT NULL AND r.status IN ('queued', 'running') "
            "AND o.pid IS NOT NULL "
            "UNION ALL "
            "SELECT r.trace_id, r.status, o.pid, o.writer, o.started_ms FROM runs r "
            "JOIN operations o ON o.trace_id = r.parent_trace_id "
            "WHERE r.parent_trace_id IS NOT NULL AND r.status = 'queued' "
            "AND o.pid IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM operations own WHERE own.trace_id = r.trace_id)"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT r.trace_id AS trace_id, r.status AS status, o.pid AS pid, "
            "       o.writer AS writer, o.started_ms AS started_ms FROM runs r "
            "JOIN operations o ON o.trace_id = r.trace_id "
            "WHERE r.status = 'running' AND o.pid IS NOT NULL"
        ).fetchall()

    reaped = []
    for row in rows:
        if row["trace_id"] in reaped:
            continue
        why = abandoned(dict(row))
        if why is None:
            continue
        # What the owner reads in their chat: plain. The evidence (`why`: a process id, a previous start) is the log's.
        _log.info("reap.reap_orphans: closing trace %s: %s", row["trace_id"], why)
        reason = ("The assistant restarted or stopped while this was running, so it did not finish. "
                  "What it had already done is in the event log.")
        if close_run(conn, row["trace_id"], reason, was=row["status"], explain=explain):
            reaped.append(row["trace_id"])
    return reaped
