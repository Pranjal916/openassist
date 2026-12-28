"""A task's occurrence is named `task-leg:<id>` (docs/specs/park-resume.md, "One tap, one call")."""

from __future__ import annotations

import asyncio

from core.jobs.scheduler import queue as queue_mod
from core.jobs.scheduler.daemon import run_job
from core.security.gateway_client import TASK_LEG_PREFIX
from tests.scheduler.test_daemon import FakeOutcome, job
from core.agent.loop.bootstrap import SCHEDULER_LOOP


def test_a_tasks_occurrence_runs_under_a_task_leg_trace_the_queue_already_knows(db, monkeypatch):
    seen = {}

    async def fake(conn, request, **kwargs):
        seen["queue"] = queue_mod.state_of(conn, "nightly", 1)["trace_id"]
        seen["request"] = request.trace_id
        return FakeOutcome(trace_id=request.trace_id)

    monkeypatch.setattr("core.agent.loop.run.execute_task", fake)
    asyncio.run(run_job(db, job(), 1, job_run_id=queue_mod.claim(db, "nightly", 1), loop=SCHEDULER_LOOP))
    assert seen["request"].startswith(TASK_LEG_PREFIX) and len(seen["request"]) > len(TASK_LEG_PREFIX)
    assert seen["queue"] == seen["request"]


def test_two_occurrences_are_two_traces(db, monkeypatch):
    traces = []

    async def fake(conn, request, **kwargs):
        traces.append(request.trace_id)
        return FakeOutcome(trace_id=request.trace_id)

    monkeypatch.setattr("core.agent.loop.run.execute_task", fake)
    asyncio.run(run_job(db, job(), 1, job_run_id=queue_mod.claim(db, "nightly", 1), loop=SCHEDULER_LOOP))
    asyncio.run(run_job(db, job(), 2, job_run_id=queue_mod.claim(db, "nightly", 2), loop=SCHEDULER_LOOP))
    assert len(set(traces)) == 2
