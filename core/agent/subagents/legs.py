"""A leg's hold on the slots' narrowing, a resumed leg's slot, and the one-line status a
turn is given about its conversation's background tasks.

Split out of `core/agent/subagents/tasks.py` past its 600-line ceiling
(the module-size limit). `follow_in_the_room`, `deliver_leg` and
`core.agent.loop.resume` are imported lazily inside `resume_in_the_background`, the one function
here that needs them, so this module does not pull in `core.agent.subagents.follower`,
`core.agent.subagents.delivery` and `core.agent.loop.resume` (and everything they in turn need) just to
define `LegWaits`.

The room-wide gate itself is read as `slots_mod.SLOTS`, never imported by name: it is the one
gate, and a caller (or a test) that replaces it does so on `core.agent.subagents.slots`, the module
that owns it — a `from … import SLOTS` here would bind a private copy of the reference that a
later replacement over there would never reach.
"""

from __future__ import annotations

import asyncio
import contextlib
import http.client
import sqlite3
import threading
from typing import Callable

from core.runs import cancel as cancel_mod
from core.runs.subagent_rows import is_subagent, schema_ready
from core.agent.subagents import slots as slots_mod
from core.agent.subagents.slots import SubagentSlots
from core.agent.subagents._shared import _connect, kept_scope
from core.types import now_ms
from core.db import migrate as migrations
from core.clients import cell as cell_client
from core.agent.loop import replay as replay_mod

__all__ = ["LegWaits", "resumed_leg", "resume_in_the_background", "background_line"]


class LegWaits:
    """One leg's hold on the slots' narrowing.

    A subagent's first chain wait on a leg narrows the room to one task at a time — the lane
    is short of quota and a second task would only wait beside it — and holds that narrowing
    for the rest of the leg; `ended` gives it back however the leg ends: done, parked or
    raised. The room is back to full width when no leg still holds one. A foreground run
    narrows nothing: it takes no slot.
    """

    def __init__(self, subagent: bool, slots: SubagentSlots | None = None):
        self.subagent = subagent
        self.waited = False
        self._holding = False
        self._slots = slots
        self._lock = threading.Lock()

    def hook(self, inner: Callable) -> Callable:
        """`inner` as the chain's `on_wait`, taking this leg's narrowing on its first wait."""
        def _on_wait(*wait):
            self.waited = True
            if self.subagent:
                with self._lock:
                    take, self._holding = not self._holding, True
                if take:
                    (self._slots or slots_mod.SLOTS).narrow()
            return inner(*wait)
        return _on_wait

    def ended(self) -> None:
        """Give this leg's narrowing back, once. Safe to call on any exit."""
        with self._lock:
            give, self._holding = self._holding, False
        if give:
            (self._slots or slots_mod.SLOTS).widen()


class _ResumedLeg(LegWaits):
    """A resumed leg's slot, held until `end`. `go` is False when a stop won the wait."""

    def __init__(self, subagent: bool, go: bool, held: bool):
        super().__init__(subagent)
        self.go = go
        self._held = held

    def end(self) -> None:
        if self._held:
            self._held = False
            slots_mod.SLOTS.release()
        self.ended()


def resumed_leg(conn: sqlite3.Connection, trace_id: str) -> _ResumedLeg:
    """Take a slot for a subagent's resumed leg, through the same gate its first leg took.

    A RESUMED LEG TAKES A SLOT because it is the same work in the same lane: a card decided
    after lunch should not start a third task beside two running ones, any more than a third
    spawn would. It is taken while the row is still parked, before the resume's claim, so a
    stop during the wait ends the resume (`go` False) instead of reviving the run. A
    foreground run takes nothing and always goes.
    """
    if not is_subagent(conn, trace_id):
        return _ResumedLeg(False, True, False)

    def _stopped() -> bool:
        if cancel_mod.requested(conn, trace_id):
            return True
        row = conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
        return row is None or row["status"] == cancel_mod.STATUS

    slots_mod._follow_the_lever(conn)
    held = slots_mod.SLOTS.acquire(_stopped)
    return _ResumedLeg(True, held, held)


#: Traces this process is starting a detached resume for, so two calls for one card start one
#: leg. The status check below answers a call that comes after the claim; this answers one
#: that comes before it.
_RESUMING: set[str] = set()
_RESUMING_GUARD = threading.Lock()


