"""The door's half of a turn that runs in the room.

The same contract as `runbus.launch`: a future and a topic. A pull: the room publishes into its own ring
and the door reads it back over one long request, so the transcript comes from durable state. The door
owns the transcript, audit ingest, pending approvals and cost (the room runs `finish=None`): two writers
of one transcript is how half of one gets written. Frame names live in `runbus`.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import logging
import threading
import time

from core.agent.loop import compacting as compacting_mod
from core.agent.loop import runbus as runbus_mod
from core.agent.loop.outcome import RunOutcome
from core.types import Caps
from core.clients import cell as cell_client
from core.db import migrate as migrations
from core.agent.loop import reap as reap_mod
from core.agent.loop import resume as resume_mod
from core.agent.subagents import tasks as subagents_mod
from core.agent.loop import replay as replay_mod
from core.security import capability as capability_mod
from core.security import gateway_client
from core.security import rails
from core.security import turn as turn_mod
from core.runs import cancel as cancel_mod
from core.runs import kept as kept_mod
from core.jobs.scheduler import outcomes as outcomes_mod
from core.sessions import store as sessions_mod

_log = logging.getLogger(__name__)

__all__ = ["launch_in_the_room", "resume_in_the_room", "resume_anywhere", "resume_taken",
           "run_job_in_the_room", "ResumeInFlight", "leg_in_flight"]


class ResumeInFlight(RuntimeError):
    """A leg of this run is already being started or is going: a second one is refused before it mints or asks the room for anything."""


#: The runs this process has a leg for, from a resume's acceptance until its thread ends: the one claim on
#: a resume. Two taps would each mint, and `/turns/begin` replaces the live capability, cutting the first
#: leg's bearer. Atomic under the lock, released in the leg's `finally` or on failure to start.
_RESUMING: set[str] = set()
_RESUMING_LOCK = threading.Lock()


def _claim_the_leg(trace_id: str) -> None:
    with _RESUMING_LOCK:
        if trace_id in _RESUMING:
            raise ResumeInFlight(f"a leg of {trace_id} is already being started")
        _RESUMING.add(trace_id)


def _let_go_of_the_leg(trace_id: str) -> None:
    with _RESUMING_LOCK:
        _RESUMING.discard(trace_id)


def leg_in_flight(trace_id: str) -> bool:
    """Whether this process still holds a leg of the run: a run the room has parked is not free to carry on until its last leg lets go."""
    with _RESUMING_LOCK:
        return trace_id in _RESUMING


def launch_in_the_room(db_path, request, *, kind: str = "chat", label: str | None = None,
                       finish=None, after=None, conversation_id: str | None = None,
                       anchor_message_id: int | None = None,
                       owner_text: str = "", mode: str = "", plan_approved: bool = False) -> concurrent.futures.Future:
    """Ask the room to run this turn, relay its frames, and do the door's bookkeeping. `mode` is the one the owner's request named, stated at the mint."""

    trace_id = getattr(request, "trace_id", None)
    if not trace_id:
        raise ValueError("launch_in_the_room() needs request.trace_id — name the run "
                         "before you start it")

    future: concurrent.futures.Future = concurrent.futures.Future()

    runbus_mod.register(trace_id)
    # The first leg holds the run until `end_turn`, or a resume started before it would lose its bearer mid-leg.
    _claim_the_leg(trace_id)

    # The row before the ask, so `GET /runs/{id}` does not 404 on the `accepted` frame's id.
    try:
        with _its_own_connection(db_path) as opening:
            runbus_mod.queue_run(opening, request, trace_id, conversation_id=conversation_id,
                                 anchor_message_id=anchor_message_id)
    except BaseException:
        _let_go_of_the_leg(trace_id)
        raise

    # Minted here, never by the agent, which would be deciding its own reach. A failed mint ends the turn.
    capability = ""

    def _work() -> None:
        nonlocal capability
        try:
            try:
                # Held while the post-answer pass writes the checkpoint, before any mint; a stop while
                # held is the room's to read.
                compacting_mod.hold(conversation_id, stopped=lambda: _stop_asked(db_path, trace_id),
                                    say=lambda done: runbus_mod.publish_compacting(trace_id, done))
                capability = turn_mod.begin_turn(trace_id, owner_text=owner_text,
                                                 session_id=conversation_id or "", mode=mode, plan_approved=plan_approved)
                seen = getattr(capability, "posture", None)
                cell_client.post_turn(request.to_dict(), kind=kind, label=label,
                                      conversation_id=conversation_id, capability=capability,
                                      posture={"memory": seen.memory, "internet": seen.internet} if seen else None)
            except (cell_client.CellUnavailable, turn_mod.MintRefused) as exc:
                _the_room_never_took_it(db_path, trace_id, exc, future)
                return
            except Exception as exc:                                      # noqa: BLE001
                # A refusal or timeout is not "nothing ran": the room may be running it, and stamping the row
                # here would be a second writer. A transport glitch is `CellUnavailable`, handled above.
                _reconcile(db_path, trace_id, finish, future,
                           f"The agent did not answer the request to start this turn ({type(exc).__name__}). "
                           "Waiting to see whether it took it.")
                return
            asyncio.run(_relay(db_path, trace_id, finish, future))
        except BaseException as exc:                                      # noqa: BLE001
            # The last resort: a caller awaiting this future must never wait for ever.
            with contextlib.suppress(Exception):
                runbus_mod.publish_the_end(trace_id, _a_leg_that_died(trace_id, exc))
            if not future.done():
                future.set_exception(exc)
        finally:
            try:
                if capability:
                    turn_mod.end_turn(trace_id)
            finally:
                _let_go_of_the_leg(trace_id)    # even if `end_turn` raises, or every later tap on the run is refused
                if after is not None:
                    with contextlib.suppress(Exception):
                        after()

    try:
        threading.Thread(target=_work, name=f"relay-{trace_id[:8]}", daemon=True).start()
    except BaseException:
        _let_go_of_the_leg(trace_id)
        raise
    return future


#: Added to a job's `max_wall_clock_s` for its capability's TTL, past the gateway's 20-minute default.
_JOB_CAPABILITY_MARGIN_S = 60.0

#: A job with no caps gets `Caps`'s default wall clock.
_DEFAULT_WALL_CLOCK_S = 600.0


def launch_job_in_the_room(job: str, trace_id: str, *, caps=None) -> concurrent.futures.Future:
    """Run a scheduled occurrence in the agent, relay its frames, end the capability on settle.

    The job's twin of `launch_in_the_room`; the agent writes the row, and the TTL is the cap plus a margin.
    """
    future: concurrent.futures.Future = concurrent.futures.Future()
    runbus_mod.register(trace_id)
    wall_clock_s = getattr(caps, "max_wall_clock_s", None) or _DEFAULT_WALL_CLOCK_S
    capability = ""

    def _work() -> None:
        nonlocal capability
        try:
            try:
                # The occurrence of a task the owner wrote (a shipped job has a handler and does not come here) runs as itself, `task:<name>`.
                capability = turn_mod.begin_turn(trace_id, ttl_s=wall_clock_s + _JOB_CAPABILITY_MARGIN_S, task=job)
                cell_client.post_job(job, trace_id=trace_id, capability=capability)
            except (cell_client.CellUnavailable, turn_mod.MintRefused) as exc:
                # The scheduler tells a refusal from an outage by the exception (`core.jobs.scheduler.daemon`: a refusal is not asked again, an outage is), so a failed mint is raised to it.
                _the_room_never_took_it(migrations.db_path(), trace_id, exc, future, raise_a_failed_mint=True)
                return
            except Exception as exc:                                      # noqa: BLE001
                _reconcile(migrations.db_path(), trace_id, None, future,
                          f"The agent did not answer the request to start this job ({type(exc).__name__}). "
                          "Waiting to see whether it took it.")
                return
            asyncio.run(_relay(migrations.db_path(), trace_id, None, future))
        except BaseException as exc:                                      # noqa: BLE001
            with contextlib.suppress(Exception):
                runbus_mod.publish_the_end(trace_id, _a_leg_that_died(trace_id, exc))
            if not future.done():
                future.set_exception(exc)
        finally:
            if capability:
                turn_mod.end_turn(trace_id)
                # The task's own session (its words and what it read) ends with the run (`policy.TaskSessionKey`).
                with contextlib.suppress(Exception):
                    gateway_client.release_grants([f"session:task:{job}:{trace_id}"])

    threading.Thread(target=_work, name=f"job-{trace_id[:8]}", daemon=True).start()
    return future


async def run_job_in_the_room(job: str, trace_id: str, *, caps=None):
    """`core.agent.loop.bootstrap.SCHEDULER_LOOP.execute_task`'s cell-lane branch: the awaitable twin of `launch_job_in_the_room`."""
    return await runbus_mod.wait(launch_job_in_the_room(job, trace_id, caps=caps))


