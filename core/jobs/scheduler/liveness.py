"""Is anything actually going to fire?

One function, two readers: the Automation screen and the health pill both read `state()`, so they cannot
contradict each other. It is derived from two facts: **wanted** is configuration ("off on purpose" is not
"should be running and isn't"); **observed** is the pulse row the daemon writes at the top of every tick.
Staleness is three of the daemon's recorded ticks, with a floor.
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any

from core import runtime
from core.types import now_ms
from core import profile as profile_mod
from core.util import redact

__all__ = ["state", "beat", "last_anchor", "last_beat", "record_tick", "ticks", "MIN_STALE_MS", "TICK_ERROR_CHARS"]

#: A floor under the derived threshold, so one slow disk write on a fast tick is not a dead daemon.
MIN_STALE_MS = 90_000

#: How much of a failed tick's sentence the pulse row keeps: enough for the policy key a refusal names, not a traceback.
TICK_ERROR_CHARS = 300

#: The assumed cadence when the daemon never recorded one. Must equal `daemon.DEFAULT_TICK_S`; not
#: imported, because the API reads this module and must not pull in the scheduler's asyncio imports.
_ASSUMED_TICK_S = 20.0


def last_beat(conn: sqlite3.Connection) -> int | None:
    """When the loop last went round, or None if it never has. Its own reader for the scheduler's catch-up."""
    row = conn.execute("SELECT beat_ms FROM scheduler_pulse WHERE id = 1").fetchone()
    return int(row[0]) if row and row[0] is not None else None


def last_anchor(conn: sqlite3.Connection) -> int | None:
    """When the loop last came round (`beat(anchor=True)`), or None: what a restart measures lateness from.

    A beat from inside a tick moves `last_beat` and leaves this. A row written before the column reads
    as its beat.
    """
    row = conn.execute("SELECT COALESCE(anchor_ms, beat_ms) FROM scheduler_pulse WHERE id = 1").fetchone()
    return int(row[0]) if row and row[0] is not None else None


def beat(conn: sqlite3.Connection, *, jobs: int | None = None, tick_s: float | None = None,
         started_ms: int | None = None, anchor: bool = True) -> int | None:
    """Record that the loop went round, and hand back the pulse this one replaced.

    Swallows nothing: a pulse that fails to write fails loudly in the daemon's log.

    The return value is the wake anchor: the pulse is written BEFORE the tick (so a hanging tick shows as
    stale), which overwrites the only record of when the loop was last alive; returning it keeps it.

    `started_ms` is written on every beat and defaults to this process's start, not now.
    `anchor=False` is a beat from inside a tick: it moves `beat_ms` and keeps `anchor_ms` (`last_anchor`).
    """
    previous = last_beat(conn)
    now = now_ms()
    conn.execute(
        "INSERT INTO scheduler_pulse (id, beat_ms, pid, tick_s, jobs, started_ms, anchor_ms) "
        "VALUES (1, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET beat_ms=excluded.beat_ms, pid=excluded.pid, "
        "tick_s=excluded.tick_s, jobs=excluded.jobs, "
        "anchor_ms=CASE WHEN ? THEN excluded.anchor_ms ELSE COALESCE(scheduler_pulse.anchor_ms, scheduler_pulse.beat_ms) END, "
        # `started_ms` describes the process and only the caller knows it, so the beat always takes it: in a
        # container the daemon is pid 1 on every restart, so matching on pid would keep a stale start.
        "started_ms=excluded.started_ms",
        (now, os.getpid(), tick_s, jobs,
         started_ms if started_ms is not None else runtime.process_started_ms(), now, anchor),
    )
    conn.commit()
    return previous