def resume_in_the_background(conn: sqlite3.Connection, trace_id: str, *,
                             here: bool = False, db_path=None) -> bool:
    """Continue a decided subagent card WITHOUT waiting for the leg. The approvals route's.

    False when there is nothing to start — the run is not parked on a card, cannot be
    resumed, or a resume of it is already starting here — and the caller answers moot. In the
    room lane the room runs the leg and the door follows it to deliver the leg's end; on a
    host a thread runs it, with `deliver_leg` as its finish. Either way `resume_run` claims
    through `replay.claim_resume`'s compare-and-swap, and a leg that did not win the claim
    ran nothing and delivers nothing — the winner's own caller delivers the leg.
    """
    from core.agent.loop import resume as resume_mod
    from core.security import capability as capability_mod
    from core.security import turn as turn_mod
    from core.agent.subagents.delivery import deliver_leg
    from core.agent.subagents.follower import follow_in_the_room

    path = db_path or migrations.db_path()
    row = conn.execute("SELECT status, parent_trace_id, parent_span_id, depth, conversation_id "
                       "FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    if row is None or row["status"] not in cancel_mod.PARKED:
        return False
    if not replay_mod.plan_resume(conn, trace_id, sending_refused=here).resumable:
        return False
    with _RESUMING_GUARD:
        if trace_id in _RESUMING:
            return False
        _RESUMING.add(trace_id)
    # RE-MINTED FOR THIS LEG, THE SAME WAY A RESUME IS: the console is trusted to name
    # this subagent's own lineage from its own database, stated here rather than left for
    # the gateway to recall — which would not survive a restart or outlive 20 minutes, the
    # exact window a parked task can sit past.
    try:
        capability = turn_mod.begin_turn(
            trace_id, parent_trace_id=row["parent_trace_id"] or "",
            parent_span_id=row["parent_span_id"] or "", depth=row["depth"] or 0,
            scope=kept_scope(conn, trace_id, required=True),
            session_id=row["conversation_id"] or "")
    except turn_mod.MintRefused:
        # NOT MINTED, NOT RESUMED: the leg stays parked and can be tapped again.
        with _RESUMING_GUARD:
            _RESUMING.discard(trace_id)
        raise
    if cell_client.configured():
        try:
            try:
                cell_client.post_resume(trace_id, here=here, capability=capability)
            except cell_client.CellUnavailable:
                # NO ANSWER IS NO AGENT: no valid HTTP response was read, so the
                # room never took the turn — the grant is ours to end.
                turn_mod.end_turn(trace_id)
                raise
            except (cell_client.CellRefused, http.client.IncompleteRead, ValueError):
                # THE ROOM ANSWERED: a broken read, a refused body or one that would
                # not parse means the leg may already be running — the grant stays.
                raise
            except BaseException:
                turn_mod.end_turn(trace_id)     # never taken: the grant is ours
                raise
            follow_in_the_room(path, trace_id, after_the_pause=True)
        finally:
            with _RESUMING_GUARD:
                _RESUMING.discard(trace_id)
        return True

    def _work() -> None:

        try:
            with contextlib.closing(_connect(path)) as own:
                with capability_mod.use(capability):
                    outcome = asyncio.run(resume_mod.resume_run(own, trace_id, here=here))
                lost = (getattr(outcome, "stopped_underneath", False)
                        or getattr(outcome, "superseded_underneath", False))
                if not lost:
                    deliver_leg(own, outcome)
        finally:
            if capability:
                turn_mod.end_turn(trace_id)
            with _RESUMING_GUARD:
                _RESUMING.discard(trace_id)

    threading.Thread(target=_work, name=f"resume-{trace_id[:8]}", daemon=True).start()
    return True


_STATE_WORDS = {"queued": "queued", "running": "running",
                "needs_approval": "waiting for you", "needs_spec": "waiting for you"}


def background_line(conn: sqlite3.Connection, conversation_id: str | None, *,
                    now: int | None = None) -> str:
    """One line for the next turn: what this conversation's background tasks are doing.

    "Background: 1 running — 'research X' (4 min)". Empty when none is live. NOT PART OF THE
    FIXED PROMPT — it rides after the question, like retrieval's suffix, so a conversation's
    cached prefix does not move when a task starts or ends.
    """
    if not conversation_id or not schema_ready(conn):
        return ""
    rows = conn.execute(
        "SELECT title, status, COALESCE(began_ms, started_ts) AS since FROM runs "
        "WHERE conversation_id = ? AND parent_trace_id IS NOT NULL "
        "AND status IN ('queued', 'running', 'needs_approval', 'needs_spec') "
        "ORDER BY started_ts", (conversation_id,)).fetchall()
    if not rows:
        return ""
    clock = now if now is not None else now_ms()
    groups: dict[str, list[str]] = {}
    for row in rows:
        minutes = max(0, int((clock - int(row["since"] or clock)) / 60_000))
        groups.setdefault(_STATE_WORDS.get(row["status"], row["status"]), []).append(
            f"'{row['title'] or 'a task'}' ({minutes} min)")
    return "Background: " + "; ".join(
        f"{len(items)} {state} — {', '.join(items)}" for state, items in groups.items())
