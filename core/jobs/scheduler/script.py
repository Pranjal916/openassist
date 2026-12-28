"""A script task (`Job.kind == "script"`): its body is a shell script, run once in the runner, with no model.

The runner has no network and holds no secret; the script stands in the workspace. The sentinel decides its one `bash` call under the
task's own capability, so the exec ticket binds this exact text. The console runs only the script the owner's tap approved (the terms
hold it, `core.security.taskterms`): any other text switches the task off and files its card again. Three failed runs in a row switch it off.
"""

from __future__ import annotations

import math
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from core import sandbox
from core.clients import cell as cell_client
from core.db import events
from core.jobs.scheduler import authored
from core.jobs.scheduler import queue as queue_mod
from core.jobs.scheduler.job import Job, script_sha256
from core.security import capability, exec_outcome, gateway_client, rails, taskcard, taskterms, turn
from core.tools import overlay as overlay_mod
from core.types import Caps, new_id, now_ms

__all__ = ["KEEP_BYTES", "OFF_AFTER", "CHANGED", "Ran", "run", "run_here", "switch_off", "after_failure", "wall_s", "script_sha256"]

#: How much of a run's output is kept as its result: the end, where a failure says why.
KEEP_BYTES = 4096
#: Failed runs in a row that switch a script task off.
OFF_AFTER = 3
SOURCE = TIER = ADAPTER = "script"
CHANGED = "Did not run: its script changed after you turned it on, so it is off and a new card shows you the script."


@dataclass(frozen=True)
class Ran:
    exit: int | None
    output: str = ""
    #: The row's reason when there is no exit code: "Refused · did not run: …", "Did not run: …" or "Failed · …".
    says: str = ""


def _tail(text: str) -> str:
    raw = (text or "").encode()
    return raw[-KEEP_BYTES:].decode(errors="ignore") if len(raw) > KEEP_BYTES else text or ""


def wall_s(job: Job) -> float:
    return float(min(job.caps.max_wall_clock_s, rails.required_positive_int("max_bash_seconds")))


def run_here(script: str, *, trace_id: str, ns: str, wall_s: float, authorize=None, lane=None) -> Ran:
    """Ask the sentinel for the one `bash` call, unattended, and run it in the workspace on its ticket. Never raises."""
    lane = lane or sandbox.current()
    try:
        boot = lane.boot_id(trace_id=trace_id) if sandbox.runner_expected() else ""
        if sandbox.runner_expected() and not boot:
            return Ran(None, says="Did not run: the runner did not answer")
        span, cwd = f"script-{uuid.uuid4().hex[:12]}", str(Path(os.environ.get(sandbox.WORKSPACE_ENV) or sandbox.DEFAULT_WORKSPACE))
        verdict = (authorize or gateway_client.authorize)(
            trace_id=trace_id, span_id=span, ns=ns, tool="bash", tool_input={"command": script}, cwd=cwd,
            declared_tools=["bash"], unattended=True, runner_boot=boot)
        if not verdict.allowed:
            return Ran(None, says=f"Refused · did not run: the sentinel refused it [{verdict.rule}]: {verdict.reason}")
        began = time.monotonic()
        got = lane.run(script, cwd=cwd, timeout_s=wall_s, trace_id=trace_id, ticket=verdict.exec_ticket)
        if got.status != "runner_unavailable":
            exec_outcome.report_exec_outcome(
                trace_id=trace_id, span_id=span, nonce=got.nonce, status=got.status, exit_code=got.exit, bytes_out=len(got.output.encode()),
                duration_ms=max(1, math.ceil((time.monotonic() - began) * 1000)), reason=got.reason)
    except Exception as exc:                                                    # noqa: BLE001
        return Ran(None, says=f"Failed · it stopped on an error ({type(exc).__name__})")
    if got.status == "ok":
        return Ran(got.exit, _tail(got.output))
    why = f"timed out after {wall_s:.0f} s" if got.status == "timeout" else f"{got.status} {got.reason}".strip()
    return Ran(None, _tail(got.output), f"Failed · {why}")


