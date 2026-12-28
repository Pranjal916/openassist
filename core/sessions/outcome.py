"""Writing a finished run's ending into its conversation, and what it cost.

Split from `core/sessions/store.py`, which stays every caller's import home and re-exports every name here.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from core.runs.subagent_rows import is_subagent

__all__ = ["remember_cli_session", "transcript_text", "record_outcome", "link_run",
           "cost_of", "on_turn_ended", "turn_ended"]

log = logging.getLogger(__name__)

#: Runs once a turn's ending (or its card's close) is in the thread: `core.agent.subagents.followup.after_a_turn`,
#: set by `core.agent.loop.bootstrap.register_hooks`. A slot, not an import: `core.agent.subagents` sits above this
#: package.
_turn_ended: Callable[[sqlite3.Connection, str], None] | None = None


def on_turn_ended(fn: Callable[[sqlite3.Connection, str], None] | None) -> None:
    global _turn_ended
    _turn_ended = fn


def turn_ended(conn: sqlite3.Connection, trace_id: str) -> None:
    """Say `trace_id`'s ending (`record_outcome`) or its closed card (`thread.settle_turn`) is in the thread. Never raises: the ending is written
    whatever its listener does."""
    if _turn_ended is None:
        return
    try:
        _turn_ended(conn, trace_id)
    except Exception:                                                     # noqa: BLE001
        log.exception("what waits on the end of %s was not told", trace_id)


def remember_cli_session(conn: sqlite3.Connection, session_id: str, trace_id: str) -> str | None:
    """Carry the `claude` CLI's session id onto the conversation, if this run had one.

    `runs.session_id` is the vendor's (`--resume`); `runs.conversation_id` is ours
    (007_sessions_and_messages.sql).
    """
    row = conn.execute("SELECT session_id FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    cli = row["session_id"] if row is not None else None
    if not cli:
        return None
    with conn:
        conn.execute("UPDATE sessions SET cli_session_id = ? WHERE id = ?", (cli, session_id))
    return cli


def transcript_text(outcome) -> str:
    """What a conversation shows for this outcome: never a bare `(status)`.

    With no output and no note it shows a status the owner can act on plus the run id, decided here at the
    boundary that renders the string rather than in every upstream path that can arrive empty.
    """
    text = (outcome.output or "").strip()
    if text:
        return outcome.output
    if outcome.status.startswith("ok"):
        # An `ok` run with no output is not an error and must not be dressed as one.
        return "(this run finished without producing any text)"
    return (f"This run ended as **{outcome.status}** and recorded no explanation — which is "
            f"itself worth knowing, because every failing path is supposed to say why. "
            f"Run id `{outcome.trace_id}`; the trace in the conversation and the "
            f"event log have whatever it did manage to record.")


def record_outcome(conn: sqlite3.Connection, trace_id: str, outcome, *,
                   under_its_question: bool = False,
                   deliver_leg: Callable[[sqlite3.Connection, object], dict] | None = None) -> str | None:
    """Write a finished run into its conversation: the one implementation of recording an outcome.

    Two duties that must happen together: append the assistant turn, and carry the CLI session id onto the
    conversation so the next turn can `--resume`. Returns the id carried, or None; a leg that never reached
    the CLI must not blank an id an earlier turn earned. `stopped_underneath` and `superseded_underneath` skip
    the append: a stop or another resume already settles the thread.

    `under_its_question` hangs a late ending under the run's question (`runs.anchor_message_id`), moving the
    head only if the owner is still there. `deliver_leg` is `core.agent.subagents.delivery.deliver_leg` (subagents
    sits above this package); a subagent's leg recorded without it raises.
    """
    # Lazy, via `core.sessions.store`'s re-export: tests patch it there, and a module-level import is a cycle.
    from core.sessions import store as sessions_mod


    row = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?",
                       (trace_id,)).fetchone()
    conversation = row["conversation_id"] if row is not None else None
    if not conversation:
        return None  # a one-shot run belongs to no conversation; nothing to record
    # What the owner sent a resumed leg that ended unread is marked not delivered, to resend: unlike a first
    # leg (`core.chat.finish`), no console turn waits to start a successor.
    sessions_mod.strand_steers(conn, trace_id)
    if getattr(outcome, "stopped_underneath", False):
        return None  # the stop already settled the thread; this leg never ran
    if getattr(outcome, "superseded_underneath", False):
        return None  # another resume won the run; its caller records its ending

    if is_subagent(conn, trace_id):
        # A background task's leg is its own `kind='subagent'` row, idempotent per leg, never an assistant
        # turn.
        if deliver_leg is None:
            raise RuntimeError(f"record_outcome got a subagent's leg ({trace_id}) with no deliver_leg to write it")
        deliver_leg(conn, outcome)
        return None
    # Into the pause it answers (`answer_in_place`); appended only when the run left no parked bubble.
    said = transcript_text(outcome)
    placement = {}
    if under_its_question:
        asked = conn.execute("SELECT m.id FROM runs r JOIN messages m ON m.id = r.anchor_message_id "
                             "WHERE r.trace_id = ? AND m.session_id = ?", (trace_id, conversation)).fetchone()
        if asked is not None:
            placement = {"parent_id": asked["id"], "move_head_from": asked["id"]}
    if sessions_mod.answer_in_place(conn, trace_id, said, outcome.status) is None:
        anchor = conn.execute("SELECT anchor_message_id FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
        sessions_mod.append_answer(conn, conversation, said, trace_id=trace_id, status=outcome.status,
                                   asked_id=anchor["anchor_message_id"] if anchor is not None else None, **placement)
    carried = remember_cli_session(conn, conversation, trace_id)
    turn_ended(conn, trace_id)
    return carried


def link_run(conn: sqlite3.Connection, trace_id: str, session_id: str, source: str) -> None:
    with conn:
        conn.execute("UPDATE runs SET conversation_id = ?, source = ? WHERE trace_id = ?",
                     (session_id, source, trace_id))


def cost_of(conn: sqlite3.Connection, session_id: str) -> dict:
    """What this conversation cost. ONE FIGURE — it was once two, a market
    value beside a marginal price, and the chat rendered both a few pixels apart."""
    row = conn.execute(
        "SELECT COUNT(DISTINCT e.trace_id) AS runs, COUNT(*) AS events, "
        "       COALESCE(SUM(e.cost),0) AS cost, "
        "       COALESCE(SUM(e.tokens_in),0) AS tokens_in, "
        "       COALESCE(SUM(e.tokens_out),0) AS tokens_out, "
        "       COALESCE(SUM(e.cache_read),0) AS cache_read, "
        "       COALESCE(SUM(e.cache_write),0) AS cache_write "
        "FROM events e JOIN runs r ON r.trace_id = e.trace_id WHERE r.conversation_id = ?",
        (session_id,)).fetchone()
    # The denominator is all input, cache_write included: leaving the write out overstates reuse
    # (100 fresh, 9,000 written, 900 read is 9%, not 90%).
    total_input = ((row["tokens_in"] or 0) + (row["cache_write"] or 0)
                   + (row["cache_read"] or 0))
    return {
        "runs": row["runs"] or 0, "events": row["events"] or 0,
        "cost": float(row["cost"] or 0.0),
        "tokens_in": row["tokens_in"] or 0, "tokens_out": row["tokens_out"] or 0,
        "cache_read": row["cache_read"] or 0, "cache_write": row["cache_write"] or 0,
        "cache_efficiency": (row["cache_read"] / total_input) if total_input else None,
    }
