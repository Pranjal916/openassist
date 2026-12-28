"""The feed: every source assembled into one list, ordered for a human.

Named `feed` rather than `snapshot`, because the function it defines is `snapshot()` — a
module and the one name it exports colliding would shadow this module on the package's own
namespace the moment `__init__.py` re-exports the function.
"""

from __future__ import annotations

import sqlite3

from core.types import now_ms

from .model import Item, RANK, STATE_ORDER
from .counts import counts
from .operations import _done, _failed, _jobs, _operations, _runs
from .queue import _approvals, _proposals

__all__ = ["snapshot"]

# How long a failure counts as news. Inside this window it keeps rank 0 and sits
# above everything, which is the behaviour `STATE_ORDER` was written for and must not lose:
# a user could click Promote repeatedly against a dispatch bug and see nothing each time,
# because a failed operation has an `ended_ms` and left the open-rows query the instant it
# failed. Outside it, the same row is no longer news — it is a record awaiting dismissal —
# and it must stop shouting over work that is happening now.
_FAILED_FRESH_MS = 2 * 3600 * 1000


def _kind_counts(hidden) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in hidden:
        out[item.kind] = out.get(item.kind, 0) + 1
    return out


def _rank_now(item: Item, now: int) -> int:
    """Read order, with one age-dependent demotion.

    Only `failed` moves, and only downward, and only ever as far as `proposed` — still on
    the panel, still un-acked, still counted in `needs_you`, but now below every live thing.
    It is not promoted to `done`, because `done` is excluded from the badge and a failure
    nobody has seen is not a receipt.

    The trigger is age of the FAILURE, not age of the panel: three capped chat turns sat at
    the top of the owner's home page for eight hours, above a running job and above an
    approval, on a build that no longer existed. Both halves of that sentence are the bug —
    that they stayed (correct) and that they led (wrong).
    """
    rank = RANK.get(item.state, len(STATE_ORDER))
    if item.state == "failed" and now - item.since_ms > _FAILED_FRESH_MS:
        return RANK["proposed"]
    return rank


def snapshot(conn: sqlite3.Connection, limit: int = 20) -> dict:
    """Everything in flight or waiting, ordered by how much it needs a human.

    A source that fails is skipped rather than fatal. This panel is the one place a
    person looks to find out whether the system is stuck; it going blank because a single
    query raised would be the worst possible failure mode for it.
    """
    items: list[Item] = []
    for source in (_failed, _approvals, _proposals, _operations, _runs, _jobs,
                   _done):
        try:
            items.extend(source(conn))
        except sqlite3.Error:
            continue

    now = now_ms()
    items.sort(key=lambda i: (_rank_now(i, now), -i.since_ms, i.id))
    shown = items[:limit]
    return {
        "counts": counts(conn),
        "items": [i.to_dict() for i in shown],
        "total": len(items),
        "truncated": max(0, len(items) - len(shown)),
        # WHAT the truncation hid, by kind — a bare count is a number with no door, and
        # the panel's more-line wants to say "31 more (18 runs, 9 jobs, 4 proposals)".
        "truncated_kinds": _kind_counts(items[limit:]),
        "ts": now_ms(),
    }
