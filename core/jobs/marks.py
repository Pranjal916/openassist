"""The private marks, rebuilt off the turns path (`docs/specs/3-gateway.md`, "Private marks").

The build is one pass over every note, so a turn's end, the curate job and every console change for the
room (`core/api/v1/roomdoor_memory.py`) call `request_rebuild`, which runs on its own thread one at a time
(once more if asked meanwhile). It builds from `MemoryService.private_spans` into the `/policy` volume,
where the sentinel reads it. A process with no approval key builds nothing, as `decision_mac` treats it.
A build whose input is unchanged and under `privatemarks.REFRESH_MS` old writes nothing; daily jobs keep
`written` well inside the sentinel's 36 hours (`contracts/private-marks.md`). The console also asks at
start (`core.cli.runs`). A failure is a failed receipt on Today under `JOB`, once a day per message; the
sentinel reads a missing or old file as absent, so the owner sees more cards meanwhile, never fewer.
"""

from __future__ import annotations

import contextlib
import logging

from core import datadir
from core.db import migrate as migrations
from core.jobs import offthread
from core.memory.factory import service as memory_service
from core.jobs.scheduler import queue as queue_mod
from core.security import decision_mac, privatemarks
from core.types import now_ms

__all__ = ["JOB", "rebuild_now", "request_rebuild"]

logger = logging.getLogger(__name__)

#: The name Today shows a failed export under, beside the scheduled jobs' receipts.
JOB = "private-marks"
_A_DAY_MS = 86_400_000


def rebuild_now() -> None:
    """Build the marks once and write them. Never raises: the caller is a turn's end or a job's."""
    secret = decision_mac.key()
    if not secret:
        return
    try:
        version, common = privatemarks.common_list()
        spans = memory_service().private_spans()
        same = privatemarks.digest(spans, secret, version)
        directory, at = datadir.policy_dir(), now_ms()
        if privatemarks.current(directory, same, at, secret):
            return
        data, refs = privatemarks.build(spans, secret, common=common, now_ms=at, spans_digest=same)
        privatemarks.write(directory, data, refs)
    except Exception as exc:                                              # noqa: BLE001
        logger.warning("the private marks were not exported", exc_info=True)
        _say(exc)


def _say(exc: Exception) -> None:
    """The failure as a receipt on Today. No note's text is in it: the error's type, and the operating
    system's words for an `OSError`."""
    said = exc.strerror if isinstance(exc, OSError) and exc.strerror else ""
    why = (f"the private marks were not exported ({type(exc).__name__}{': ' + said if said else ''}), "
           f"so more searches ask first until they are")
    with contextlib.suppress(Exception), contextlib.closing(migrations.connect()) as conn:
        last = queue_mod.recent(conn, 1, job=JOB)
        if last and last[0]["status"] == "failed" and last[0]["reason"] == why \
                and now_ms() - last[0]["scheduled_for"] < _A_DAY_MS:
            return
        queue_mod.record_failed(conn, JOB, why, trace_id="")


_WORKER = offthread.Worker(lambda: rebuild_now(), lambda exc: _say(exc), name="private-marks")          # looked up at call time


def request_rebuild() -> None:
    """Ask for a rebuild and return at once. Never raises: a turn's end and a job's finish call it."""
    if decision_mac.key():
        _WORKER.poke()
