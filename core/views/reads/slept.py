"""What the night made: the window "While you slept" covers on Today, and the task runs the clock made inside it.

THE NIGHT IS THE OWNER'S LOCAL 22:00 TO 07:00, the most recent one that has begun: a read at 03:00 is in the night that began the evening before, a read at 15:00 is after it. The window is
the owner's wall clock (the caller names the zone), so it is the same hours on both sides of a change of time. `NIGHT_FROM` and `NIGHT_TO` are the one place the hours are written.

A RUN BELONGS TO THE NIGHT BY THE TIME THE CLOCK SET FOR IT (`scheduled_for`, exact), not by when it ended: a brief set for 07:00 ends after 07:00 and is still the night's.

A RUN THE OWNER STARTED BY HAND IS NOT THE NIGHT'S. Run now and an approved task card queue an occurrence and the clock sweeps it; only an occurrence the clock took by itself has a claim in
the console's ledger (`core.security.jobledger`), and the claim names the `job_runs` row the clock made for it. The card takes that row and no other for the same job and time: the agent can write
`job_runs`, and a row it adds, with no claim or beside the clock's, is not the clock's. A claim made before rows were named has none, and its occurrence reads as the newest row for it.
A ledger that cannot be read says nothing of who started a run, and the night is shown rather than hidden. The ledger is read once per call.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from core.security import jobledger

__all__ = ["NIGHT_FROM", "NIGHT_TO", "UNSEEN_FLOOR_MS", "night", "runs", "unseen"]

#: The hours of the night, on the owner's wall clock: it begins at `NIGHT_FROM` and ends at `NIGHT_TO` the next morning.
NIGHT_FROM = time(22)
NIGHT_TO = time(7)


def _ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def night(zone: ZoneInfo, now: int) -> tuple[int, int]:
    """`(from, to)` in epoch ms of the most recent night that has begun at `now`, on `zone`'s wall clock."""
    local = datetime.fromtimestamp(now / 1000, tz=zone)
    evening = datetime.combine(local.date(), NIGHT_FROM, tzinfo=zone)
    if local < evening:
        evening = datetime.combine(local.date() - timedelta(days=1), NIGHT_FROM, tzinfo=zone)
    morning = datetime.combine(evening.date() + timedelta(days=1), NIGHT_TO, tzinfo=zone)
    return _ms(evening), _ms(morning)


def runs(conn: sqlite3.Connection, begin: int, end: int) -> list[dict]:
    """The newest run of each task that the clock made inside `[begin, end]`, as `{job, trace_id, scheduled_for, status}`, newest first. A run with no trace has nothing to open and is left out."""
    ledger = jobledger.read_claims()
    found: dict[str, dict] = {}
    for row in conn.execute("SELECT id, job, scheduled_for, status, trace_id FROM job_runs WHERE scheduled_for BETWEEN ? AND ? AND trace_id IS NOT NULL AND trace_id != '' "
                            "ORDER BY scheduled_for DESC, id DESC", (begin, end)):
        job, when = str(row["job"]), int(row["scheduled_for"])
        if job in found or (ledger is not None and not _clocks(ledger, job, when, int(row["id"]))):
            continue
        found[job] = {"job": job, "trace_id": str(row["trace_id"]), "scheduled_for": when, "status": str(row["status"] or "")}
    return sorted(found.values(), key=lambda r: -r["scheduled_for"])


#: How far back the unseen runs reach at most: the ledger keeps a spent press and a claim this long (`jobledger.KEEP_MS`), so an older row could not be vouched for.
UNSEEN_FLOOR_MS = jobledger.KEEP_MS

#: The statuses of a run that has not ended: every other status with a trace is a result, as the night's read takes it (`runs` filters on none), so a run whose every
#: tool failed (`unfinished`), one `blocked`, and any status written later are shown. A list of the ended ones left `unfinished` out.
_GOING = ("queued", "running")


def _overnight(zone: ZoneInfo, when: int) -> bool:
    """Whether the clock set this run inside a night, 22:00 to 07:00 on the owner's wall (07:00 itself is the night's, as `runs` reads it)."""
    local = datetime.fromtimestamp(when / 1000, tz=zone).time()
    return local >= NIGHT_FROM or local <= NIGHT_TO


def unseen(conn: sqlite3.Connection, zone: ZoneInfo, since: int, now: int) -> list[dict]:
    """THE TASK RUNS THE OWNER HAS NOT SEEN ON TODAY: the newest run of each task that ended in `[since, now]`, whoever started it, newest first, as
    `{job, trace_id, scheduled_for, finished_ts, status, overnight, more}`. A daytime run and a Run now are results too (Today showed only the night's).
    `more` counts the task's other vouched runs in the window, so a backlog's earlier failure is never replaced in silence by a later ok.

    A ROW IS SHOWN ONLY WHEN THE CONSOLE'S LEDGER VOUCHES FOR IT, as the night's are: the clock's claim names it, or a spent press does (a Run now, an approved
    task card). A row the agent wrote has neither. A ledger that cannot be read hides nothing, as `runs` does. `overnight` is true for a run the clock made in a night:
    the page says "While you slept" only when every run it shows is one. `since` is clamped to `UNSEEN_FLOOR_MS` back."""
    since = max(int(since), now - UNSEEN_FLOOR_MS)
    ledger = jobledger.read_claims()
    found: dict[str, dict] = {}
    for row in conn.execute(f"SELECT id, job, scheduled_for, finished_ts, status, trace_id FROM job_runs WHERE finished_ts BETWEEN ? AND ? "
                            f"AND trace_id IS NOT NULL AND trace_id != '' AND status NOT IN ({','.join('?' * len(_GOING))}) "
                            "ORDER BY finished_ts DESC, id DESC", (since, now, *_GOING)):
        job, when, rid = str(row["job"]), int(row["scheduled_for"]), int(row["id"])
        clock = ledger is None or _clocks(ledger, job, when, rid)
        if not clock and ledger is not None and ledger.spent_run(job, when) != rid:
            continue
        if job in found:
            found[job]["more"] += 1
            continue
        found[job] = {"job": job, "trace_id": str(row["trace_id"]), "scheduled_for": when, "finished_ts": int(row["finished_ts"]),
                      "status": str(row["status"] or ""), "overnight": bool(clock and ledger is not None and _overnight(zone, when)), "more": 0}
    return sorted(found.values(), key=lambda r: -r["finished_ts"])


def _clocks(ledger: jobledger.Claims, job: str, when: int, row: int) -> bool:
    """Is `row` the one the clock made for this occurrence? A claim that names its row is the one row; one that does not (made before rows were named) vouches for any row of the occurrence."""
    return ledger.claimed(job, when) and ledger.run_of(job, when) in (None, row)
