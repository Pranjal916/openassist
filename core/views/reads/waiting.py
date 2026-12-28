"""What waits on the owner that is no card: a run held at its plan.

The shell's one number (`frontend/src/kernel/lib/needsyou.tsx`) is the cards waiting (`GET /approvals`), the denied runs still paused (`state=paused`) and the plans held here
(`GET /waiting/plans`), plus the night's parked cards and the plugins that wait on a token. A plan-mode turn stops before anything runs (`core.agent.loop.hold`) and is answered in the chat by
Accept, Change or Reject, which is a new turn or `POST /runs/{id}/cancel`; it files no approval row, so it was counted by the Overview alone and listed nowhere the owner looks for what
is waiting. A plan whose stored spec cannot be drawn (`card` false) has no Accept to press: the page lists it with the one answer that is left, Reject.

`held_plan` is the plan card's two fields for one run, the one source for the thread read and the turn's own `done` frame (`core/api/v1/chat.py`).
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from core.db.run_stop import HELD_PLAN
from core.types import TaskSpec

__all__ = ["held_plan", "held_plans"]

TITLE_CUT = 80


def _plan(compiled_spec: object) -> dict[str, Any] | None:
    """The card's `spec` and `spec_prompt` from a run's stored spec, or None when there is none or it cannot be read (a malformed one costs the card, not the page)."""
    if not compiled_spec:
        return None
    try:
        spec = TaskSpec(**{k: (tuple(v) if isinstance(v, list) else v) for k, v in json.loads(str(compiled_spec)).items()})
        return {"spec": spec.to_dict(), "spec_prompt": spec.to_prompt()}
    except (TypeError, ValueError, AttributeError):
        return None


def held_plan(conn: sqlite3.Connection, trace_id: str) -> dict[str, Any] | None:
    """The plan card's two fields (`spec`, `spec_prompt`) for a run held at its plan, RECOMPOSED from the run row's `compiled_spec`, so the Accept button and the run agree by
    construction; None when the run is not held there or its stored spec cannot be read."""
    held = conn.execute("SELECT status, compiled_spec FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    return _plan(held["compiled_spec"]) if held and held["status"] == HELD_PLAN else None


def _title(session_title: object, ask: object) -> str:
    """The conversation's name as the rail says it, else what was asked, cut at a line."""
    text = " ".join(str(session_title or ask or "").split())
    return text if len(text) <= TITLE_CUT else f"{text[:TITLE_CUT - 1]}…"


def held_plans(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every run held at its plan, newest first: `{kind: "plan", trace_id, session_id, title, since_ms, card}`. Only a run of the owner's own (a background task has a parent and
    waits on its parent's turn); `card` says whether the plan can still be drawn for Accept."""
    rows = conn.execute(
        "SELECT r.trace_id, r.conversation_id, r.started_ts, r.ended_ts, r.compiled_spec, s.title AS session_title, COALESCE(NULLIF(r.title, ''), r.raw_prompt, r.task, '') AS ask "
        "FROM runs r LEFT JOIN sessions s ON s.id = r.conversation_id WHERE r.status = ? AND r.parent_trace_id IS NULL ORDER BY r.started_ts DESC, r.trace_id DESC",
        (HELD_PLAN,)).fetchall()
    return [{"kind": "plan", "trace_id": row["trace_id"], "session_id": row["conversation_id"], "title": _title(row["session_title"], row["ask"]),
             "since_ms": row["ended_ts"] or row["started_ts"], "card": _plan(row["compiled_spec"]) is not None} for row in rows]