def record_tick(conn: sqlite3.Connection, error: str | None) -> None:
    """Record how the tick that just ended went, in the pulse row `beat` keeps.

    A failure keeps its sentence (redacted and bounded) and adds one to the run of failures; a good tick
    clears both and stamps `ok_ms`.
    """
    if error is None:
        conn.execute("UPDATE scheduler_pulse SET tick_error = NULL, failed_ticks = 0, ok_ms = ? WHERE id = 1",
                     (now_ms(),))
    else:
        conn.execute("UPDATE scheduler_pulse SET tick_error = ?, failed_ticks = failed_ticks + 1 WHERE id = 1",
                     (redact.own(error)[:TICK_ERROR_CHARS],))
    conn.commit()


def ticks(conn: sqlite3.Connection) -> dict[str, Any] | None:
    """`{failed_ticks, tick_error, last_ok_ms}` as the clock last recorded them, or None on a database
    behind migration 140 or 028, which has nothing to say yet."""
    try:
        row = conn.execute("SELECT failed_ticks, tick_error, ok_ms FROM scheduler_pulse WHERE id = 1").fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return {"failed_ticks": 0, "tick_error": None, "last_ok_ms": None}
    return {"failed_ticks": int(row["failed_ticks"] or 0), "tick_error": row["tick_error"],
            "last_ok_ms": int(row["ok_ms"]) if row["ok_ms"] is not None else None}


def _wanted() -> bool | None:
    """Does this instance's profile want a scheduler at all? None if it cannot be read."""
    try:

        return bool(getattr(profile_mod.active(), "scheduler_enabled", False))
    except Exception:
        return None


def state(conn: sqlite3.Connection, *, now: int | None = None) -> dict[str, Any]:
    """The one verdict. Safe to call from a read-only web request."""
    now = now_ms() if now is None else now
    wanted = _wanted()

    row = None
    try:
        row = conn.execute(
            "SELECT beat_ms, pid, tick_s, jobs, started_ms FROM scheduler_pulse WHERE id = 1"
        ).fetchone()
    except sqlite3.Error:
        # A database that predates migration 028: unknown, a third answer, neither dead nor alive.
        return {"enabled": wanted, "alive": None, "beat_ms": None, "age_ms": None,
                "pid": None, "detail": "this database has no scheduler pulse table yet"}

    beat_ms = int(row["beat_ms"]) if row is not None else None
    age_ms = None if beat_ms is None else max(0, now - beat_ms)
    tick_s = float(row["tick_s"]) if row is not None and row["tick_s"] else _ASSUMED_TICK_S
    stale_after_ms = max(MIN_STALE_MS, int(tick_s * 3 * 1000))

    started_ms = int(row["started_ms"]) if row is not None and row["started_ms"] else None
    # Derived here so readers cannot disagree. Clamped at zero: a start later than the beat is incoherent.
    uptime_ms = (None if started_ms is None or beat_ms is None
                 else max(0, beat_ms - started_ms))

    out: dict[str, Any] = {
        # How the ticks are going (`ticks`): a clock can be alive and stalled, and the pulse alone cannot say.
        **(ticks(conn) or {}),
        "enabled": wanted,
        "beat_ms": beat_ms,
        "age_ms": age_ms,
        "stale_after_ms": stale_after_ms,
        "pid": int(row["pid"]) if row is not None and row["pid"] else None,
        "jobs": int(row["jobs"]) if row is not None and row["jobs"] is not None else None,
        "started_ms": started_ms,
        "uptime_ms": uptime_ms,
    }

    if wanted is False:
    # Nothing will fire and nothing is meant to: `alive` is False and the detail says which.
        out.update(alive=False, by_design=True,
                   detail="the scheduler is off on this instance, so nothing will fire")
        return out
    if beat_ms is None:
        out.update(alive=False, by_design=False,
                   detail="the scheduler has never checked in")
        return out
    if age_ms is not None and age_ms > stale_after_ms:
        out.update(alive=False, by_design=False,
                   detail=f"the scheduler last checked in {age_ms // 1000}s ago")
        return out
    out.update(alive=True, by_design=False,
               detail=f"the scheduler checked in {(age_ms or 0) // 1000}s ago")
    return out