async def resume_anywhere(conn, trace_id: str, *, here: bool = False):
    """Continue a stopped run wherever this deployment runs them; answers an outcome.

    The decision is never rolled back: the caller has recorded it, and raising here means "decided, not
    resumed"; the run stays paused and the same card answers 409.
    """

    if not cell_client.configured():
        # The host lane runs the second leg here, so it needs a capability too.
        capability = _mint_for_a_resume(conn, trace_id)
        try:
            with capability_mod.use(capability):
                return await resume_mod.resume_run(conn, trace_id, here=here)
        finally:
            if capability:
                turn_mod.end_turn(trace_id)
    return await runbus_mod.wait(
        resume_in_the_room(migrations.db_path(), trace_id, here=here))


def _mint_for_a_resume(conn, trace_id: str):
    """The capability a resumed leg runs under, its lineage read off the run's row, re-minted each time."""
    row = conn.execute("SELECT parent_trace_id, parent_span_id, depth, conversation_id FROM runs "
                       "WHERE trace_id = ?", (trace_id,)).fetchone()
    return turn_mod.begin_turn(
        trace_id, parent_trace_id=(row["parent_trace_id"] if row else "") or "",
        parent_span_id=(row["parent_span_id"] if row else "") or "",
        depth=(row["depth"] if row else 0) or 0, scope=_scope_of_a_resumed(conn, trace_id),
        session_id=(row["conversation_id"] if row else "") or "")