def switch_off(name: str) -> None:
    """The task's switch off and its terms gone, as the owner's Off does."""
    overlay_mod.clear_key("schedule", name, nest="jobs")
    taskterms.withdraw(name)


def _ran(job: Job, digest: str, trace_id: str) -> Ran:
    """The script run under the task's own capability: in the agent where there is one, else here."""
    try:
        held = turn.begin_turn(trace_id, task=job.name, ttl_s=wall_s(job) + 60)
    except turn.MintRefused as exc:
        return Ran(None, says=f"Did not run: the sentinel would not begin it ({exc})")
    if not held:                                    # an empty capability would fall back to the standing token
        return Ran(None, says="Did not run: this console holds no sentinel bearer")
    try:
        if not cell_client.configured():
            with capability.use(held):
                return run_here(job.task, trace_id=trace_id, ns=job.ns or "maintenance", wall_s=wall_s(job))
        got = cell_client.post_script(job.name, sha256=digest, trace_id=trace_id, capability=held, timeout=wall_s(job) + 30)
        return Ran(got.get("exit"), str(got.get("output") or ""), str(got.get("says") or ""))
    except (cell_client.CellUnavailable, cell_client.CellRefused) as exc:
        return Ran(None, says=f"Did not run: the agent could not take it: {exc}")
    finally:
        turn.end_turn(trace_id)


def run(conn: sqlite3.Connection, job: Job, job_run_id: int) -> tuple[str, str | None, str]:
    """Run one occurrence: `(queue status, trace id, reason)`. The output's last `KEEP_BYTES` are the run's result."""
    digest = script_sha256(job.task)
    agreed = taskterms.read().get(job.name, {}).get("instructions")
    if agreed is None or script_sha256(str(agreed)) != digest:
        switch_off(job.name)
        entry = next((e for e in authored.entries() if str(e.get("name")) == job.name), None)
        if entry is not None:
            taskcard.file(conn, entry)
        return "failed", None, CHANGED
    trace_id = f"{gateway_client.TASK_LEG_PREFIX}{new_id()}"
    sink = events.SqliteEventSink(conn)
    sink.start_run(trace_id, job.task, job.ns or "maintenance", TIER, ADAPTER, Caps(), now_ms(), source=SOURCE)
    with conn:
        conn.execute("UPDATE runs SET job = ? WHERE trace_id = ?", (job.name, trace_id))
    queue_mod.attach_trace(conn, job_run_id, trace_id)
    got = _ran(job, digest, trace_id)
    if got.exit == 0:
        sink.finish_run(trace_id, "ok", now_ms(), got.output or "(no output)")
        return "ok", trace_id, (got.output or "(no output)")[:500]
    reason = f"Exited {got.exit}" if got.exit is not None else got.says
    sink.finish_run(trace_id, "error", now_ms(), got.output or reason)
    return "failed", trace_id, reason


def after_failure(conn: sqlite3.Connection, job: Job, job_run_id: int) -> str:
    """For a run that just failed: switch the task off when the runs before it make `OFF_AFTER` failures in a row, and say so; "" otherwise.
    Only runs since the owner last switched it on count, and a "script changed" refusal (no trace) is none: it files a new card instead."""
    since = taskterms.switched_on_ms(job.name) or 0
    before = conn.execute("SELECT status FROM job_runs WHERE job = ? AND id != ? AND finished_ts IS NOT NULL AND trace_id IS NOT NULL "
                          "AND COALESCE(started_ts, 0) > ? ORDER BY id DESC LIMIT ?", (job.name, job_run_id, since, OFF_AFTER - 1)).fetchall()
    if len(before) < OFF_AFTER - 1 or any(row["status"] != "failed" for row in before):
        return ""
    switch_off(job.name)
    return f" · switched off after {OFF_AFTER} failed runs in a row; turn it on from its page"
