"""One conversation as one record: the head path stitched into turns, each carrying the run that
answered it and the cards that run raised.

The per-turn trace (`trace.steps_of`) is read once per distinct trace id and projected: the
words kept for a call (`system`, `request`, `response`) are dropped, because a page that walks a
whole conversation must not carry every prompt of every turn. A card is `approvals` merged by
id with `decision_mac.decided_rows`, so a row nothing vouches for says `decision_verified:
false` and is not counted as a tap. Does not draw anything and writes nothing.

THE TOTALS ARE THE STITCHED TURNS' OWN, NOT `sessions.cost_of`. That one sums every event of
every run linked to the conversation, abandoned branches and background children included, and
adds `cache_write`, which a step does not carry; it rides beside them as `ledger`. The two
differ on purpose, and `truncated` widens the gap.
"""

from __future__ import annotations

import sqlite3

from core.views.reads.subagents import steps_of
from core.views.reads.trace import _TERMINAL
from core.runs.cancel import UNSETTLED
from core.runs.states import run_state
from core.security import decision_mac
from core.sessions import store as sessions_mod

__all__ = ["conversation_trace"]

#: What a step keeps no more of, by kind (the prompt step's `system` is the first call's).
_DROPPED = {"prompt": ("system",), "model_call": ("system", "request", "response")}
_STATE_OF = {"ok": "answered", "waiting": "held", "refused": "errored", "failed": "errored",
             "cancelled": "stopped"}
_TAPS = ("single", "bulk")
_PENDING = dict.fromkeys(decision_mac.SHOWN[1:], None) | {"decision_verified": False}


def _said(row) -> dict:
    return {"message_id": row["id"], "kind": row["kind"], "status": row["status"],
            "created_ms": row["created_ms"], "content": row["content"],
            "trace_id": row["trace_id"]}


def _cards(conn: sqlite3.Connection, trace_id: str) -> list[dict]:
    """Every approval of the run in id order, decided or not."""
    decided = {row["id"]: row for row in decision_mac.decided_rows(conn, trace_id)}
    out = []
    for row in conn.execute(
            "SELECT id, trace_id, span_id, tool, rule, reason, requested_at, critic_verdict, "
            "critic_reason, critic_model FROM approvals WHERE trace_id = ? ORDER BY id",
            (trace_id,)):
        shown = decision_mac.shown(decided[row["id"]]) if row["id"] in decided else _PENDING
        out.append({**dict(row), **{k: v for k, v in shown.items() if k != "approval_id"}})
    return out


def _state(run: dict | None) -> str:
    if run is None:
        return "unknown"
    if run["status"] in UNSETTLED:
        return "running"
    return _STATE_OF.get(run_state(run["status"]), "unknown")


def _totals(turns: list[dict]) -> dict:
    runs = [t["run"] for t in turns] + [f["run"] for t in turns for f in t["followups"]]
    steps = [s for run in runs if run for s in run["steps"]]
    calls = [s for s in steps if s["kind"] == "model_call" and s["status"] not in _TERMINAL]
    cards = [c for t in turns for c in t["cards"]]
    decided = [c for c in cards if c["decided_at"] is not None]
    trusted = [c for c in decided if c["decision_verified"]]
    taps = [c for c in trusted if c["decided_via"] in _TAPS]
    given = [c for c in taps if c["decision"] == "approved"]
    denied = [c for c in taps if c["decision"] == "denied"]
    states = dict.fromkeys(("unknown", "running", "answered", "held", "stopped", "errored"), 0)
    for turn in turns:
        states[_state(turn["run"])] += 1
    skipped = {s["model"] for s in steps if s["kind"] == "model_skip" and s["model"]}
    return {
        "turns": len(turns), "states": states, "taps_asked": len(cards),
        "taps_given": len(given), "taps_denied": len(denied),
        "closed_untapped": sum(c["decided_via"] in decision_mac.UNTAPPED for c in trusted),
        "unverified": len(decided) - len(trusted),
        "pending": len(cards) - len(decided),
        # An expired card's day is the clock's, not the owner's: only a tap is owner wait.
        "owner_wait_ms": sum(max(0, c["decided_at"] - c["requested_at"])
                             for c in given + denied if c["requested_at"] is not None),
        "model_wait_ms": sum(s["latency_ms"] or 0 for s in calls),
        # An upper bound: a skip stores the member's model, a call the model that answered.
        "members_tried": len({s["model"] for s in calls if s["model"]} | skipped),
        **{key: sum(s[key] or 0 for s in calls)
           for key in ("tokens_in", "tokens_out", "cache_read", "cost")},
    }


