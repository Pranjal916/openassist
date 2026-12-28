"""A reminder: a task that runs no agent (docs/specs/4-loop.md, "Standing tasks and reminders";
`Job.kind == "reminder"`).

When due, the clock delivers its words as they stand: one finished run whose output is those words, which
Today draws. No model, no capability, no sentinel call, no spend, so it files no card and is born on.
"""

from __future__ import annotations

import sqlite3

from core.db.events import SqliteEventSink
from core.jobs.scheduler.job import Job
from core.types import Caps, new_id, now_ms

__all__ = ["SOURCE", "TIER", "ADAPTER", "deliver"]

#: What a reminder's run row says about itself, so a reader can tell it from an agent's: it came from the clock, on no tier, through no adapter.
SOURCE, TIER, ADAPTER = "reminder", "none", "reminder"


def deliver(conn: sqlite3.Connection, job: Job) -> str:
    """Write the one run a due reminder is and answer its trace. The run is finished `ok` with the reminder's words as its output."""
    trace_id = new_id()
    stamp = now_ms()
    sink = SqliteEventSink(conn)
    sink.start_run(trace_id, job.task, job.ns or "maintenance", TIER, ADAPTER, Caps(), stamp, source=SOURCE)
    with conn:
        conn.execute("UPDATE runs SET job = ? WHERE trace_id = ?", (job.name, trace_id))
    sink.finish_run(trace_id, "ok", stamp, job.task)
    return trace_id
