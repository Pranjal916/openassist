"""May we interrupt the owner, and about what.

The wire answers "can a notification reach the screen", this answers "should one". A nudge is spent only on
something blocked on the owner, never on the program reporting itself. Quiet hours hold: the run waits and the
morning page shows it. A nudge is never the record, so failures are swallowed. No delivery channel exists
yet: a nudge clearing both guards logs `no_channel`, and `send`/`about_pause` return the reason.
"""

from __future__ import annotations

import contextlib
import sqlite3
from datetime import datetime

from core.runs import inflight
from core.settings import tz as tz_mod
from core.util import parkfiles
from core.agent.loop import nudge_receipt as receipt_mod

__all__ = ["QUIET_FROM", "QUIET_UNTIL", "in_quiet_hours", "send", "about_pause", "about_parks"]

#: Local hours during which nothing is delivered; generous at the front because the morning page fires at 07:00.
QUIET_FROM = 22
QUIET_UNTIL = 7


def in_quiet_hours(now: datetime | None = None) -> bool:
    """Is it night on the owner's clock? Wraps midnight, so a function, not a `range`."""
    hour = (now or tz_mod.now()).hour
    return hour >= QUIET_FROM or hour < QUIET_UNTIL


def send(conn: sqlite3.Connection, title: str, body: str, *, subtitle: str = "",
         force: bool = False) -> str:
    """Deliver one nudge if the moment is reasonable; returns why (`nudge_receipt.REASONS`), logging an attempt row.

    `force` is for a person testing at the screen, never a job.
    """
    if not str(body).strip():
        # An empty body has nothing to say: it folds into NOTHING_OF_THEIRS rather than minting a reason (`nudge_receipt`).
        return _attempt(conn, receipt_mod.NOTHING_OF_THEIRS, title, subtitle)
    if not force and in_quiet_hours():
        return _attempt(conn, receipt_mod.QUIET_HOURS, title, subtitle)
    return _attempt(conn, receipt_mod.NO_CHANNEL, title, subtitle)


def _attempt(conn: sqlite3.Connection, reason: str, title: str, subtitle: str) -> str:
    with contextlib.suppress(Exception):    # the receipt must never cost the caller a raise
        receipt_mod.record(conn, reason=reason, title=title, subtitle=subtitle)
    return reason


def about_pause(conn: sqlite3.Connection, trace_id: str) -> str:
    """Tell the owner a run is waiting on their decision; returns why or why not.

    Called where the outcome becomes public. It names the tool, so the owner knows whether to open the page, and
    quiet hours apply. A failed lookup reads as nothing found; the run's status is the fallback subtitle.
    """
    try:
        row = conn.execute(
            "SELECT tool, reason FROM approvals "
            "WHERE trace_id = ? AND decided_at IS NULL ORDER BY id DESC LIMIT 1",
            (trace_id,)).fetchone()
    except Exception:                                                   # noqa: BLE001
        row = None
    if row is not None:
        subtitle = " ".join(str(row["reason"] or "").split())[:60]
        return send(conn, "OpenAssist · waiting on you",
                    f"{row['tool'] or 'this tool'} needs your approval before it can run.",
                    subtitle=subtitle)
    return _about_paused_run(conn, trace_id)


def about_parks(conn: sqlite3.Connection, trace_id: str) -> str:
    """Tell the owner a run finished with calls parked for the morning: how many, by the sentinel's files, quiet hours applying."""
    waiting = len(parkfiles.open_spans(trace_id))
    if not waiting:
        return receipt_mod.NOTHING_OF_THEIRS          # most finished runs park nothing: no receipt row is written for each
    return send(conn, "OpenAssist · waiting on you",
                f"{waiting} step{'s' if waiting != 1 else ''} parked for you to look at.", subtitle="Nothing has run.")


#: Each pause in one clause, keyed by `PAUSED_STATUSES` so a new pause fails a test.
_PAUSE_SAYS = {
    "needs_approval": "A run is waiting for your decision.",
    "needs_spec": "A run is waiting for you to confirm what it understood.",
    "needs_key": "A run stopped because a credential it needs has gone.",
    "needs_you": "A run stopped and is waiting on you.",
}


def _about_paused_run(conn: sqlite3.Connection, trace_id: str) -> str:
    try:
        row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
    except Exception:                                                   # noqa: BLE001
        row = None
    status = str(row["status"]) if row is not None else ""
    if status not in inflight.PAUSED_STATUSES:
        return _attempt(conn, receipt_mod.NOTHING_OF_THEIRS, "OpenAssist · waiting on you", "")
    subtitle = " ".join(str((row["output"] if row is not None else "") or "").split())[:60]
    return send(conn, "OpenAssist · waiting on you", _PAUSE_SAYS[status], subtitle=subtitle)
