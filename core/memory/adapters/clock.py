"""The owner's day, not the container's: the one day rule every write and read agrees on.

Containers run UTC while curation fires at 03:00 in the owner's zone, so a day read off the process
clock would be the wrong date for hours. `memory_day()` uses the owner's zone, so a live write and the
nightly job date by the same calendar.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from core.settings import tz as tz_mod

__all__ = ["memory_day", "day_window", "owner_tz"]

#: The curate-fallback cache, `core.settings.tz`'s own dict, so clearing it here clears that one.
_TZ_CACHE = tz_mod._TZ_CACHE


def owner_tz() -> ZoneInfo:
    """The owner's zone (`core.settings.tz.owner_zone()`); never the process zone, never raises."""
    return tz_mod.owner_zone()


def memory_day(now: datetime | None = None, *, days_ago: int = 1,
              tz: ZoneInfo | None = None) -> str:
    """The owner's day `days_ago` back from `now` (default 1, yesterday; 0 is today, as `folder.today()` asks).

    `now` fixes the clock for tests; `tz` saves a lookup in loops.
    """
    tz = tz or owner_tz()
    moment = now.astimezone(tz) if now is not None else datetime.now(tz)
    return (moment - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def day_window(day: str) -> tuple[int, int]:
    """`(start_ms, end_ms)` of one day in the owner's zone, half-open."""
    tz = owner_tz()
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=tz)
    end = start + timedelta(days=1)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)
