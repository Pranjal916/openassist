"""Whether a figure of dollars is a price: the one rule every read that says what work cost shares.

A call's `cost` is its tokens at the book's rates (`metering.event_for`), 0.0 for a call nobody billed (stayed
here, or a declared-free endpoint). `on_machine` (migration 136) says which zero, so $0 is measured only on a
call that recorded it stayed here.

A call that left, read or wrote tokens, and recorded no cost was not priced: no figure says $0 for it. A row
with neither cost nor `on_machine` is not priced and never called free. A model the book does not list is not
priced whatever its row holds (`metering.baseline_for_tier` is a guess), so `fold`'s `cost` leaves it out.

A state beside every figure (after Hermes Agent's `CostStatus`, MIT): `none`, `local`, `priced`, `unpriced`.
A screen draws no dollars for `unpriced`. Only a call that was made counts (`MADE`). The browser's twin is
`frontend/src/kernel/lib/price.ts`; `frontend/tests/fixtures/price-rule.json` holds both to one table.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping, Sequence

from core.cost import metering

__all__ = ["MADE", "COLUMNS", "fold", "state", "by_key", "read"]

#: A model call that was made: it names its provider and ended `ok` or `truncated` (no status: an older call).
#: The events table is aliased `e`.
MADE = ("(e.kind = 'model_call' AND COALESCE(e.provider, '') <> '' "
        "AND COALESCE(e.status, 'ok') IN ('ok', 'truncated'))")

#: A row that read or wrote tokens and recorded no cost: nobody billed it.
_UNBILLED = ("COALESCE(e.cost, 0) = 0 "
             "AND COALESCE(e.tokens_in, 0) + COALESCE(e.cache_read, 0) + COALESCE(e.tokens_out, 0) > 0")

#: What `fold` reads per model; a caller groups by its own key and `e.model`. `calls` made, `here` stayed on
#: this machine, `free` went to a declared-free endpoint unpriced, `unsaid` recorded neither price nor place;
#: `cost` as recorded, `tokens` read fresh and written.
COLUMNS = (f"e.model AS model, COALESCE(SUM({MADE}), 0) AS calls, "
           f"COALESCE(SUM({MADE} AND e.on_machine = 1), 0) AS here, "
           f"COALESCE(SUM({MADE} AND e.on_machine = 0 AND {_UNBILLED}), 0) AS free, "
           f"COALESCE(SUM({MADE} AND e.on_machine IS NULL AND {_UNBILLED}), 0) AS unsaid, "
           "COALESCE(SUM(e.cost), 0.0) AS cost, "
           "COALESCE(SUM(COALESCE(e.tokens_in, 0) + COALESCE(e.tokens_out, 0)), 0) AS tokens")


def _listed(model: object) -> bool:
    """Whether the price book has a rate for the model; a row that names none (a tool call) prices by its own `cost`."""
    return not model or metering.estimate_cost(str(model), 0, 0) is not None


def fold(groups: Iterable[Mapping]) -> dict:
    """A figure's `COLUMNS` groups summed, with its `price` (`state`): `{calls, here, free, unsaid, unlisted,
    cost, tokens, price}`. `unlisted` counts calls that left on a model the book does not list; `cost` leaves
    their guessed dollars out."""
    counts = dict.fromkeys(("calls", "here", "free", "unsaid", "unlisted", "tokens"), 0)
    cost = 0.0
    for group in groups:
        calls, here, free, unsaid = (int(group[key] or 0) for key in ("calls", "here", "free", "unsaid"))
        for key, n in (("calls", calls), ("here", here), ("free", free), ("unsaid", unsaid), ("tokens", int(group["tokens"] or 0))):
            counts[key] += n
        if calls > here and not _listed(group["model"]):
            counts["unlisted"] += calls - here - free - unsaid
        else:
            cost += float(group["cost"] or 0.0)
    spent: dict = {**counts, "cost": cost}
    return {**spent, "price": state(spent)}


def state(spent: Mapping) -> str:
    """`unpriced` when a call has no price; else `priced` when anything cost money; else `local` when every call stayed here; `none` when nothing was
    called. A call that left and reported no usage is `priced` at what its usage came to: the usage line says the rest."""
    if spent["free"] or spent["unsaid"] or spent["unlisted"]:
        return "unpriced"
    if float(spent["cost"] or 0.0) > 0:
        return "priced"
    if not spent["calls"]:
        return "none"
    return "local" if spent["here"] == spent["calls"] else "priced"


def by_key(cursor: sqlite3.Cursor) -> dict[str, dict]:
    """`fold` per figure, off a cursor over `SELECT <key> AS k, COLUMNS … GROUP BY k, e.model`, whatever row factory the connection carries."""
    names = [column[0] for column in cursor.description]
    groups: dict[str, list[dict]] = {}
    for row in cursor.fetchall():
        group = dict(zip(names, tuple(row)))
        groups.setdefault(str(group["k"]), []).append(group)
    return {key: fold(rows) for key, rows in groups.items()}


def read(conn: sqlite3.Connection, where: str, args: Sequence = (), *, key: str = "''", join: str = "") -> dict[str, dict]:
    """`fold` of the events rows `where` picks (the table aliased `e`, `join` beside it), per value of the SQL expression `key`. A figure with no
    row is absent."""
    return by_key(conn.execute(f"SELECT {key} AS k, {COLUMNS} FROM events e {join} WHERE {where} GROUP BY k, e.model", tuple(args)))
