"""`runs.status` in one server-authored vocabulary: the word a filter chip or badge uses.

The raw column carries detail (`error:rate_limited`) for debugging; a chip wants a few words, said the same
everywhere. Lives below `core.views.surfaces` so `core.views.reads.runs` can reach it.
"""

from __future__ import annotations

import sqlite3

from core.db.run_stop import PARKED, STATUS

__all__ = ["RUN_STATES", "HUMAN_SOURCES", "run_state", "run_state_counts"]

#: Raw `runs.status` values grouped into filter words. `waiting` is the parked statuses
#: (`core.db.run_stop.PARKED`), which nobody would know to type.
RUN_STATES: tuple[str, ...] = ("waiting", "running", "ok", "refused", "cancelled", "failed", "unknown")


#: The `runs.source` values that mean a person started the run: "chat" (core/api/v1/chat.py),
#: "openai" (core/api/v1/openai_compat.py), "cli" (core/agent/loop/outcome.py), "api" (explicit API
#: callers), "talk" (voice). The caller declares `source`, so a new door's value has to be added here.
HUMAN_SOURCES = ("chat", "openai", "cli", "api", "talk")


def run_state(status: str | None) -> str:
    """One raw status to one filterable word.

    `failed` is the fall-through, so a newly minted `error:*` is never dropped from every chip. A NULL or
    empty status is `unknown`: nobody finished writing it, which is not a failure. `cancelled`
    (`core.db.run_stop.STATUS`, whole) is not failed. `waiting` is membership in `core.db.run_stop.PARKED`,
    never a `needs_` prefix: `needs_key` and `needs_you` are message pauses, not run statuses.
    """
    raw = str(status or "").strip()
    if not raw:
        return "unknown"
    if raw in PARKED:
        return "waiting"
    if raw == "running":
        return "running"
    if raw.startswith("ok"):
        return "ok"
    if raw in ("refused", "denied") or raw.startswith("refused"):
        return "refused"
    if raw == STATUS:
        return "cancelled"      # a thing the owner did, its own chip (core/runs/cancel.py)
    return "failed"


def run_state_counts(conn: sqlite3.Connection, ns: str | None = None) -> dict[str, int]:
    """How many runs are in each state, zeros included: zero is a claim, absent reads as "not built"."""
    where, params = ("WHERE ns = ?", [ns]) if ns else ("", [])
    counts = {state: 0 for state in RUN_STATES}
    for row in conn.execute(f"SELECT status, COUNT(*) AS n FROM runs {where} GROUP BY status",
                            params).fetchall():
        counts[run_state(row["status"])] += int(row["n"] or 0)
    return counts
