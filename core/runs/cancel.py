"""Stopping a run: one verb for every state a run can still be stopped in.

The request is a column on `runs`, since the run is often in another process. `request()` decides by
`runs.status`, never `ended_ts` (every pause stamps it): UNSETTLED (`queued`, `running`) records the request
and the run stops at its next boundary; PARKED (`needs_approval`, `needs_spec`) ends the run in one
transaction as a deny does (`approvals.close_paused_run`), with no decision tag, so it cannot resume; anything
else is over (`CancelRefused`). In flight, the watcher (`core/runs/stopwatch.py`) cuts commands, rooms and
model calls (a cut model call keeps its reservation). Not cut: an approved call executing under a ticket, a
command in its own session, gateway calls (bounded by `max_wall_clock_s`). `finish_run` records a stopped run
as `cancelled`, never ok or waiting; `replay.claim_resume` clears a stop only in its own compare-and-swap.
Cancelled is not failed.
"""

from __future__ import annotations

import sqlite3

from core.db.run_stop import (
    CARD_VIA, HELD_PLAN, PARKED, PLAN_REJECTED, PLAN_REJECTED_SAYS, STATUS, close_cards,
    stopped_while_waiting
)
from core.types import now_ms

__all__ = ["request", "requested", "clear", "STOPPED_WITH_THE_AGENT_AWAY", "close_cards", "stopped_while_waiting",
           "stopped_underneath_a_dead_process", "settle_orphaned_stop", "settle_unstarted",
           "stopped_before_it_started", "STATUS", "UNSETTLED", "PARKED", "CARD_VIA",
           "PLAN_REJECTED", "CancelRefused", "BY_RESTART", "RESTARTED", "RESTARTING", "REFUSED_RESTARTING", "stop_for_restart", "restarted_underneath"]

#: The statuses a run is still going in, so the ones a stop can reach. The status, never `ended_ts`: every
#: pause stamps it (as `core/runs/inflight.py` reads liveness). `core/views/reads/trace.py` imports this spelling.
UNSETTLED = ("queued", "running")

#: `STATUS`, `PARKED`, `CARD_VIA`, `stopped_while_waiting` and `close_cards` live in `core.db.run_stop`
#: (`core.db.events` needs them); re-exported here for `__all__`.


#: Told when Stop lands on a going run whose agent does not answer: the stop is saved and ends the run at its
#: next boundary, or a restart's sweep closes it (`settle_orphaned_stop`).
STOPPED_WITH_THE_AGENT_AWAY = ("The agent is not answering right now, so it cannot hear Stop yet. Your stop is saved: the run ends as stopped as soon as the agent is back.")


#: `runs.cancel_requested_by` on a run the agent's drain stopped: an update restarted it, the owner did not (`runbus.drain`).
BY_RESTART = "restart"
#: What a run the drain stopped says, as `stopfacts.words` puts it in place of "Stopped.".
RESTARTED = "Stopped: the assistant restarted for an update."
#: The reason on a turn, task or resume the agent refused while it drained, beside `REFUSED_RESTARTING`; `frontend/src/contract/wire.ts` names it.
RESTARTING = "restarting"
REFUSED_RESTARTING = ("The assistant is restarting for an update, so this did not start and nothing ran. "
                      "Send it again in a minute.")


class CancelRefused(Exception):
    """The run cannot be cancelled — it does not exist, or it already ended."""


def _marks(statuses: tuple[str, ...]) -> str:
    return ",".join("?" * len(statuses))


def stopped_underneath_a_dead_process() -> str:
    """What an UNSETTLED run says when `settle_orphaned_stop` closes it: a stop landed, and its process died
    before it could read `requested()`."""
    return ("Stopped by you; the process running it did not survive to see the request, so "
           "the recovery sweep closed it instead. What it had already done is in the event "
           "log.")


def restarted_underneath() -> str:
    """What an UNSETTLED run the drain stopped says when `settle_orphaned_stop` closes it: the restart ended the process before the run
    reached a step where it could stop."""
    return (f"{RESTARTED} It was still inside a step when the restart ended it, so the recovery sweep closed it; "
            "what it had already done is in the event log.")