async def resume_taken(db_path, trace_id: str, *, here: bool = False, finish=None):
    """Start a resume and answer when the leg is taken up, not when it ends: the person tapping is a browser
    with a 20-second patience.

    None means it is going, and `finish(conn, outcome)` writes the transcript at the leg's end. A RunOutcome
    means the leg ended before being taken (a stand-in, or a claim lost). Raises what kept it from starting,
    and the caller says "decided, not resumed".
    """
    taken: concurrent.futures.Future = concurrent.futures.Future()
    if cell_client.configured():
        resume_in_the_room(db_path, trace_id, here=here, finish=finish, taken=taken)
    else:
        _resume_here_detached(db_path, trace_id, here=here, finish=finish, taken=taken)
    return await runbus_mod.wait(taken)


def _reopened(db_path, trace_id: str) -> None:
    """Put the host lane's resumed leg on the bus (topic live, `resumed` frame with the decision) before its
    thread starts, so a browser subscribing right after the tap follows the leg, not the old pause. The
    decision is read back on the door's own connection."""
    with _its_own_connection(db_path) as opening:
        decision = replay_mod.latest_decision(opening, trace_id)
        steps = resume_mod.tool_calls_so_far(opening, trace_id)
    runbus_mod.reopen(trace_id, steps, decision=decision)


def _resume_here_detached(db_path, trace_id: str, *, here: bool, finish,
                          taken: concurrent.futures.Future) -> None:
    """The host lane's leg on its own thread and loop, as `runbus.launch` runs a first leg.

    `taken` settles None when the leg holds the run, else with the outcome or the error that stopped it."""
    _claim_the_leg(trace_id)
    try:
        _reopened(db_path, trace_id)
    except BaseException:
        _let_go_of_the_leg(trace_id)
        raise

    def _work() -> None:
        capability = ""
        unstarted: BaseException | None = None
        try:
            with _its_own_connection(db_path) as conn:
                capability = _mint_for_a_resume(conn, trace_id)
                with capability_mod.use(capability), resume_mod.when_taken(
                        lambda: _resolve(taken, None)):
                    outcome = asyncio.run(resume_mod.resume_run(conn, trace_id, here=here))
                if not taken.done():
                    _close_a_topic_nobody_runs(conn, trace_id)
                _bookkeep(conn, trace_id, outcome, finish)
                _resolve(taken, outcome)
        except BaseException as exc:                                      # noqa: BLE001
            unstarted = _a_host_leg_broke(db_path, trace_id, exc, finish, taken)
        finally:
            try:
                if capability:
                    turn_mod.end_turn(trace_id)
            finally:
                try:
                    _let_go_of_the_leg(trace_id)
                finally:
                    _fail(taken, unstarted)

    _start_the_leg(trace_id, _work)


