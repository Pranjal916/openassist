"""The gateway's `/turns/begin` ttl ceiling fits every ttl core asks for (core never reads `expires_ms`, so a clamped turn's capability dies mid-run)."""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path

from core.agent.loop import relay
from core.clients import cell as cell_client
from core.jobs.scheduler import job as job_mod
from core.jobs.scheduler.schedule import load_jobs
from core.tools import watchread

ROOT = Path(__file__).resolve().parents[2]


def _policy() -> dict:
    return json.loads((ROOT / "config" / "policy.json").read_text())


def _routing_wall_clock() -> float:
    routing = json.loads((ROOT / "config" / "routing.json").read_text())
    return float(routing["interactive_caps"]["max_wall_clock_s"])


def test_the_shipped_ceiling_fits_the_scheduler_and_the_relay_asks():
    ceiling = _policy()["turn_ttl_secs_max"]
    handler_ask = job_mod.HANDLER_JOB_CAPABILITY_TTL_S
    relay_ask = _routing_wall_clock() + relay._JOB_CAPABILITY_MARGIN_S
    assert ceiling >= handler_ask, f"a handler job asks {handler_ask}s, the ceiling is {ceiling}s"
    assert ceiling >= relay_ask, f"a routed job asks {relay_ask}s, the ceiling is {ceiling}s"
    assert ceiling >= relay._DEFAULT_WALL_CLOCK_S + relay._JOB_CAPABILITY_MARGIN_S


def test_an_absent_ceiling_is_the_same_documented_default_and_fits_too():
    source = (ROOT / "gateway/internal/policy/jobs.go").read_text()
    default = int(re.search(r"DefaultTurnTTLSecsMax = (\d+)", source).group(1))
    assert default >= job_mod.HANDLER_JOB_CAPABILITY_TTL_S
    assert default >= _routing_wall_clock() + relay._JOB_CAPABILITY_MARGIN_S


def test_the_shipped_job_manifests_fit_a_handler_jobs_ask():
    """Every handler job's ceiling fits its ask (one attempt and the margin, `Job.capability_s`); a space's watch read keeps its own shorter ceiling, never below a read's own wait."""
    scheduled = {job.name: job for job in load_jobs(ROOT / "config" / "schedule.json") if job.handler}
    for name, job in _policy()["jobs"].items():
        if name == watchread.JOB:
            assert job["ttl_secs_max"] >= inspect.signature(cell_client.post_read).parameters["timeout"].default, name
        elif name in scheduled:
            assert job["ttl_secs_max"] >= scheduled[name].capability_s(), name
        else:
            assert job["ttl_secs_max"] >= job_mod.HANDLER_JOB_CAPABILITY_TTL_S, name
    assert scheduled["verify-chain"].capability_s() == job_mod.HANDLER_JOB_CAPABILITY_TTL_S + job_mod.HANDLER_JOB_CAPABILITY_MARGIN_S, "control: the loop above saw the shipped schedule"