def stop_for_restart(conn: sqlite3.Connection, trace_id: str) -> bool:
    """The drain's Stop: the request a running run reads at its next step boundary, stamped `BY_RESTART`. A CAS on UNSETTLED alone, so
    a run that parked in the gap keeps its card (a pause survives a restart), and a stop already on the row stays the owner's."""
    with conn:
        applied = conn.execute(
            "UPDATE runs SET cancel_requested_ms = ?, cancel_requested_by = ? "
            f"WHERE trace_id = ? AND cancel_requested_ms IS NULL AND status IN ({_marks(UNSETTLED)})",
            (now_ms(), BY_RESTART, trace_id, *UNSETTLED)).rowcount
    return bool(applied)


def settle_orphaned_stop(conn: sqlite3.Connection, trace_id: str) -> bool:
    """The recovery-sweep half of a stop: close an UNSETTLED row carrying a request nobody is left to honour.

    Called by serve's startup sweep (`core.cli.runs._sweep_on_start`, the `core.agent.loop.reap` reapers, before
    they record `abandoned`) and `core.jobs.scheduler.daemon.recover` (before `replay.plan_resume`). A CAS: only a
    row still UNSETTLED with the request on it is closed. Returns whether this call closed it.
    """
    with conn:
        # A restart's stop says the restart, never "Stopped by you".
        applied = conn.execute(
            "UPDATE runs SET status = ?, ended_ts = COALESCE(ended_ts, ?), "
            "output = CASE WHEN cancel_requested_by = ? THEN ? ELSE ? END "
            f"WHERE trace_id = ? AND status IN ({_marks(UNSETTLED)}) "
            "AND cancel_requested_ms IS NOT NULL",
            (STATUS, now_ms(), BY_RESTART, restarted_underneath(), stopped_underneath_a_dead_process(), trace_id, *UNSETTLED),
        ).rowcount
    return bool(applied)


def request(conn: sqlite3.Connection, trace_id: str, *, by: str = "owner",
            reason: str | None = None, plan_rejected: bool = False) -> dict:
    """Stop a run in any state that is not over, and every subagent it started. Idempotent.

    `reason` is the clause a parked run's closing sentence carries. Refuses a run already ended, naming its
    status. `plan_rejected` is the plan card's Reject (`PLAN_REJECTED`): a run held on its plan (`needs_spec`)
    says "Plan rejected. Nothing ran." instead; any other run is stopped as without it.

    The children are walked after the parent's own stop, with this verb. A parent already ended refuses before
    the walk: its subagents are stopped from their own nodes.
    """
    answer = _request_one(conn, trace_id, by=by, reason=reason, plan_rejected=plan_rejected)
    # A subagent stopped from its own node while it waits for a slot closes now (no row for any other run).
    settle_unstarted(conn, trace_id)
    _stop_the_children(conn, trace_id, by=by, reason=reason)
    return answer


def _stop_the_children(conn: sqlite3.Connection, parent_trace_id: str, *, by: str,
                       reason: str | None) -> None:
    """Every unsettled or parked run whose parent is this one.

    Nothing writes `cancelled` onto a queued child, since `start_run`'s UPSERT (`core/db/events.py`) would
    reset it to `running`; the exception is `settle_unstarted`, for a queued child no thread has committed to
    start.
    """
    from core.runs.subagent_rows import schema_ready

    if not schema_ready(conn):
        return            # a database without the parent link has no children to walk
    live = (*UNSETTLED, *PARKED)
    children = [row["trace_id"] for row in conn.execute(
        f"SELECT trace_id FROM runs WHERE parent_trace_id = ? AND status IN ({_marks(live)})",
        (parent_trace_id, *live)).fetchall()]
    for child in children:
        try:
            _request_one(conn, child, by=by, reason=reason)
        except CancelRefused:
            continue  # it settled between the read and the stop; nothing left to end
        settle_unstarted(conn, child)


def stopped_before_it_started() -> str:
    """What a subagent stopped while it was still queued says, on its row and in its report."""
    return "Stopped by you before it started; nothing it was asked to do has run."


def settle_unstarted(conn: sqlite3.Connection, trace_id: str) -> bool:
    """Close a queued subagent that carries a stop and that no thread has begun. A CAS.

    `began_ms IS NULL` is the licence (migration 092): the worker sets it in the swap that commits to running,
    which requires no stop, so exactly one side wins. Returns whether this call closed it.
    """
    from core.runs.subagent_rows import schema_ready

    if not schema_ready(conn):
        return False
    with conn:
        applied = conn.execute(
            "UPDATE runs SET status = ?, ended_ts = COALESCE(ended_ts, ?), "
            "output = COALESCE(output, ?) "
            "WHERE trace_id = ? AND status = 'queued' AND cancel_requested_ms IS NOT NULL "
            "AND began_ms IS NULL AND parent_trace_id IS NOT NULL",
            (STATUS, now_ms(), stopped_before_it_started(), trace_id)).rowcount
    return bool(applied)


