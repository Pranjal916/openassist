"""The claims' meaning vectors, made off the turns path: the backfill, and the pass after a write.

A claim is searchable by meaning once `claim_vectors` holds its vector (`core.memory.adapters.vectors`),
made by the embedder through hostd via `MemoryService.embed_missing`. A write (`index.upsert`), the
console's start and nightly curation `request` a pass, run on its own thread one at a time (once more if
asked meanwhile), embedding whatever is missing; until then a claim is found by keyword. `memory reindex`
runs one pass in the foreground.

A pass that cannot run says so as a failed receipt on Today under `JOB`, once a day per message. Switched
off on the Models page is the owner's choice, not a failure.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3

from core.db import migrate as migrations
from core.jobs import offthread
from core.memory.factory import service as memory_service
from core.jobs.scheduler import queue as queue_mod
from core.types import now_ms

__all__ = ["JOB", "run", "request", "subscribe", "unsubscribe"]

logger = logging.getLogger(__name__)

#: The name Today shows a failed pass under.
JOB = "memory-embed"
_A_DAY_MS = 86_400_000


def run(conn: sqlite3.Connection):
    """One embedding pass in this process (`MemoryService.embed_missing`): the `Embedded` it did. Never raises for an embedder that is off, down or slow."""
    return memory_service(conn).embed_missing()


def _say(why: str) -> None:
    """A failed pass as a receipt on Today, once a day for the same words. Never raises."""
    with contextlib.suppress(Exception), contextlib.closing(migrations.connect()) as conn:
        last = queue_mod.recent(conn, 1, job=JOB)
        if last and last[0]["status"] == "failed" and last[0]["reason"] == why and now_ms() - last[0]["scheduled_for"] < _A_DAY_MS:
            return
        queue_mod.record_failed(conn, JOB, why, trace_id="")


def _pass() -> None:
    with contextlib.closing(migrations.connect()) as conn:
        done = run(conn)
    if done.why and not done.off:
        logger.info("%s", done.why)
        _say(done.why)


_WORKER = offthread.Worker(lambda: _pass(), lambda exc: _say(f"memory is searched by keyword alone: the embedding pass could not start ({type(exc).__name__})"), name="memory-embed")


def request() -> None:
    """Ask for a pass and return at once. Never raises: a write's end and a job's finish call it."""
    _WORKER.poke()


def subscribe() -> None:
    """Have every note written to the index ask for a pass: the console does this once as it starts."""
    memory_service().watch_index(request)


def unsubscribe() -> None:
    memory_service().unwatch_index(request)
