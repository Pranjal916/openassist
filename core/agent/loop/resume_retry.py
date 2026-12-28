"""An approval decided but not carried on is not lost: its resume is tried again.

If the sentinel or room is unreachable after a tap, the decision stands and the run stays paused, with no
way to tap again. This retries on a thread with growing waits, until a leg takes the run, the run stops
waiting on that call, or the waits run out and the bubble says so. `on_boot` restarts it from the rows.

A row is not a decision: the room can write approvals, runs and checkpoints. No leg starts unless
`plan_resume` says resumable, which, where the console holds the key, verifies `decided_mac`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3
import threading

from core.clients import cell as cell_client
from core.db import migrate as migrations
from core.agent.loop import relay as relay_mod
from core.agent.loop import replay as replay_mod
from core.security import approvals as approvals_mod
from core.security import turn as turn_mod
from core.sessions import store as sessions_mod
from core.agent.subagents import tasks as subagents_mod
from core.types import now_ms

__all__ = ["WAITS_S", "RECENT_MS", "keep_trying", "on_boot", "stop", "the_run_is_waiting", "WAITING", "GAVE_UP"]

log = logging.getLogger(__name__)

#: Waits before each try: a restarting sentinel is back within a minute; a down one is asked every five minutes for two hours.
WAITS_S: tuple[float, ...] = (5.0, 15.0, 30.0, 60.0, 120.0, *([300.0] * 24))

#: A restart carries on only the approvals given inside the retry's own window and a little more: one older than that is a decision the owner no longer has in mind.
RECENT_MS = int((sum(WAITS_S) + 3600) * 1000)

#: What the pause bubble says while the retry runs, and when it has stopped.
WAITING = ("You approved this, and the run is still paused: {why}, so nothing ran yet. This tries again by itself and carries on as soon as {back} is back.")
GAVE_UP = ("You approved this, and the run is still paused: it could not be carried on and it has stopped trying. Nothing ran. Send a message in this chat to close it.")

_TRYING: set[str] = set()
_TRYING_LOCK = threading.Lock()
_STOPPED = threading.Event()


def the_run_is_waiting(conn: sqlite3.Connection, trace_id: str, span_id: str) -> bool:
    """Is the run still paused on the approved call with no leg, and does this process's key vouch for the approval?

    The second half is `plan_resume`; a plan that cannot be made is no decision, and nothing here may die of a row."""
    if not any(row["span_id"] == span_id for row in approvals_mod.approved_unresumed(conn, trace_id)):
        return False
    try:
        return bool(replay_mod.plan_resume(conn, trace_id).resumable)
    except Exception as exc:                     # noqa: BLE001 -- sqlite3.Error, or a ValueError from a row the room wrote: no plan is no decision
        log.info("the plan to resume %s could not be made, so the run is not waiting: %s: %s", trace_id, type(exc).__name__, exc)
        return False


def _words(db_path, trace_id: str, text: str) -> None:
    """Say it where the owner reads the run: the pause bubble, still a pause so a leg that does start answers in its place (`sessions.answer_in_place`)."""
    with contextlib.suppress(sqlite3.Error), contextlib.closing(migrations.connect(db_path)) as conn:
        sessions_mod.settle_turn(conn, trace_id, text, "needs_approval")


def keep_trying(db_path, trace_id: str, span_id: str, *, waits: tuple[float, ...] | None = None) -> bool:
    """Start the retry for this run, one per run in this process. False when one is already going."""
    with _TRYING_LOCK:
        if trace_id in _TRYING:
            return False
        _TRYING.add(trace_id)
    try:
        threading.Thread(target=_loop, args=(db_path, trace_id, span_id, WAITS_S if waits is None else waits), name=f"resume-retry-{trace_id[:8]}", daemon=True).start()
    except Exception as exc:                     # noqa: BLE001 -- no thread to be had: the run is not marked as being retried, and the caller says so
        with _TRYING_LOCK:
            _TRYING.discard(trace_id)
        log.warning("the retry of %s's resume could not start: %s: %s", trace_id, type(exc).__name__, exc)
        return False
    return True


def stop() -> None:
    """End every retry now and wait for it: a process that is going down, and a test that has finished with its own. A retry stopped says nothing and writes nothing."""
    _STOPPED.set()
    try:
        for thread in [t for t in threading.enumerate() if t.name.startswith("resume-retry-")]:
            thread.join(10)
    finally:
        _STOPPED.clear()


def _loop(db_path, trace_id: str, span_id: str, waits: tuple[float, ...]) -> None:
    try:
        for wait in waits:
            if _STOPPED.wait(wait):
                return
            with contextlib.closing(migrations.connect(db_path)) as conn:
                if not the_run_is_waiting(conn, trace_id, span_id):
                    return                       # a leg has it, the run moved on or ended, or a message closed it: nothing left to carry on
            try:
                asyncio.run(relay_mod.resume_taken(db_path, trace_id, finish=_the_answer(trace_id)))
                return                           # a leg took the run (or ended before it could: the row says how)
            except relay_mod.ResumeInFlight:
                return
            except turn_mod.MintUnavailable as exc:
                log.info("resume of %s still cannot start: %s: %s", trace_id, type(exc).__name__, exc)       # the sentinel is down: the very case this waits out
            except turn_mod.MintRefused as exc:
                # A refusal is an answer, not an outage: the retry stops, and the bubble stops promising one.
                log.info("resume of %s was refused, so it is not tried again: %s: %s", trace_id, type(exc).__name__, exc)
                _gave_up(db_path, trace_id, span_id)
                return
            except cell_client.CellRefused as exc:
                # Only a 409 is the agent's answer; other HTTP errors and broken bodies are the outage this waits out.
                if exc.status == 409:
                    log.info("resume of %s was refused, so it is not tried again: %s: %s", trace_id, type(exc).__name__, exc)
                    _gave_up(db_path, trace_id, span_id)
                    return
                log.info("resume of %s still cannot start: %s: %s", trace_id, type(exc).__name__, exc)
            except Exception as exc:             # noqa: BLE001 -- still cannot start; ask again after the next wait
                log.info("resume of %s still cannot start: %s: %s", trace_id, type(exc).__name__, exc)
        _gave_up(db_path, trace_id, span_id)
    except Exception:                            # noqa: BLE001
        log.warning("the retry of %s's resume failed", trace_id, exc_info=True)
    finally:
        with _TRYING_LOCK:
            _TRYING.discard(trace_id)


def _gave_up(db_path, trace_id: str, span_id: str) -> None:
    """The retry has stopped and the run is still paused on the call: the bubble says that, in place of the promise it made."""
    with contextlib.closing(migrations.connect(db_path)) as conn:
        if the_run_is_waiting(conn, trace_id, span_id):
            _words(db_path, trace_id, GAVE_UP)


def _the_answer(trace_id: str):
    def finish(conn, outcome) -> dict:
        sessions_mod.record_outcome(conn, trace_id, outcome, deliver_leg=subagents_mod.deliver_leg)
        # THE CARDS THE FRAME CARRIES ARE THE DOOR'S (`approvals_mod.waiting_cards`), as on a tapped resume.
        return {"approvals": approvals_mod.waiting_cards(conn, trace_id) if outcome.status == "needs_approval" else []}
    return finish


def on_boot(conn: sqlite3.Connection, db_path, *, waits: tuple[float, ...] | None = None) -> list[str]:
    """The door's start: every approved card whose run is still paused on its call gets its retry again. Answers the traces it started one for."""
    started = []
    for row in approvals_mod.approved_unresumed(conn, since_ms=now_ms() - RECENT_MS):
        if not the_run_is_waiting(conn, row["trace_id"], row["span_id"]):
            continue                             # a row the key does not vouch for: the room's to write, and nothing here acts on it
        if keep_trying(db_path, row["trace_id"], row["span_id"], waits=waits or (2.0, *WAITS_S)):
            started.append(row["trace_id"])
    return started
