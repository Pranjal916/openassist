"""The door follows a subagent's trace and delivers its leg when it ends; on the door's own
boot, re-attach to every live one and deliver whatever nobody did. A foreground turn the room
was running when the door restarted is followed the same way, and its answer written into its
thread (`answer_the_thread`).

Split out of `core/agent/subagents/tasks.py` past its 600-line ceiling
(the module-size limit). Needs `core.agent.subagents.delivery.deliver_leg`,
imported at module level: `delivery` does not need anything back from here, so there is no
cycle to defer. `core.agent.loop.relay` and `core.agent.loop.runbus` are deferred to inside
`follow_in_the_room`, and `core.agent.loop.reap` to inside `on_door_boot`: all three reach
`core.agent.subagents.tasks`, which imports this module.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import logging
import sqlite3
import threading

from core.runs import cancel as cancel_mod
from core.sessions import store as sessions_mod
from core.agent.subagents import followup as followup_mod
from core.agent.subagents.delivery import deliver_leg
from core.agent.subagents._shared import KIND, _CATCH_UP_MS, _FOLLOWER_PATIENCE_S, _connect
from core.types import now_ms
from core.agent.loop.outcome import RunOutcome
from core.db import migrate as migrations
from core.clients import cell as cell_client
from core.agent.loop import replay as replay_mod
from core.security import turn as turn_mod

__all__ = ["follow_in_the_room", "on_door_boot"]

logger = logging.getLogger(__name__)

_FOLLOWING: set[str] = set()
_FOLLOWING_GUARD = threading.Lock()


def _outcome_from_the_row(conn: sqlite3.Connection, trace_id: str):

    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                       (trace_id,)).fetchone()
    return RunOutcome(trace_id=trace_id, status=(row["status"] if row else "error") or "error",
                      output=(row["output"] if row else "") or "")


#: A foreground turn's answer is in its thread when an assistant row of its own, one that is not a pause, is.
_ANSWERED = ("EXISTS (SELECT 1 FROM messages m WHERE m.trace_id = r.trace_id AND m.role = 'assistant' "
             "AND m.kind IS NULL AND (m.status IS NULL OR m.status NOT IN ("
             + ",".join("?" * len(cancel_mod.PARKED)) + ")))")


#: One writer of a foreground answer at a time: the boot pass and a follower can both reach a turn that ends between them, and each checks
#: before it writes. Both are threads of the door, so a lock in this process is the whole of it.
_ANSWERING = threading.Lock()


def answer_the_thread(conn: sqlite3.Connection, outcome) -> dict:
    """The `finish` of a foreground turn the door did not start (it restarted since): the answer goes into the thread through
    `sessions.record_outcome`, once, under the question the run was started for (the owner may have moved on since). A turn already
    answered, or not over, writes nothing. `{"answered": True}` says this call wrote it."""
    trace_id = outcome.trace_id
    with _ANSWERING:
        answered = conn.execute(f"SELECT {_ANSWERED} AS yes FROM runs r WHERE r.trace_id = ?",
                                (*cancel_mod.PARKED, trace_id)).fetchone()
        if answered is None or answered["yes"] or outcome.status in cancel_mod.UNSETTLED:
            return {}
        sessions_mod.record_outcome(conn, trace_id, outcome, under_its_question=True, deliver_leg=deliver_leg)
    return {"answered": True}


def follow_in_the_room(db_path, trace_id: str, *, after_the_pause: bool = False,
                       finish=deliver_leg) -> bool:
    """Follow a run the room is running, and write its ending when it ends: a subagent's leg
    (`deliver_leg`) or, for a foreground turn, its answer (`answer_the_thread`). The door's.

    ONE FOLLOWER PER TRACE in this process — a relayed `subagent` frame and the boot re-attach
    can both ask for the same one, and two would race to deliver. Returns whether this call
    started it. The frames are republished into the door's own ring on the way past, so a
    browser following the subagent reads it from here like any other run.
    """
    # lazy: `core.agent.loop.relay` reaches `core.agent.loop.runbus`, which reaches
    # `core.agent.subagents.tasks`, which reaches this module — a module-level edge here closes
    # that loop<->subagents cycle.
    from core.agent.loop import relay as relay_mod
    from core.agent.loop import runbus as runbus_mod

    with _FOLLOWING_GUARD:
        if trace_id in _FOLLOWING:
            return False
        _FOLLOWING.add(trace_id)
    if after_the_pause:
        # THE DECISION THAT LIFTED THIS PAUSE, read back on the door's own
        # connection the same way `relay.resume_in_the_room` does — a subagent's follower
        # is the door's other reopen path, and a browser watching its card resume deserves
        # the same account of what was decided.

        with contextlib.closing(_connect(db_path)) as conn:
            decision = replay_mod.latest_decision(conn, trace_id)
        runbus_mod.reopen(trace_id, decision=decision)
    else:
        runbus_mod.register(trace_id)

    def _work() -> None:
        future: concurrent.futures.Future = concurrent.futures.Future()
        try:
            try:
                # AN ENDING WHILE THE ROW STILL RUNS IS NOT THIS LEG'S: ridden past, so a
                # stray `done` — a losing resume elsewhere — cannot end the follower of the
                # leg that won.
                asyncio.run(relay_mod._relay(db_path, trace_id, finish, future,
                                             after_the_pause=after_the_pause,
                                             still_running=lambda: _unsettled(db_path,
                                                                              trace_id),
                                             patience_s=_FOLLOWER_PATIENCE_S))
            except Exception:                                                 # noqa: BLE001
                # THE ROOM WENT AWAY MID-TASK. Its boot reaps the row `abandoned`, and the
                # row is what this waits for — never the absence of a frame.
                relay_mod._reconcile(db_path, trace_id, finish, future, relay_mod.STOPPED_ANSWERING,
                                     patience_s=_FOLLOWER_PATIENCE_S)
            # AN `error` FRAME CALLS NO `finish` in the relay: the room's own failure is
            # passed through as it came. Asked once more from the row; idempotent.
            with contextlib.closing(_connect(db_path)) as conn:
                finish(conn, _outcome_from_the_row(conn, trace_id))
        except Exception:                                                 # noqa: BLE001
            logger.warning("the follower of task %s failed; its leg may not have been delivered", trace_id, exc_info=True)
        finally:
            # ENDS WHATEVER CAPABILITY THIS TRACE HELD, with the standing bearer — a no-op
            # for a trace nothing was minted for. A spawn made in the agent ends none of its
            # own (`_start_on_this_process` skips `/turns/end` there: the agent role is not
            # granted it), so for those this is the ender; where this process is the console
            # the spawn path's `after` ended it already. It is also the retry/escalation
            # path's own ender: it mints with the console's token before `cell_client.
            # post_turn` and has no other settle hook to end it from.
            with contextlib.suppress(Exception):
                turn_mod.end_turn(trace_id)
            with _FOLLOWING_GUARD:
                _FOLLOWING.discard(trace_id)

    threading.Thread(target=_work, name=f"subagent-{trace_id[:8]}", daemon=True).start()
    return True


def _unsettled(db_path, trace_id: str) -> bool:
    """Does the run's row still say `queued`/`running`? False when it cannot be read: the
    follower then takes the frame as the ending, as every relay does."""
    try:
        with contextlib.closing(_connect(db_path)) as conn:
            row = conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                               (trace_id,)).fetchone()
    except sqlite3.Error:
        return False
    return row is not None and row["status"] in cancel_mod.UNSETTLED


def on_door_boot(conn: sqlite3.Connection, db_path=None) -> dict:
    """The door's boot: re-attach to every live run the room has, and deliver what nobody did.

    With a room: a follower per run still `queued`/`running` — unsettled, not "live or parked": a
    parked one needs no follower until it is decided. A subagent's follower delivers its leg, a
    foreground turn's writes its answer into the thread. Without a room this process WAS the room, so
    its unsettled subagent rows are orphans and are reaped here. Either way, every settled leg in the
    last day with no row in the thread is delivered, on a thread of its own so a deferral cannot hold
    the boot — that is what turns a restart into one "lost" report rather than silence — and so is
    every foreground turn that ended in that window with no answer under its question (`answered`).
    Last, every conversation where a parent's follow-up waited for the chat is claimed again (`waiting`,
    `followup.at_the_door_boot`), once the room answers.
    """
    # lazy: `core.agent.loop.reap` reaches `core.agent.subagents.tasks`, which imports this module —
    # a module-level edge here closes that loop<->subagents cycle.
    from core.agent.loop import reap as reap_mod

    path = db_path or migrations.db_path()
    followed: list[str] = []
    reaped: list[str] = []
    if cell_client.configured():
        for row in conn.execute(
                "SELECT trace_id, resumed_count, parent_trace_id FROM runs "
                "WHERE status IN ('queued', 'running') "
                "AND (parent_trace_id IS NOT NULL OR conversation_id IS NOT NULL)").fetchall():
            finish = deliver_leg if row["parent_trace_id"] else answer_the_thread
            if follow_in_the_room(path, row["trace_id"], finish=finish,
                                  after_the_pause=int(row["resumed_count"] or 0) > 0):
                followed.append(row["trace_id"])
    else:
        reaped = reap_mod.reap_orphans(conn, subagents_only=True)

    owed = [row["trace_id"] for row in conn.execute(
        "SELECT r.trace_id FROM runs r WHERE r.parent_trace_id IS NOT NULL "
        "AND r.status NOT IN ('queued', 'running') AND r.conversation_id IS NOT NULL "
        "AND COALESCE(r.ended_ts, r.started_ts) >= ? "
        "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.trace_id = r.trace_id AND m.kind = ? "
        "                AND m.leg = r.resumed_count)",
        (now_ms() - _CATCH_UP_MS, KIND)).fetchall()]
    if owed:
        def _catch_up() -> None:
            # A DATABASE THAT GOES WHILE THIS OPENS IT (the process is going down) HAS NOTHING TO DELIVER TO: what is owed stays owed, because `owed` is read from the rows, and the next boot finds it again.
            try:
                own = _connect(path)
            except sqlite3.Error:
                logger.warning("the catch-up of %d owed task reports could not open the database; the next boot tries again", len(owed), exc_info=True)
                return
            with contextlib.closing(own):
                for trace_id in owed:
                    with contextlib.suppress(Exception):
                        deliver_leg(own, _outcome_from_the_row(own, trace_id))

        threading.Thread(target=_catch_up, name="subagent-catch-up", daemon=True).start()
    return {"followed": followed, "reaped": reaped, "owed": owed,
            "answered": _answer_the_unanswered(conn),
            "waiting": followup_mod.at_the_door_boot(conn, path)}


def _answer_the_unanswered(conn: sqlite3.Connection) -> list[str]:
    """Write the answer of every foreground turn that ended in the catch-up window with none in its thread: the console restarted while
    the room finished it. Terminal runs only, started from a question still in a conversation that still exists; a pause with no bubble
    stays on the Approvals page. Returns the turns it wrote, not the turns it tried."""
    ended = (*cancel_mod.UNSETTLED, *cancel_mod.PARKED)
    rows = conn.execute(
        f"SELECT r.trace_id FROM runs r WHERE r.parent_trace_id IS NULL "
        f"AND r.conversation_id IS NOT NULL AND r.status NOT IN ({','.join('?' * len(ended))}) "
        f"AND COALESCE(r.ended_ts, r.started_ts) >= ? "
        f"AND EXISTS (SELECT 1 FROM messages q WHERE q.id = r.anchor_message_id AND q.session_id = r.conversation_id) "
        f"AND NOT {_ANSWERED}",
        (*ended, now_ms() - _CATCH_UP_MS, *cancel_mod.PARKED)).fetchall()
    wrote = []
    for row in rows:
        with contextlib.suppress(sqlite3.Error):
            if answer_the_thread(conn, _outcome_from_the_row(conn, row["trace_id"])):
                wrote.append(row["trace_id"])
    return wrote
