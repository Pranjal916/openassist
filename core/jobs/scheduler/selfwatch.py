"""The clock's own watchdog: the scheduler exits when its loop stops coming round, and the console that
spawned it puts it back (`core.cli.childprocs`, not compose's `restart:`).

The loop beats (`liveness.beat`) before each tick, after each occurrence, between attempts and before each
recovered row, never inside an attempt. So staleness here is not the Automation screen's 90 s; it is
longer than the longest occurrence may take (`wedged_after_s`: a job's attempts at its wall-clock cap,
`Caps()`' 600 s unless its row sets one, or `job.HANDLER_JOB_CAPABILITY_TTL_S` for a handler, plus the
queue's slack).
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterable

from core.db import migrate as migrations
from core.jobs.scheduler import liveness, queue
from core.jobs.scheduler.job import HANDLER_JOB_CAPABILITY_TTL_S, Job
from core.jobs.scheduler.schedule import load_jobs
from core.types import Caps, now_ms
from core.util import watchdog

__all__ = ["ClockWedgedError", "check_beat", "start", "wedged_after_s"]


class ClockWedgedError(RuntimeError):
    """The loop has not beaten for longer than its threshold: what the watchdog's check raises, and nothing else it can raise is."""


def wedged_after_s(jobs: Iterable[Job]) -> float:
    """How long the loop may go without a beat: the longest occurrence any of `jobs` may take
    (`queue.budget_s`), never less than one handler run (steps between jobs are handlers too). Longer than
    `childprocs.HEALTHY_AFTER_S`, so a clock ended here does not use up its respawns."""
    floor = queue.budget_s(max(Caps().max_wall_clock_s, HANDLER_JOB_CAPABILITY_TTL_S), 1)
    return max([floor, *(queue.budget_s(job.attempt_s(), job.max_attempts) for job in jobs)])


def check_beat(conn: sqlite3.Connection, *, now: int, since_ms: int, after_s: float) -> None:
    """Raises `ClockWedgedError` when the loop has not beaten for `after_s`. A beat older than this process is the last one's, so `since_ms`, its own start, stands in for it."""
    last = max(liveness.last_beat(conn) or 0, since_ms)
    if (now - last) / 1000 > after_s:
        raise ClockWedgedError(f"the clock has not come round for {(now - last) // 1000} s")


def start() -> None:
    since_ms = now_ms()
    allowed = wedged_after_s([])

    def check() -> None:
        nonlocal allowed
        # Read at each check, since the owner can write a task with more attempts while the clock runs. A schedule that cannot be read is the tick's to say: the last answer stands.
        with contextlib.suppress(Exception):
            allowed = wedged_after_s(load_jobs())
        with contextlib.closing(migrations.connect()) as conn:
            check_beat(conn, now=now_ms(), since_ms=since_ms, after_s=allowed)

    watchdog.start("scheduler", check)
