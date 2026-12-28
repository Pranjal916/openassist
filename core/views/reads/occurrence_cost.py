"""What one occurrence of a job cost, joined from the ledger at read time.

`job_runs` carries no cost column and never will: the events table is the only place a
dollar is true, and a second copy on the occurrence row is a number that can disagree
with the first. So the automation screen's history asks the ledger for the traces it is
about to show — one query, however many rows — and each occurrence learns what it cost.
It is `None` for an
occurrence with no trace (a skip) or no events (a run that never spent).

This is also the substrate for "what did it cost to finish what you asked": a completed
occurrence is one of the two things that count as a finished task.
"""

from __future__ import annotations

import sqlite3

from core.cost import pricestate

__all__ = ["attach", "by_job", "by_trace"]

#: What a figure may say about its dollars is `core/cost/pricestate.py`'s state: `none` nothing ran, `local` it stayed on this machine (every call
#: recorded `events.on_machine`, never the provider's name), `unpriced` a call has no price (it left for an endpoint declared free of charge,
#: recorded no place, or ran a model the price book does not list: its tokens are real, any dollar figure would be a false $0 or a guess),
#: `priced` the price book priced it. Control-plane spend is the ledger's, not the task's: the ledger read's own overhead guard.
_SPEND = ("SELECT {key} AS k, " + pricestate.COLUMNS + " FROM events e {join} WHERE {where} "
          "AND COALESCE(e.overhead, 0) = 0 GROUP BY k, e.model")


def _fold(cursor) -> dict[str, dict]:
    """`{key: {tokens, cost_usd, price}}`; `cost_usd` is None unless the figure is true."""
    return {key: {"tokens": spent["tokens"], "price": spent["price"],
                  "cost_usd": None if spent["price"] == "unpriced" else spent["cost"]}
            for key, spent in pricestate.by_key(cursor).items()}


def by_trace(conn: sqlite3.Connection, trace_ids: list[str]) -> dict[str, dict]:
    """`{trace_id: {tokens, cost_usd, price}}` for every trace that has events."""
    ids = [t for t in dict.fromkeys(trace_ids) if t]
    if not ids:
        return {}
    sql = _SPEND.format(key="e.trace_id", join="",
                        where=f"e.trace_id IN ({','.join('?' * len(ids))})")
    return _fold(conn.execute(sql, ids))


def by_job(conn: sqlite3.Connection, since_ms: int, until_ms: int) -> list[dict]:
    """What each job's runs spent inside the window, biggest first."""
    sql = _SPEND.format(key="r.job", join="JOIN runs r ON r.trace_id = e.trace_id",
                        where="r.job IS NOT NULL AND e.ts >= ? AND e.ts <= ?")
    folded = _fold(conn.execute(sql, (since_ms, until_ms)))
    return sorted(({"name": k, **v} for k, v in folded.items()),
                  key=lambda t: (-t["tokens"], t["name"]))


def attach(conn: sqlite3.Connection, rows: list[dict]) -> list[dict]:
    """The same rows, each with `tokens`, `cost_usd` and `price` — `none` and a `None`
    cost when nothing is known."""
    spent = by_trace(conn, [str(r.get("trace_id") or "") for r in rows])
    for row in rows:
        s = spent.get(str(row.get("trace_id") or ""))
        row["tokens"] = s["tokens"] if s else 0
        row["cost_usd"] = s["cost_usd"] if s else None
        row["price"] = s["price"] if s else "none"
    return rows
