"""The daily prune of kept prompt and response text, plus old runs (`core.jobs.log_prune`) and the note-write
trail an undo reads (`MemoryService.prune_write_trail`, 90 days): one job, one entry, one principal.

Empties the text of every call older than `retention.days` (clamped by the policy ceiling; an unreadable
lever fails the job and deletes nothing) and touches nothing else. A pruned call keeps its row, marked
(`core/db/call_text.py`). No model is asked and nothing is sent.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from core.db import call_text
from core.jobs import log_prune
from core.memory.factory import service as memory_service
from core.settings import retention
from core.types import now_ms

__all__ = ["JOB", "run"]

JOB = "call-text-prune"
_MS_PER_DAY = 86_400_000


def run(conn: sqlite3.Connection, *, now: int | None = None) -> str:
    """Empty the text past the window, then delete the runs past the log window (`core.jobs.log_prune`) and the note-write history past its own
    (`write_prune`), and return the run's one sentence."""
    at = now_ms() if now is None else now
    days = retention.days_strict(conn)
    # Off keeps no window at all: anything made up to now is past it.
    cutoff = at - days * _MS_PER_DAY if days else at + 1
    emptied = call_text.prune(conn, cutoff, now_ms=at)
    kept = f"keeping {days} days" if days else "retention is off"
    trail = memory_service(conn).prune_write_trail(now=datetime.fromtimestamp(at / 1000, timezone.utc))
    return (f"emptied the text of {emptied} model call(s), {kept}; {log_prune.run(conn, now=at)}; "
            f"removed {trail['days']} day(s) and {trail['diffs']} diff(s) of note-write history past its window")