def _start_the_leg(trace_id: str, work) -> None:
    """Start the leg's thread; if none can be had, release the claim and close the reopened topic before raising."""
    try:
        threading.Thread(target=work, name=f"resume-{trace_id[:8]}", daemon=True).start()
    except BaseException as exc:
        _let_go_of_the_leg(trace_id)
        with contextlib.suppress(Exception):
            runbus_mod.publish_the_end(trace_id, {"trace_id": trace_id, "status": "needs_approval", "resumed": False,
                                                  "error": f"{type(exc).__name__}: {exc}"})
        raise


def _close_a_topic_nobody_runs(conn, trace_id: str) -> None:
    """Close the topic `_reopened` made live for a leg that never took the run; a running leg ends its own."""
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    if row is None or row["status"] in cancel_mod.UNSETTLED or not runbus_mod.is_live(trace_id):
        return
    runbus_mod.publish_the_end(trace_id, {
        "trace_id": trace_id, "status": row["status"], **kept_mod.done_fields(row["status"], row["output"] or ""),
        "resumed": False})


def _bookkeep(conn, trace_id: str, outcome, finish) -> None:
    """The transcript for an ended host-lane leg; a failure is logged and the run row stays the truth."""
    if finish is None:
        return
    try:
        finish(conn, outcome)
    except Exception as exc:                                              # noqa: BLE001
        _log.error("relay.resume: the transcript for %s was not written: %s", trace_id, exc)


def _a_host_leg_broke(db_path, trace_id: str, exc: BaseException, finish,
                      taken: concurrent.futures.Future) -> BaseException | None:
    """A host-lane leg that raised. Before being taken, the topic is closed and the error returned, for the caller to be told once the
    claim is let go (`_fail`). After, the run row says `error` with the sentence, the stream ends on it, and `finish` records it."""
    if not taken.done():
        with contextlib.suppress(Exception):
            if runbus_mod.is_live(trace_id):
                runbus_mod.publish_the_end(trace_id, {
                    "trace_id": trace_id, "status": "needs_approval", "resumed": False,
                    "error": f"{type(exc).__name__}: {exc}"})
        return exc
    ended = _a_leg_that_died(trace_id, exc, resumed=True)
    with contextlib.suppress(Exception), _its_own_connection(db_path) as conn:
        runbus_mod.settle_run(conn, trace_id, "error", ended["output"])
        if finish is not None:
            finish(conn, RunOutcome(trace_id=trace_id, status="error", output=ended["output"]))
    with contextlib.suppress(Exception):
        runbus_mod.publish_the_end(trace_id, ended)
    return None


