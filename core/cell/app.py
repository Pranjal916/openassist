"""`openassist cell`: the room's front door.

The cell is the untrusted half: it runs the loop and the tools, and its network reaches only the guard and the
credentials process. The clock is the console's: a scheduled occurrence is pushed to `/job` under a capability
(`core.cell.api`); `web` reports the clock's liveness off its pulse row.
"""

from __future__ import annotations

import contextlib
import os

from fastapi import FastAPI

from core import runtime, sandbox
from core.agent import bash as bash_mod
from core.agent.loop import bootstrap as bootstrap_mod
from core.cell import api
from core.db import migrate as migrations
from core.agent.loop import progress as progress_mod
from core.sandbox.runner import client as runner_client
import uvicorn
from core.security.bind import resolve_bind
from core.agent.loop import reap as reap_mod, runbus as runbus_mod
from core.util import hops

__all__ = ["create_app", "serve"]

#: The port the room answers on inside its network namespace; never published (only the door's is).
DEFAULT_PORT = 8081

#: How long uvicorn gives open connections once the drain is over (`runbus.drain`): the streams of runs that have ended close at once,
#: so this is a backstop. `DRAIN_S + STOP_S + CLOSE_S` stays under the agent's `stop_grace_period` (`tests/agent/test_drain.py`).
CLOSE_S = 4.0


def _drain() -> None:
    """On the stop signal, before the server closes: refuse new work as `restarting`, let what runs finish, stop the rest (`runbus.drain`).
    The server keeps answering meanwhile, so the console reads each run's ending off its stream as it always does."""
    print(f"  drain  stop signal: taking no new turn, waiting up to {runbus_mod.DRAIN_S:.0f} s for {len(runbus_mod.in_flight())} running",
          flush=True)
    said = runbus_mod.drain(migrations.db_path())
    if said["stopped"] or said["left"]:
        print(f"  drain  stopped {len(said['stopped'])} run(s) for the restart; {len(said['left'])} still going end with the process",
              flush=True)


def _sweep_this_role(conn) -> None:
    """Close what a previous cell left open, and nothing another service is still doing.

    `progress.abandoned` tells them apart by the row's `writer` stamp. The room never migrates (web does), so
    a schema this build is ahead of skips the sweep out loud.
    """

    try:
        applied, expected = applied_and_expected(conn)
        if applied != expected:
            print(f"  skip   schema {applied}, this build expects {expected}; the room does "
                  f"not migrate, so the startup sweep waits for web")
            return
        closed = progress_mod.sweep_stale(conn)
        if closed:
            print(f"  swept  {closed} operation(s) a previous cell left open")
        # Every run a previous room was running died with it. The row is closed here, the thread is not
        # (`explain=False`): the door's relay or follower writes it.
        lost = (reap_mod.reap_orphans(conn, subagents_only=True, explain=False)
                + reap_mod.reap_orphans(conn, explain=False) + reap_mod.reap_unstarted(conn, explain=False))
        if lost:
            print(f"  reaped {len(lost)} run(s) a previous cell was running or still holding")
    except Exception as exc:                                                # noqa: BLE001
        # A room that cannot sweep must still run: a raise here fails the boot and `unless-stopped` loops it.
        print(f"  note   startup sweep skipped: {type(exc).__name__}: {exc}")


def applied_and_expected(conn) -> tuple[int, int]:
    """What the database is at, and what this build's migrations add up to."""
    return migrations.applied_version(conn), max(v for v, _, _ in migrations.discover())


def create_app() -> FastAPI:
    """The room's app: a health route, and the door `/job` and `/turn` share."""

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        sandbox.validate()
        bash_mod.validate()
        bootstrap_mod.validate_knobs()
        conn = migrations.connect()
        runtime.mark_service()
        _sweep_this_role(conn)
        try:
            yield
        finally:
            conn.close()

    app = FastAPI(title="openassist cell", docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    # The door's only way in: everything needs the shared bearer except the healthcheck.
    api.mount(app)

    @app.get("/healthz")
    def healthz() -> dict:
        """Liveness, unauthenticated: a compose healthcheck carries no bearer. Discloses only the schema
        version."""
        try:
            conn = migrations.connect()
            try:
                version = migrations.applied_version(conn)
            finally:
                conn.close()
        except Exception:                                                   # noqa: BLE001
            version = None
        # The runner's socket is on this side, so the console learns from here whether it answers
        # (`core.jobs.scheduler.ready.boundary`). Absent where this agent names no runner.
        runner = runner_client.answers()
        return {"status": "ok", "service": "agent", "schema_version": version, **({} if runner is None else {"runner": runner})}

    return app


def serve(host: str | None = None, port: int | None = None) -> None:
    """Run the room. The bind goes through the same refusal every other service uses."""

    bind = resolve_bind(host)
    resolved = port or int(os.environ.get("OPENASSIST_CELL_PORT", DEFAULT_PORT))
    print("  cell   the room: the loop and the tools")
    print(f"  bind   http://{bind}:{resolved}")
    print("  no credential is mounted here and nothing published reaches it\n")
    if hops.hop_dir() is not None:
        # On a socket alone: the console is the only caller and the hop table checks it; a TCP port would not.
        print(f"  socket {hops.socket_path(hops.hop_dir(), 'agent')}  (peer uid checked)")
        hops.run(create_app(), "agent", host=bind, port=resolved, tcp=False, graceful_s=CLOSE_S, on_signal=_drain)
        return
    config = uvicorn.Config(create_app(), host=bind, port=resolved, log_level="warning", proxy_headers=False, timeout_graceful_shutdown=CLOSE_S)
    hops.server_for(config, _drain).run()
