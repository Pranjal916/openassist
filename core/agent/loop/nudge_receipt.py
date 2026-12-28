"""One row per nudge attempt, so "the owner ignored it" and "it never reached a screen" are different observations.

The reasons are a closed set asserted in Python (`067_nudge_attempt.sql`): `DELIVERED` (none today; old rows
keep a bucket), `QUIET_HOURS`, `NOTHING_OF_THEIRS`, `NO_CHANNEL`.
"""

from __future__ import annotations

import sqlite3

from core.types import now_ms

__all__ = ["DELIVERED", "QUIET_HOURS", "NOTHING_OF_THEIRS", "NO_CHANNEL", "REASONS",
           "record", "counts_since"]

DELIVERED = "delivered"
QUIET_HOURS = "quiet_hours"
NOTHING_OF_THEIRS = "nothing_of_theirs"
NO_CHANNEL = "no_channel"

#: The closed set; `record` refuses a reason outside it.
REASONS = (DELIVERED, QUIET_HOURS, NOTHING_OF_THEIRS, NO_CHANNEL)


def record(conn: sqlite3.Connection, *, reason: str, title: str = "", subtitle: str = "") -> None:
    if reason not in REASONS:
        raise ValueError(f"reason must be one of {REASONS}, got {reason!r}")
    with conn:
        conn.execute(
            "INSERT INTO nudge_attempt (attempted_ms, reason, title, subtitle) "
            "VALUES (?, ?, ?, ?)", (now_ms(), reason, title, subtitle))


def counts_since(conn: sqlite3.Connection, since_ms: int) -> dict[str, int]:
    """`{reason: count}` for the window, zeros included, so absent and zero read differently."""
    tally = {reason: 0 for reason in REASONS}
    for reason, n in conn.execute(
        "SELECT reason, COUNT(*) FROM nudge_attempt WHERE attempted_ms >= ? GROUP BY reason",
        (since_ms,)):
        if str(reason) in tally:
            tally[str(reason)] = int(n)
    return tally
