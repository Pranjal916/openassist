"""What is left of today's metered budget: the one reading every caller that opens a billable client takes."""

from __future__ import annotations

import datetime as _dt
import sqlite3

from core.security import rails as rails_mod
from core.settings import store as settings_mod

__all__ = ["budget_remaining", "ceiling", "hint", "spent_today", "start_of_today_ms"]


def ceiling(conn: sqlite3.Connection) -> float | None:
    """The daily ceiling the owner set, in USD; `None` if it cannot be read."""
    try:
        return float(settings_mod.get(conn, "caps.metered_budget_usd_per_day"))
    except Exception:                                                        # noqa: BLE001
        return None


def spent_today(conn: sqlite3.Connection, now_ms: int | None = None) -> float:
    """What today's calls cost, from the ledger's `cost` column: summed over what actually cost something, not provider names, since a `custom` row pointed at
    loopback bills nothing. Raises `sqlite3.Error` where the ledger cannot be read."""
    spent = conn.execute("SELECT COALESCE(SUM(cost), 0.0) FROM events WHERE ts >= ? AND cost > 0", (start_of_today_ms(now_ms),)).fetchone()[0]
    return float(spent or 0.0)


def hint(conn: sqlite3.Connection) -> float | None:
    """The console's daily ceiling as a page should read it: `0.0` when nothing may be spent (a ceiling at or under zero, or `ask.spend` set to deny: what a metered
    call is refused on whatever the ceiling says), else the ceiling, and `None` where it cannot be read. A hint only: hostd enforces its own ceiling from its environment."""
    limit = ceiling(conn)
    if limit is None:
        return None
    return 0.0 if limit <= 0 or rails_mod.ask_posture("spend", default="allow") == "deny" else limit


def budget_remaining(conn: sqlite3.Connection) -> float | None:
    """What is left today for calls that actually bill, in USD. `None` if it cannot be told.

    A hint, not the enforcement: hostd checks its own ledger (`hostd/spend.py`) and this may only lower what
    it allows. `core/security/admission` refuses a metered provider on `None`, so a failed read returns `None`
    rather than guessing generously. Spend is today's sum of the ledger's `cost` column (a local row is 0.00,
    migration 074).
    """
    limit = hint(conn)
    if limit is None:
        return None
    if limit == 0:
        return 0.0
    try:
        spent = spent_today(conn)
    except Exception:                                                        # noqa: BLE001
        return None
    return max(0.0, limit - spent)


def start_of_today_ms(now_ms: int | None = None) -> int:
    """Local midnight (of `now_ms`, or now), because a person's day is local and a UTC boundary would reset the
    budget in the middle of an evening."""
    at = _dt.datetime.now() if now_ms is None else _dt.datetime.fromtimestamp(now_ms / 1000)
    return int(at.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
