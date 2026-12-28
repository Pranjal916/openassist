"""Whether the words of a model call are kept, and for how many days.

`retention.days` is the owner's: 0 keeps nothing (the default), a positive number keeps the composed prompt
and each call's request and response that many days. The choices and ceiling are `config/policy.json`'s
(`agent.retention_days_*`), read at import with no default in code. A value above the ceiling is stored as
typed, used as the ceiling, and the lever says so.

`days` (the writer's) never raises; unreadable means off. The prune asks `days_strict`, which raises, because
an unreadable lever must never read as off and empty what is kept.
"""

from __future__ import annotations

import json
import sqlite3

from core.security import rails

__all__ = ["KEY", "CEILING", "options", "clamp", "clamp_reason", "days", "days_strict", "LOG_KEY", "LOG_CHOICES", "LOG_DEFAULT", "log_days_strict"]

KEY = "retention.days"
SHORT = rails.agent_required_positive_int("retention_days_short")
LONG = rails.agent_required_positive_int("retention_days_long")
CEILING = rails.agent_required_positive_int("retention_days_max")


def options() -> tuple[int, ...]:
    """The day counts the screen offers besides off, smallest first, none above the ceiling."""
    return tuple(sorted({d for d in (SHORT, LONG) if d <= CEILING}))


def clamp(value) -> int:
    """The days actually kept for a stored value: 0 for off or anything unreadable."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return 0
    return min(int(value), CEILING)


def clamp_reason(value) -> str | None:
    """The sentence that makes the clamp visible; None while the value is within the ceiling."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= CEILING:
        return None
    return (f"{value:g} days is more than this machine allows: the policy ceiling "
            f"(retention_days_max in config/policy.json) is {CEILING}, so {CEILING} are kept.")


def days(conn: sqlite3.Connection | None) -> int:
    """Days of text to keep right now; 0 when off, unset, unreadable or without a connection."""
    if conn is None:
        return 0
    try:
        row = conn.execute("SELECT json FROM settings WHERE scope = 'global' AND scope_id = '' "
                           "AND key = ?", (KEY,)).fetchone()
        return clamp(json.loads(row[0])) if row else 0
    except (sqlite3.Error, ValueError, TypeError, IndexError):
        return 0


def days_strict(conn: sqlite3.Connection) -> int:
    """Days of text to keep; an unreadable lever raises `RuntimeError` so a destructive caller stops."""
    try:
        row = conn.execute("SELECT json FROM settings WHERE scope = 'global' AND scope_id = '' "
                           "AND key = ?", (KEY,)).fetchone()
        return clamp(json.loads(row[0])) if row else 0
    except (sqlite3.Error, ValueError, TypeError, IndexError) as exc:
        raise RuntimeError(f"could not read the setting {KEY}: {exc}") from exc


#: How long a run and its trace are kept (`core.jobs.log_prune`), not the words of a call. A stored number
#: below the floor reads as the floor; an unreadable lever raises, so a destructive caller stops.
LOG_KEY = "retention.logs_days"
LOG_CHOICES = (30, 90, 365)
LOG_DEFAULT = 90
LOG_FLOOR = LOG_CHOICES[0]


def log_days_strict(conn: sqlite3.Connection) -> int:
    """Days of runs to keep, read without the fallback: the default when nothing is chosen, the floor when the stored number is lower, and `RuntimeError`
    naming the setting when it cannot be read."""
    try:
        row = conn.execute("SELECT json FROM settings WHERE scope = 'global' AND scope_id = '' AND key = ?", (LOG_KEY,)).fetchone()
        if row is None:
            return LOG_DEFAULT
        value = json.loads(row[0])
    except (sqlite3.Error, ValueError, TypeError, IndexError) as exc:
        raise RuntimeError(f"could not read the setting {LOG_KEY}: {exc}") from exc
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RuntimeError(f"could not read the setting {LOG_KEY}: {value!r} is not a number of days")
    return max(LOG_FLOOR, int(value))
LOG_CEILING = 3650