def _scope_of_a_resumed(conn, trace_id: str) -> str:
    """The scope a resumed run was spawned with: a task's from its spec checkpoint (unreadable raises `MintRefused`); none otherwise."""
    from core.runs.subagent_rows import is_subagent
    from core.agent.subagents.tasks import kept_scope

    # A subagent by parent link or by `runs.source`: both checks stay, so a run with only one set is still scoped.
    row = conn.execute("SELECT source FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    subagent = is_subagent(conn, trace_id) or (row is not None and row["source"] == "subagent")
    return kept_scope(conn, trace_id, required=True) if subagent else ""


def resume_in_the_room(db_path, trace_id: str, *, here: bool = False, finish=None,
                       taken: concurrent.futures.Future | None = None) -> concurrent.futures.Future:
    """Ask the room to continue a run; the future resolves with the leg's ending, `taken` sooner (accepted, or the error)."""
    future: concurrent.futures.Future = concurrent.futures.Future()
    _claim_the_leg(trace_id)
    # Reopened, not registered, or late subscribers are told the run is over. The decision is read back here.
    try:
        with _its_own_connection(db_path) as opening:
            decision = replay_mod.latest_decision(opening, trace_id)
            steps = resume_mod.tool_calls_so_far(opening, trace_id)
            row = opening.execute("SELECT parent_trace_id, parent_span_id, depth, conversation_id "
                                  "FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
            try:
                scope = _scope_of_a_resumed(opening, trace_id)
                scope_error = None
            except Exception as exc:                                      # noqa: BLE001
                scope, scope_error = "", exc
        runbus_mod.reopen(trace_id, steps, decision=decision)
    except BaseException:
        _let_go_of_the_leg(trace_id)
        raise

    # Re-minted; the capability's lineage comes from the row.
    capability = ""

    def _work() -> None:
        nonlocal capability
        failed: BaseException | None = None
        try:
            try:
                if scope_error is not None:
                    raise scope_error
                capability = turn_mod.begin_turn(
                    trace_id, parent_trace_id=(row["parent_trace_id"] if row else "") or "",
                    parent_span_id=(row["parent_span_id"] if row else "") or "",
                    depth=(row["depth"] if row else 0) or 0, scope=scope,
                    session_id=(row["conversation_id"] if row else "") or "")
                cell_client.post_resume(trace_id, here=here, capability=capability)
            except Exception as exc:                                      # noqa: BLE001
                # Close the topic before raising, or a leg that never started leaves it live for ever.
                with contextlib.suppress(Exception):
                    runbus_mod.publish_the_end(trace_id, {
                        "trace_id": trace_id, "status": "needs_approval",
                        "error": f"{type(exc).__name__}: {exc}", "resumed": False})
                failed = exc
                return
            if taken is not None:
                _resolve(taken, None)
            asyncio.run(_relay(db_path, trace_id, finish, future,
                               after_the_pause=True))
        except BaseException as exc:                                      # noqa: BLE001
            with contextlib.suppress(Exception):
                runbus_mod.publish_the_end(trace_id,
                                           _a_leg_that_died(trace_id, exc, resumed=True))
            failed = exc
        finally:
            try:
                if capability:
                    turn_mod.end_turn(trace_id)
            finally:
                try:
                    _let_go_of_the_leg(trace_id)
                finally:
                    _fail(taken, failed)
                    _fail(future, failed)

    _start_the_leg(trace_id, _work)
    return future


def _a_leg_that_died(trace_id: str, exc: BaseException, **extra) -> dict:
    """The `done` for a crashed relay leg: `error` for the log, a readable `output`, `reason` `crash`."""
    said = f"This turn stopped on an unexpected error ({type(exc).__name__}: {exc})."
    return {"trace_id": trace_id, "status": "error", "error": f"{type(exc).__name__}: {exc}",
            "output": said, "reason": "crash", **extra}


async def _relay(db_path, trace_id: str, finish, future, *,
                 after_the_pause: bool = False, still_running=None,
                 patience_s: float | None = None) -> None:
    """Read the room's frames and republish them, ending on the terminal one.

    A paused run's ring ends in `done{needs_approval}`, so only what follows the last `resumed` marker is
    forwarded; with no marker the replay is history and the run row answers. `still_running()` says a
    `done` is not this leg's ending. A dropped stream ends on the row the room settles, never `room_unreachable`.
    """

    still_replaying = after_the_pause
    held: list[tuple[str, object]] = []

    def _forward(name: str, payload) -> bool:
        if name in runbus_mod.TERMINAL:
            if name == runbus_mod.THE_END and still_running is not None and still_running():
                return False
            _settle(db_path, trace_id, name, payload, finish, future)
            return True
        if name == runbus_mod.RESUMED and isinstance(payload, dict):
            # The room does not say what was decided (it reads without a key); the door's verified read stands.
            payload = {k: v for k, v in payload.items() if k in ("trace_id", "ts")}
        if name != runbus_mod.ACCEPTED:
            runbus_mod.publish(trace_id, name, payload)
        if name == runbus_mod.SUBAGENT:
            # A background task started in the room: the door follows its trace, since it writes the thread.
            _follow_the_subagent(db_path, payload)
        return False

    try:
        async for name, payload in cell_client.stream_turn(trace_id):
            if still_replaying:
                if name != runbus_mod.THE_LIVE_EDGE:
                    held.append((name, payload))
                    continue
                still_replaying = False
                last = max((i for i, (n, _) in enumerate(held) if n == runbus_mod.RESUMED),
                           default=len(held) - 1)
                for n, p in held[last + 1:]:
                    if _forward(n, p):
                        return
                held = []
                continue
            if name == runbus_mod.THE_LIVE_EDGE:
                continue
            if name == runbus_mod.ACCEPTED:
                # The door's own generator already sent one; a second would look like a second run.
                continue
            if _forward(name, payload):
                return
    except (cell_client.CellUnavailable, cell_client.CellRefused):
        # the stream dropped, or was refused, under a turn the room took: the row decides, below. Until it does nothing here is known to read the run's inbox.
        runbus_mod.mark_stalled(trace_id)

    # No ending frame: the room wrote the run row first, so durable state decides.
    _reconcile(db_path, trace_id, finish, future, STOPPED_ANSWERING,
               **({} if patience_s is None else {"patience_s": patience_s}),
               **({"resumed": True} if after_the_pause else {}))


def _follow_the_subagent(db_path, payload) -> None:

    child = str((payload or {}).get("subagent") or "") if isinstance(payload, dict) else ""
    if child:
        with contextlib.suppress(Exception):
            subagents_mod.follow_in_the_room(db_path, child)


def _settle(db_path, trace_id: str, name: str, payload, finish, future) -> None:
    if name != runbus_mod.THE_END:
        runbus_mod.publish(trace_id, name, payload)
        _resolve(future, RunOutcome(trace_id=trace_id, status="error",
                                    output=str((payload or {}).get("error") or "")))
        return

    body = dict(payload or {})
    # A room's resume that lost its claim says so on the frame, so `finish` records nothing beside the stop or the winner (`record_outcome`).
    outcome = RunOutcome(trace_id=trace_id,
                         status=str(body.get("status") or "ok"),
                         output=str(body.get("output") or ""),
                         events=int(body.get("events") or 0),
                         stopped_underneath=body.get("stopped_underneath") is True,
                         superseded_underneath=body.get("superseded_underneath") is True)
    if finish is not None:
        with _its_own_connection(db_path) as conn:
            try:
                body.update(finish(conn, outcome) or {})
            except Exception as exc:                                      # noqa: BLE001
                # SAID IN THE LOG TOO: a transcript that was not written is an answer the owner never sees again, and the frame is gone with the tab.
                _log.exception("relay: the transcript for %s was not written", trace_id)
                body["bookkeeping_error"] = f"{type(exc).__name__}: {exc}"
    runbus_mod.publish_the_end(trace_id, body)
    _resolve(future, outcome)


#: The wall-clock cap assumed when the run's row carries none (`Caps()` default).
_ASSUMED_WALL_CLOCK_S = Caps().max_wall_clock_s

#: Used when the policy has no `agent.settle_margin_seconds`: how long past the run's cap the console waits.
_DEFAULT_SETTLE_MARGIN_S = 60


def _settle_margin_s() -> float:
    return float(rails.agent_optional_positive_int("settle_margin_seconds")
                 or _DEFAULT_SETTLE_MARGIN_S)


def _patience_for_the_run(db_path, trace_id: str) -> float:
    """How long the console waits for a dropped turn: the run row's cap (an interactive one is 1800 s), else the assumed
    cap, plus the settle margin."""
    with _its_own_connection(db_path) as conn:
        row = conn.execute("SELECT cap_max_wall_s FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
    cap = float(row["cap_max_wall_s"] or 0.0) if row is not None else 0.0
    return max(cap, _ASSUMED_WALL_CLOCK_S) + _settle_margin_s()

_ASK_AGAIN_S = 1.0

#: What a reader is told, in the `lost` frame, when the agent's stream to this run ends without an ending: said at once, then the row decides (`_reconcile`).
STOPPED_ANSWERING = "The agent stopped answering. This run waits for it to come back."

_SILENT = ("The room stopped reporting on this turn and it passed its own time limit; "
           "what it had already done is in the event log.")


def _verdict(db_path, trace_id: str) -> tuple[str, str]:
    with _its_own_connection(db_path) as conn:
        row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
    return ((row["status"] if row else "error") or "error"), ((row["output"] if row else "") or "")


def _wait_for_an_ending(db_path, trace_id: str,
                        patience_s: float | None = None) -> tuple[str, str]:
    """The run's own verdict, waited for: `running` for a whole turn, so one read would publish a non-terminal status.

    Past the run's cap the row is closed (`reap.close_run`), never left `running`. The cap is reread when
    the status changes.
    """
    seen, deadline = None, 0.0
    while True:
        status, output = _verdict(db_path, trace_id)
        if status not in cancel_mod.UNSETTLED:
            return status, output
        if status != seen:
            seen = status
            deadline = time.monotonic() + (_patience_for_the_run(db_path, trace_id) if patience_s is None else patience_s)
        if time.monotonic() >= deadline:
            with _its_own_connection(db_path) as conn:
                reap_mod.close_run(conn, trace_id, _SILENT, was=status, explain=False)
            after, output = _verdict(db_path, trace_id)
            if after not in cancel_mod.UNSETTLED:
                return after, output
            if after != seen:
                continue            # it started in the instant between the read and the close: its own cap decides, round again
            # A row the database would not let us close still ends the stream, and is not `running`.
            return "error", output or _SILENT
        time.sleep(_ASK_AGAIN_S)


def _reconcile(db_path, trace_id: str, finish, future, why: str, *,
               patience_s: float | None = None, resumed: bool | None = None) -> None:
    """Settle a turn whose frames stopped, from the row the room wrote; `resumed` marks a resumed leg's ending."""
    if future.done():
        return
    # TOLD FIRST, THEN WAITED FOR: the wait is as long as the run's own cap, and a tab that was told nothing for it showed Working for all of it.
    runbus_mod.publish_a_gap(trace_id, why)
    status, output = _wait_for_an_ending(db_path, trace_id, patience_s)
    outcome = RunOutcome(trace_id=trace_id, status=status, output=output)
    body = {"trace_id": trace_id, "status": status, **kept_mod.done_fields(status, output), "from_store": True,
            **({} if resumed is None else {"resumed": resumed})}
    if finish is not None:
        with _its_own_connection(db_path) as conn:
            try:
                body.update(finish(conn, outcome) or {})
            except Exception as exc:                                      # noqa: BLE001
                # SAID IN THE LOG TOO: a transcript that was not written is an answer the owner never sees again, and the frame is gone with the tab.
                _log.exception("relay: the transcript for %s was not written", trace_id)
                body["bookkeeping_error"] = f"{type(exc).__name__}: {exc}"
    runbus_mod.publish_the_end(trace_id, body)
    _resolve(future, outcome)


def _the_room_never_took_it(db_path, trace_id: str, exc: Exception, future, *, raise_a_failed_mint: bool = False) -> None:
    unreachable = isinstance(exc, turn_mod.MintUnavailable)
    refused = isinstance(exc, turn_mod.MintRefused) and not unreachable
    # A RESTART IS SAID AS ONE, not as a room that failed: the agent is draining for an update and started nothing.
    restarting = isinstance(exc, cell_client.CellRestarting)
    said = (f"{outcomes_mod.MINT_REFUSED}{exc}" if refused
            else f"{outcomes_mod.MINT_UNREACHED}{exc}" if unreachable
            else cancel_mod.REFUSED_RESTARTING if restarting
            else f"the room did not take this turn: {type(exc).__name__}: {exc}")
    with _its_own_connection(db_path) as conn:
        runbus_mod.settle_run(conn, trace_id, "error", said)
        # The sentence goes into the thread too, or a reload shows the question unanswered; unread steers are
        # marked not delivered. A job writes none.
        with contextlib.suppress(Exception):
            sessions_mod.record_outcome(conn, trace_id, RunOutcome(trace_id=trace_id, status="error", output=said),
                                        deliver_leg=subagents_mod.deliver_leg)
    runbus_mod.publish_the_end(trace_id, {"trace_id": trace_id, "status": "error",
                                          "output": said, "error": said,
                                          "reason": "refused" if refused else cancel_mod.RESTARTING if restarting else "room_unreachable"})
    if raise_a_failed_mint and isinstance(exc, turn_mod.MintRefused):
        if not future.done():
            future.set_exception(exc)
        return
    _resolve(future, RunOutcome(trace_id=trace_id, status="error", output=said))


def _resolve(future, outcome) -> None:
    if not future.done():
        future.set_result(outcome)


def _fail(future, exc: BaseException | None) -> None:
    """Tell a leg's waiter what stopped it. CALLED ONLY ONCE THE LEG HAS LET GO OF ITS CLAIM: the decide route, told a resume failed to start,
    asks whether the run is still going (`approvals._going`, which reads `leg_in_flight`), and a claim not yet let go read as another tap's
    leg, so the owner was told "Already resuming" while nothing ran and no retry was set (GitHub's runners lost that race; a Mac rarely did)."""
    if exc is not None and future is not None and not future.done():
        future.set_exception(exc)


def _its_own_connection(db_path):

    return contextlib.closing(migrations.connect(db_path))


def _stop_asked(db_path, trace_id: str) -> bool:
    with _its_own_connection(db_path) as conn:
        return cancel_mod.requested(conn, trace_id)