def _request_one(conn: sqlite3.Connection, trace_id: str, *, by: str,
                 reason: str | None, plan_rejected: bool = False) -> dict:
    """`request` for one run, without the walk: the primitive every child is stopped with."""
    row = conn.execute(
        "SELECT status, cancel_requested_ms FROM runs WHERE trace_id = ?",
        (trace_id,),
    ).fetchone()
    if row is None:
        raise CancelRefused(f"no run {trace_id}")
    if row["status"] in PARKED:
        # The status decides what a Reject means: another pause, or a run that moved on, is stopped as a stop.
        return _end_parked(conn, trace_id, by=by, reason=reason,
                           plan_rejected=plan_rejected and row["status"] == HELD_PLAN)
    if row["status"] not in UNSETTLED:
        raise CancelRefused(
            f"that run already finished ({row['status']}) — there is nothing left to stop")

    if row["cancel_requested_ms"]:
        # Already asked: not an error, a double tap.
        return {"trace_id": trace_id, "requested_ms": row["cancel_requested_ms"],
                "already": True}

    stamp = now_ms()
    with conn:
        applied = conn.execute(
            "UPDATE runs SET cancel_requested_ms = ?, cancel_requested_by = ? "
            "WHERE trace_id = ? AND cancel_requested_ms IS NULL "
            f"AND status IN ({_marks(UNSETTLED)})",
            (stamp, by, trace_id, *UNSETTLED),
        ).rowcount
    if not applied:
        # The row moved between the read and the write: ask again, so the answer fits its new state.
        return _request_one(conn, trace_id, by=by, reason=reason, plan_rejected=plan_rejected)
    return {"trace_id": trace_id, "requested_ms": stamp, "already": False}


def _end_parked(conn: sqlite3.Connection, trace_id: str, *, by: str,
                reason: str | None, plan_rejected: bool = False) -> dict:
    """The PARKED arm of `request`: the run ends here, through `approvals.close_paused_run`.

    `plan_rejected` is compare-and-swapped on the held-plan status alone: a run that left it in the gap closes
    as a plain stop (the retry below), never under the plan's sentence."""
    # Deferred: `core/db/events.py`, `core/views/reads/trace.py` and `core/agent/loop/replay.py` import this module at
    # load, and `approvals` is not a leaf.
    from core.security import approvals as approvals_mod

    said = PLAN_REJECTED_SAYS if plan_rejected else stopped_while_waiting(reason)
    parked = (HELD_PLAN,) if plan_rejected else PARKED
    stamp = now_ms()

    def _the_stop(c: sqlite3.Connection) -> None:
        # An earlier request on the row is kept, not moved: the first press is the fact.
        c.execute(
            "UPDATE runs SET cancel_requested_ms = COALESCE(cancel_requested_ms, ?), "
            "cancel_requested_by = COALESCE(cancel_requested_by, ?) WHERE trace_id = ?",
            (stamp, by, trace_id))
        close_cards(c, trace_id, by=by, said=said, stamp=stamp)

    if approvals_mod.close_paused_run(conn, trace_id, said, STATUS, parked=parked,
                                      then=_the_stop) is None:
        # It left `parked` between the read and the close — resumed, or closed by a decision.
        return _request_one(conn, trace_id, by=by, reason=reason, plan_rejected=plan_rejected)
    row = conn.execute("SELECT cancel_requested_ms FROM runs WHERE trace_id = ?",
                       (trace_id,)).fetchone()
    return {"trace_id": trace_id, "requested_ms": row["cancel_requested_ms"], "already": False}


def requested(conn: sqlite3.Connection, trace_id: str) -> bool:
    """Has this run been asked to stop? One primary-key lookup; a database error surfaces."""
    row = conn.execute(
        "SELECT cancel_requested_ms FROM runs WHERE trace_id = ?", (trace_id,)
    ).fetchone()
    return bool(row and row["cancel_requested_ms"])


def clear(conn: sqlite3.Connection, trace_id: str) -> None:
    """Forget the request. A resume does not call this: `replay.claim_resume` clears it in its own
    compare-and-swap, so no fresh stop is wiped.
    """
    with conn:
        conn.execute(
            "UPDATE runs SET cancel_requested_ms = NULL, cancel_requested_by = NULL "
            "WHERE trace_id = ?",
            (trace_id,),
        )
