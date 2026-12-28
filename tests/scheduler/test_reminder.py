"""A reminder runs no agent (docs/specs/4-loop.md, "Standing tasks and reminders"): `Job.kind == "reminder"`."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.jobs.scheduler import authored, queue as queue_mod
from core.jobs.scheduler.daemon import run_job
from core.jobs.scheduler.schedule import load_jobs
from tests.doubles import fresh_db
from core.agent.loop.bootstrap import SCHEDULER_LOOP

OWNER = {"Authorization": "Bearer the-owners-bearer-not-a-real-secret"}


@pytest.fixture
def volumes(tmp_path, monkeypatch):
    state, policy = tmp_path / "state", tmp_path / "policy"
    state.mkdir()
    policy.mkdir()
    for key, value in {"OPENASSIST_DATA_DIR": state, "OPENASSIST_POLICY_DIR": policy, "OPENASSIST_DB": state / "openassist.db",
                       "OPENASSIST_API_TOKEN": "the-owners-bearer-not-a-real-secret", "OPENASSIST_SCHEDULER": "1"}.items():
        monkeypatch.setenv(key, str(value))
    fresh_db(state / "openassist.db").close()
    return state


@pytest.fixture
def door(volumes):
    return TestClient(create_app(volumes / "openassist.db"))


def _task(**over) -> dict:
    return {"name": "friday_review", "task": "List the pull requests I still owe a review.", "every": "week", "on": "fri", "at": "17:00", "tz": "America/Los_Angeles", "ns": "work", **over}


def test_reminder_runs_no_agent_lands_on_today(door, volumes, monkeypatch):
    """When its hour comes a reminder's words are the run's output, which is what Today draws for a task that delivers there, and nothing asked a model, minted a capability or called the sentinel."""
    authored.create(**_task(name="water_plants", task="Water the plants.", every="day", at="17:00", kind="reminder"))

    async def no_agent(*args, **kwargs):
        raise AssertionError("a reminder reached the agent pipeline")

    def no_capability(*args, **kwargs):
        raise AssertionError("a reminder minted a capability")

    monkeypatch.setattr("core.agent.loop.run.execute_task", no_agent)
    monkeypatch.setattr(SCHEDULER_LOOP, "execute_task", no_agent)
    monkeypatch.setattr("core.security.turn.begin_turn", no_capability)
    job = next(j for j in load_jobs() if j.name == "water_plants")
    conn = fresh_db(volumes / "openassist.db")
    job_run = queue_mod.claim(conn, "water_plants", 1)
    result = asyncio.run(run_job(conn, job, 1, job_run_id=job_run, loop=SCHEDULER_LOOP))
    assert result.status == "ok" and result.trace_id
    runs = door.get("/api/v1/runs", params={"job": "water_plants", "limit": 1}, headers=OWNER).json()["items"]
    assert len(runs) == 1 and runs[0]["output"] == "Water the plants." and runs[0]["status"] == "ok" and runs[0]["trace_id"] == result.trace_id
    scheduled = next(j for j in door.get("/api/v1/schedule", headers=OWNER).json()["jobs"] if j["name"] == "water_plants")
    assert scheduled["deliver"] == ["today"] and scheduled["last_status"] == "ok"
    # No card stands between the clock and the words: the manual gate is not reached for a reminder.
    assert conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == 0


def test_a_reminder_ignores_the_manual_gate_an_agent_task_has(volumes, monkeypatch):
    """A reminder written with `manual_approve` set (a hand-edited store) is still delivered: there is no agent for the gate to hold back."""
    authored.create(**_task(name="water_plants", task="Water the plants.", kind="reminder"))
    path = authored.path()
    import json
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["tasks"][0]["manual_approve"] = True
    path.write_text(json.dumps(stored), encoding="utf-8")
    conn = fresh_db(volumes / "openassist.db")
    job = next(j for j in load_jobs() if j.name == "water_plants")
    result = asyncio.run(run_job(conn, job, 1, job_run_id=queue_mod.claim(conn, "water_plants", 1), loop=SCHEDULER_LOOP))
    assert result.status == "ok" and conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == 0
