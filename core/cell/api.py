"""The room's door: start a turn here, and watch its frames come back.

Seven routes and one bearer. This process holds no API bearer and decides no approval, so its bearer only buys
the right to ask it to work. `/turn` and `/job` (the console's clock) both run under a capability, not a
standing bearer.

The stream is the door's own generator over the same ring, so there is no queue, drainer or acknowledgement
here; `core/agent/loop/relay` is the other half.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import StreamingResponse

from core.db import migrate as migrations
from core.agent.loop import frames as frames_mod
from core.agent.loop import runbus as runbus_mod
from core.agent.loop.outcome import RunRequest
from core.types import new_id
from core.security.api_token import tokens_match
from core.security import capability as capability_mod
from core.security import posture as posture_mod
import asyncio
import threading
from core.agent.loop import resume as resume_mod
import sqlite3
from core.runs.cancel import PARKED, REFUSED_RESTARTING, RESTARTING
from core.runs import kept as kept_mod
from core.inference.model import ModelUnavailable
from core.agent.loop import replay as replay_mod
from core.jobs.scheduler import schedule as schedule_mod, script as script_mod

__all__ = ["build_router", "mount", "require_the_doors_bearer", "CELL_TOKEN_ENV"]

#: The bearer the door and the room share, minted into `console.env` and `agent.env` by
#: `deploy/mint-secrets.sh`. No file fallback: a compromised room could write a file, and this credential
#: proves a request came from the door.
CELL_TOKEN_ENV = "OPENASSIST_CELL_TOKEN"


def require_the_doors_bearer(authorization: str | None = Header(default=None)) -> None:
    """Exactly the shared bearer, compared in constant time.

    At router level (as `core/api/v1/_base.py`), so a later route is guarded where it is declared and an
    unauthenticated caller gets 401 before body validation, not 422.
    """

    expected = os.environ.get(CELL_TOKEN_ENV, "").strip()
    supplied = ""
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    # `tokens_match`, not `compare_digest`: a non-ASCII header raises out of the latter as a 500.
    if not expected or not tokens_match(supplied, expected):
        raise HTTPException(status_code=401, detail="bad or missing bearer token")


def build_router() -> APIRouter:
    """Start a turn, continue it, run a scheduled occurrence or read a watch rule's tool — behind the shared
    bearer."""
    router = APIRouter(dependencies=[Depends(require_the_doors_bearer)])

    @router.post("/turn")
    def start_turn(body: dict) -> dict:
        """Start a turn; answer at once with the id to come back to.

        `finish=None`: the door does the bookkeeping on the terminal frame, so one process writes the
        transcript.
        """
        _refuse_while_draining()
        try:
            request = RunRequest.from_dict(body.get("request") or {})
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"unusable request: {exc}") from None

        trace_id = request.trace_id or new_id()
        if request.trace_id != trace_id:
            request = dataclasses.replace(request, trace_id=trace_id)
        _refuse_a_parented_run_with_no_access(trace_id, str(body.get("capability") or ""))

        # The console's own mint, ambient for this launch only: `runbus.launch` reuses it
        # (`core.security.turn.enter_for_launch`), so container and host lanes carry the capability one way.
        with capability_mod.use(str(body.get("capability") or "")), \
                posture_mod.use(posture_mod.parse(body.get("posture"))):
            runbus_mod.launch(
                migrations.db_path(), request,
                kind=str(body.get("kind") or "chat"),
                label=body.get("label"),
                finish=None,
                conversation_id=body.get("conversation_id"),
            )
        return {"trace_id": trace_id, "accepted": True}

    @router.post("/job")
    def start_job(body: dict) -> dict:
        """Run one scheduled occurrence, pushed here by the console's own clock.

        The body carries only `job` (and `trace_id` or `job_run_id`) plus `capability`. The job's task, caps
        and dials are looked up by name in this process's own `config/schedule.json`, so an unattended run's
        caps are what shipped, not what a caller sent. A handler job is refused here (it runs in the console);
        everything else is an ordinary turn, `execute_task` under `runbus.launch`, relayed like `/turn`.
        """
        _refuse_while_draining()
        name = str(body.get("job") or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="job is required")
        try:
            jobs = schedule_mod.load_jobs()
        except schedule_mod.InvalidJob as exc:
            raise HTTPException(status_code=400, detail=f"invalid schedule: {exc}") from None
        job = next((j for j in jobs if j.name == name), None)
        if job is None:
            raise HTTPException(status_code=404, detail=f"no job named {name!r}")

        if job.handler:
            # A handler job runs in the console (`core.jobs.builtin`); falling through would run its
            # description as a turn.
            raise HTTPException(status_code=400, detail=f"{job.name!r} is a handler job: it runs "
                                "in the console, not here")

        trace_id = str(body.get("trace_id") or "").strip()
        if not trace_id:
            raise HTTPException(status_code=400, detail="trace_id is required")
        request = RunRequest(
            trace_id=trace_id, text=job.task, ns=job.ns, tier=job.tier, provider=job.pick, caps=job.to_caps(),
            job=job.name, unattended=True, allow_cloud=job.allow_cloud,
            memory=job.memory, memory_k=job.memory_k,
        )
        # The same ambient capability a turn gets: every hostd and gateway call this occurrence makes carries
        # the job's own capability, since this process holds no bearer.
        with capability_mod.use(str(body.get("capability") or "")):
            runbus_mod.launch(
                migrations.db_path(), request,
                kind=str(body.get("kind") or "job"), finish=None)
        return {"trace_id": trace_id, "accepted": True}

    @router.post("/read")
    def read_once(body: dict) -> dict:
        """Read one tool of one plugin for a space's watch rule, pushed by the console's clock, and answer
        when done: `{"data": {...}}` (`structuredContent`, else text) or `{"says": "..."}` (why there is
        none).

        Runs `watchread.read_here` under the capability the clock minted: no model, no turn row. The sentinel
        decides the call; whether the tool is a read at Allow is asked again from this process's plugin store,
        so the console is not trusted for it. No capability is a refusal before anything starts.
        """
        from core.tools import watchread

        capability = str(body.get("capability") or "")
        plugin, tool, trace_id = (str(body.get(key) or "").strip() for key in ("plugin", "tool", "trace_id"))
        args = body.get("args", {})
        if not (plugin and tool and trace_id) or not isinstance(args, dict):
            raise HTTPException(status_code=400, detail="plugin, tool, trace_id and an args object are required")
        if not capability:
            raise HTTPException(status_code=403, detail="a read is made under a capability, and none was minted")
        with capability_mod.use(capability):
            got = watchread.read_here(plugin, tool, args, trace=trace_id)
        return {"data": dict(got.data)} if got.data is not None else {"says": got.says, "outcome": got.outcome}

    @router.post("/script")
    def run_a_script(body: dict) -> dict:
        """Run a script task's script once in the runner, pushed by the console's clock under the task's capability, and answer when done:
        `{"exit", "output", "says"}`. The script is read from this process's own copy of the store, and refused unless its digest is the one the
        console checked against the owner's terms (`core.jobs.scheduler.script`)."""
        name, digest, trace_id, capability = (str(body.get(key) or "").strip() for key in ("job", "sha256", "trace_id", "capability"))
        if not capability:
            raise HTTPException(status_code=403, detail="a script is run under a capability, and none was minted")
        job = next((j for j in schedule_mod.load_jobs() if j.name == name and j.kind == "script"), None)
        if job is None or not trace_id or script_mod.script_sha256(job.task) != digest:
            raise HTTPException(status_code=409, detail="no script task by that name holds the script the console checked")
        with capability_mod.use(capability):
            got = script_mod.run_here(job.task, trace_id=trace_id, ns=job.ns or "maintenance", wall_s=script_mod.wall_s(job))
        return dataclasses.asdict(got)

    @router.post("/perform")
    def perform_once(body: dict) -> dict:
        """Run one parked call on the owner's tap, with no model, and answer when done: `{"data": {...}}` or
        `{"says": "..."}`.

        The console minted the perform capability, which the sentinel confines to this one call and its
        plugin's room; this runs `tapped.perform_here` under it, trusting nothing here for the call being the
        parked one. No capability is a refusal: `capability.use("")` would fall back to the standing token.
        """
        from core.tools import tapped

        capability = str(body.get("capability") or "").strip()
        plugin, tool, trace_id, span_id = (str(body.get(key) or "").strip() for key in ("plugin", "tool", "trace_id", "span_id"))
        args, tap = body.get("args"), tapped.Tap.from_wire(body.get("tap"))
        if not (plugin and tool and trace_id and span_id) or not isinstance(args, dict) or tap is None:
            raise HTTPException(status_code=400, detail="plugin, tool, trace_id, span_id, an args object and a whole tap are required")
        if not capability:
            raise HTTPException(status_code=403, detail="a parked call is run under a capability, and none was minted")
        with capability_mod.use(capability):
            got = tapped.perform_here(plugin, tool, args, trace=trace_id, span=span_id, ns=str(body.get("ns") or ""),
                                      cwd=str(body.get("cwd") or ""), tap=tap)
        return {"data": dict(got.data)} if got.data is not None else {"says": got.says}

    @router.post("/resume")
    def resume_turn(body: dict) -> dict:
        """Continue a run that stopped. Accept now; the frames come back on the stream.

        Shaped like `/turn`: `resume_run` reopens the topic and publishes its own ending, so the door's relay
        carries it.
        """
        _refuse_while_draining()
        trace_id = str(body.get("trace_id") or "").strip()
        if not trace_id:
            raise HTTPException(status_code=400, detail="trace_id is required")
        here = bool(body.get("here"))

        # Refused, not accepted and dropped: `resume_run` publishes nothing for a trace with nothing to
        # continue, so the door would stream a topic that never ends. 409 is the door's answer for a moot
        # decision.

        with contextlib.closing(migrations.connect()) as conn:
            plan = replay_mod.plan_resume(conn, trace_id, sending_refused=here)
        if not plan.resumable:
            raise HTTPException(status_code=409, detail=plan.reason)

        capability = str(body.get("capability") or "")
        _refuse_a_parented_run_with_no_access(trace_id, capability)
        _resume_detached(trace_id, here=here, capability=capability)
        return {"trace_id": trace_id, "accepted": True}

    @router.get("/turn/{trace_id}/stream")
    def stream_turn(trace_id: str) -> StreamingResponse:
        """This turn's frames in order, ending on a terminal one.

        A turn whose ring is gone (TTL or restart) ends on the `runs` row instead, and must end terminal:
        `done` resolves the door's future. `follow` marks the live edge, since a trace that paused twice has
        two endings; `relay._relay` consumes the marker and no browser sees it.
        """
        async def frames():
            yield frames_mod.sse("accepted", {"trace_id": trace_id})
            seen = False
            async for name, payload in runbus_mod.follow(trace_id,
                                                         mark_the_live_edge=True):
                seen = True
                yield frames_mod.sse(name, payload)
            if not seen:
                yield frames_mod.sse("done", _from_the_durable_row(trace_id))

        return StreamingResponse(frames(), media_type="text/event-stream", headers={
            "Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return router


def _refuse_while_draining() -> None:
    """503 with the reason `restarting` while the agent drains for a restart (`runbus.drain`): nothing was started, and the console
    tells the owner so in those words (`core.clients.cell.CellRestarting`), not as a room that failed. A running turn's own subagents
    still launch: they are part of the work the drain waits for."""
    if runbus_mod.draining():
        raise HTTPException(status_code=503, detail={"reason": RESTARTING, "says": REFUSED_RESTARTING})


def _refuse_a_parented_run_with_no_access(trace_id: str, capability: str) -> None:
    """Refuse, before anything runs, a background task that arrives holding no capability.

    This process has no bearer of its own, so the run would fail at its first gateway or host call with the
    wrong sentence. The run is settled `error` with the reason (a parked one stays parked) and the caller gets
    403. A root run (no parent) and an unreadable row are untouched: an unknown lineage is not a refusal to
    invent. A failed mint (`MintRefused`) never reaches here; it stays with the console.
    """
    if capability:
        return
    with contextlib.closing(migrations.connect()) as conn:
        try:
            row = conn.execute("SELECT parent_trace_id FROM runs WHERE trace_id = ?",
                               (trace_id,)).fetchone()
        except sqlite3.Error:
            return
        if row is None or not row["parent_trace_id"]:
            return
        said = ("this background task was started without the access its parent should pass "
                "on: no capability was minted")
        runbus_mod.settle_run(conn, trace_id, "error", said)
    raise HTTPException(status_code=403, detail=said)


def _resume_detached(trace_id: str, *, here: bool, capability: str = "") -> None:
    """Run the second leg on a thread, so the answer survives the caller hanging up.

    `capability` is the console's re-mint for this leg (`relay.resume_in_the_room`); the thread takes a
    snapshot, since a plain thread does not inherit a contextvar.
    """
    ctx = capability_mod.snapshot_with(capability)


    # Before the thread, so a door that streams at once finds a live topic. The `resumed` frame is the
    # boundary `relay._relay` reads; `resume_run` reopens again on the thread with the first leg's step count.
    runbus_mod.reopen(trace_id)

    def _work() -> None:
        conn = migrations.connect()
        try:
            asyncio.run(resume_mod.resume_run(conn, trace_id, here=here))
        except BaseException as exc:                                      # noqa: BLE001
            # A leg that died still publishes an ending with a sentence and reason, or the door's stream stays
            # open.
            with contextlib.suppress(Exception):
                runbus_mod.publish_the_end(trace_id, _a_resume_that_died(trace_id, exc))
        finally:
            with contextlib.suppress(Exception):
                conn.close()

    threading.Thread(target=lambda: ctx.run(_work),
                     name=f"resume-{trace_id[:8]}", daemon=True).start()


def _a_resume_that_died(trace_id: str, exc: BaseException) -> dict:
    """The ending a room's resume thread publishes when `resume_run` raised, with the row made to say the
    same.

    `running` means this leg claimed the run (`claim_resume`) and died: it is settled `error` with the
    sentence, over the claim's pause text. Still parked means it died before the claim: the ending is the
    pause standing (`resumed: false`), never an `error`. On its own connection; a database error reads as an
    unknown row, never a raise, since the door waits on this ending.
    """

    from core.types import now_ms

    error = f"{type(exc).__name__}: {exc}"
    unavailable = isinstance(exc, ModelUnavailable)
    said = (f"No model could continue this run: {exc}" if unavailable
            else f"This run stopped on an unexpected error ({error}).")
    row = None
    with contextlib.suppress(sqlite3.Error), contextlib.closing(migrations.connect()) as conn:
        row = conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
        if row is not None and row["status"] == "running":
            with conn:
                conn.execute("UPDATE runs SET status = 'error', ended_ts = ?, output = ? "
                             "WHERE trace_id = ? AND status = 'running'",
                             (now_ms(), said, trace_id))
    if row is not None and row["status"] in PARKED:
        return {"trace_id": trace_id, "status": row["status"], "error": error,
                "resumed": False,
                "output": (f"Your decision is recorded, but continuing this run failed before "
                           f"it started ({error}). Nothing ran; the run is still waiting.")}
    return {"trace_id": trace_id, "status": "error", "error": error, "resumed": True,
            "output": said, "reason": "model_unavailable" if unavailable else "crash"}


def _from_the_durable_row(trace_id: str) -> dict:
    """What the `runs` row says about a turn whose frames are gone (as `core/api/v1/runs.py`); `unknown` for a
    trace this room never had.
    """
    with contextlib.closing(migrations.connect()) as conn:
        row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
    status, output = (row["status"], row["output"]) if row else ("unknown", None)
    # A failed turn's words ride `kept`, as on the live frame (`core.runs.kept`).
    return {"trace_id": trace_id, "status": status, **kept_mod.done_fields(status, output),
            "replayed": False, "from_store": True}


def mount(app) -> None:
    """Attach the room's door to its app. Loudly: a room whose door failed to mount is
    one that answers its healthcheck and takes no work."""
    app.include_router(build_router())