def conversation_trace(conn: sqlite3.Connection, session_id: str) -> dict | None:
    """The conversation's visible path as turns, or `None` for a session this store lacks.

    A `user` row with no `kind` opens a turn; an ordinary `assistant` row is the `answer` of the
    turn its run is anchored on (a question queued behind a running one answers after it, so
    position says nothing), and a question with none is joined to the run anchored on it. A row
    on a trace already read (a terminal resume, a later background leg) is a `followup` of the
    turn that owns the trace, with its own `run` when the trace is new.
    """
    session = sessions_mod.get(conn, session_id)
    if session is None:
        return None
    rows = sessions_mod.head_path(conn, session_id)
    owner: dict[str, dict] = {}

    def read(turn: dict, trace_id: str | None) -> dict | None:
        if not trace_id or trace_id in owner:
            return None
        owner[trace_id] = turn
        turn["cards"] += _cards(conn, trace_id)
        run = steps_of(conn, trace_id)
        if run is None:
            return None
        return {**run, "steps": [
            {k: v for k, v in s.items() if k not in _DROPPED.get(s["kind"], ())}
            for s in run["steps"]]}

    def answered_turn(row, turns: list[dict]) -> dict | None:
        """The unanswered turn whose question the row's run is anchored on."""
        found = conn.execute("SELECT anchor_message_id FROM runs WHERE trace_id = ?",
                             (row["trace_id"],)).fetchone() if row["trace_id"] else None
        if found and found["anchor_message_id"]:
            return next((t for t in turns if t["answer"] is None
                         and t["asked"]["message_id"] == found["anchor_message_id"]), None)
        return turns[-1] if turns[-1]["answer"] is None else None

    turns: list[dict] = []
    for row in rows:
        ordinary = row["kind"] is None
        if row["role"] == "user" and ordinary:
            turns.append({"n": len(turns) + 1, "asked": _said(row), "answer": None, "run": None,
                          "followups": [], "cards": []})
        elif not turns:
            continue
        elif (row["role"] == "assistant" and ordinary and row["trace_id"] not in owner
              and (turn := answered_turn(row, turns)) is not None):
            turn["answer"] = _said(row)
            turn["run"] = read(turn, row["trace_id"])
        else:
            turn = owner.get(row["trace_id"], turns[-1])
            run = None if row["kind"] == "compaction" else read(turn, row["trace_id"])
            turn["followups"].append({**_said(row), "run": run})
    for turn in turns:
        if turn["answer"] is None or not turn["answer"]["trace_id"]:
            found = conn.execute(
                "SELECT trace_id FROM runs WHERE anchor_message_id = ? AND parent_trace_id IS NULL "
                "ORDER BY rowid LIMIT 1", (turn["asked"]["message_id"],)).fetchone()
            turn["run"] = read(turn, found["trace_id"]) if found else None

    oldest = rows[0] if rows else None
    default = sessions_mod.head_path.__kwdefaults__["limit"]
    truncated = bool(oldest is not None and (
        oldest["parent_id"] is not None if session.head_id is not None
        else len(rows) >= default))
    return {"session_id": session_id, "title": session.title, "mode": session.mode,
            "head_id": session.head_id, "truncated": truncated, "turns": turns,
            "totals": _totals(turns), "ledger": sessions_mod.cost_of(conn, session_id)}


def session_title(conn: sqlite3.Connection, session_id: str | None) -> str:
    """The conversation's title, or "" for none or no such conversation."""
    if not session_id:
        return ""
    row = conn.execute("SELECT title FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return (row["title"] if row else "") or ""


def sessions_by_short(conn: sqlite3.Connection, short: str) -> list[sqlite3.Row]:
    """`id, title` of at most two conversations whose id starts with the 8-hex `short`: two means it names none."""
    return conn.execute("SELECT id, title FROM sessions WHERE id BETWEEN ? AND ? LIMIT 2",
                        (short + "0" * 24, short + "f" * 24)).fetchall()


def space_installed(conn: sqlite3.Connection, space: str) -> bool:
    """Whether a space of that name is installed, the one a conversation may be filed under."""
    return conn.execute("SELECT 1 FROM spaces WHERE name = ?", (space,)).fetchone() is not None
