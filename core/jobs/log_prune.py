"""Log retention: runs and their traces older than the days the owner chose are deleted, and nothing else.

Goes, for a settled run that ended before the cutoff: its `runs` row, its trace (`checkpoints`, `thinking`,
`tool_inputs`, `tool_outputs`, `compaction_records`, `call_text`, `memory_source_reads`), its `operations`
row and its `job_runs`. Stays: every call's cost and count in `events` (Usage's total; only `input_summary`
is emptied), decided approvals, and the audit chain, which is the sentinel's files and out of reach here.

A run not over (`core.runs.cancel`'s statuses, incl. `needs_approval` and `needs_spec`) is never pruned,
however old. Days are `retention.logs_days`, never below the floor; an unreadable lever prunes nothing.
"""

from __future__ import annotations

import sqlite3

from core.runs import cancel as cancel_mod
from core.settings import retention
from core.types import now_ms

__all__ = ["run"]

_MS_PER_DAY = 86_400_000
#: Tables keyed by `trace_id` that hold only the trace of a run.
_TRACE_TABLES = ("checkpoints", "thinking", "tool_inputs", "tool_outputs", "compaction_records", "call_text", "memory_source_reads", "operations")
#: A run in one of these is not over, whatever its age: the stop's own two lists, so a new state is kept
#: from the day it exists.
_LIVE = (*cancel_mod.UNSETTLED, *cancel_mod.PARKED)


def _old_runs(conn: sqlite3.Connection, cutoff: int) -> list[str]:
    marks = ",".join("?" * len(_LIVE))
    rows = conn.execute(
        f"SELECT r.trace_id FROM runs r WHERE COALESCE(r.ended_ts, r.started_ts) < ? AND r.status NOT IN ({marks}) "
        "AND NOT EXISTS (SELECT 1 FROM approvals a WHERE a.trace_id = r.trace_id AND a.decided_at IS NULL)",
        (cutoff, *_LIVE)).fetchall()
    return [r[0] for r in rows]


def run(conn: sqlite3.Connection, *, now: int | None = None) -> str:
    """Delete the runs past the window and return the run's one sentence."""
    at = now_ms() if now is None else now
    days = retention.log_days_strict(conn)
    traces = _old_runs(conn, at - days * _MS_PER_DAY)
    live = ",".join("?" * len(_LIVE))
    with conn:
        for chunk in (traces[i:i + 500] for i in range(0, len(traces), 500)):
            marks = ",".join("?" * len(chunk))
            for table in _TRACE_TABLES:
                conn.execute(f"DELETE FROM {table} WHERE trace_id IN ({marks})", chunk)
            conn.execute(f"UPDATE events SET input_summary = NULL WHERE trace_id IN ({marks})", chunk)
            conn.execute(f"DELETE FROM job_runs WHERE trace_id IN ({marks}) AND status NOT IN ({live})", [*chunk, *_LIVE])
            conn.execute(f"DELETE FROM runs WHERE trace_id IN ({marks})", chunk)
    return f"deleted {len(traces)} run(s) and their traces older than {days} days; the audit chain is kept"
