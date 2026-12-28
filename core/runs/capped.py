"""A chat turn that reached its step limit: a checkpoint the run writes, not an ending.

At `max_tool_calls` (`core.agent.dispatch`) the next call is not run; one more model call says what is done
and what is left (`core.agent.budget.steps_wrap`). The turn ends `ok` with this checkpoint and the thread
offers Continue, a new owner message that resets the count. A call asked for after the wrap-up ends the run
`budget_exceeded`. Pattern from NousResearch/hermes-agent (MIT, `agent/turn_iteration_prep.py`).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence

__all__ = ["KIND", "NOT_RUN_STATUS", "read_many"]

#: The checkpoint kind: `{"tool_calls": <the limit>}`.
KIND = "steps_capped"

#: The status a call the limit did not run is closed with (`EventsMixin._NOT_RUN`).
NOT_RUN_STATUS = "steps_spent"


def read_many(conn: sqlite3.Connection, traces: Sequence[str]) -> dict[str, int]:
    """`{trace: the limit it reached}` for the runs among `traces` that reached their step limit."""
    if not traces:
        return {}
    marks = ", ".join("?" for _ in traces)
    out: dict[str, int] = {}
    for row in conn.execute(f"SELECT trace_id, payload FROM checkpoints WHERE kind = ? AND trace_id IN ({marks})", (KIND, *traces)):
        try:
            out[row[0]] = int((json.loads(row[1]) or {}).get("tool_calls") or 0)
        except (ValueError, TypeError, AttributeError):
            out[row[0]] = 0
    return out
