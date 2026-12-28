"""A task's own model: the owner's pick on the task's page, stored with the task."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.inference import modelcache
from core.jobs.scheduler import authored, queue as queue_mod
from core.jobs.scheduler.daemon import run_job
from core.jobs.scheduler.job import InvalidJob, Job
from core.jobs.scheduler.schedule import load_jobs
from tests.doubles import fresh_db
from core.agent.loop.bootstrap import SCHEDULER_LOOP

PICK = "ollama-local/qwen3.8"
CLOUD = "anthropic/claude-haiku-5"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    modelcache.remember("ollama-local", ["qwen3.8", "qwen2.5:7b-instruct"])
    modelcache.remember("anthropic", ["claude-haiku-5"])
    db_path = tmp_path / "openassist.db"
    fresh_db(db_path).close()
    return TestClient(create_app(db_path))


def _make(api, name="weekly_roundup", **over):
    made = api.post("/api/v1/schedule/tasks", json={"name": name, "task": "Say what changed this week.", "tz": "America/Los_Angeles", **over})
    assert made.status_code == 201, made.text


def _row(api, name="weekly_roundup"):
    return next(j for j in api.get("/api/v1/schedule").json()["jobs"] if j["name"] == name)


def test_a_task_runs_on_the_model_the_owner_picked_and_the_chain_when_none(api):
    _make(api)
    assert _row(api)["model"] == "", "a task nobody pinned runs on the chain"
    got = api.put("/api/v1/schedule/tasks/weekly_roundup/model", json={"model": PICK})
    assert got.status_code == 200 and got.json() == {"name": "weekly_roundup", "model": PICK, "allow_cloud": False}
    assert _row(api)["model"] == PICK
    (job,) = [j for j in load_jobs() if j.name == "weekly_roundup"]
    assert job.pick == ("ollama-local", "qwen3.8")
    assert api.put("/api/v1/schedule/tasks/weekly_roundup/model", json={"model": ""}).json()["model"] == ""
    assert _row(api)["model"] == "" and [j for j in load_jobs() if j.name == "weekly_roundup"][0].pick is None


def test_a_cloud_pick_is_the_owners_say_so_to_spend_and_a_local_pick_or_the_chain_takes_it_back(api):
    """A run held to this machine refuses a cloud model, so the pick that names one must carry the permission."""
    _make(api)
    assert _row(api)["allow_cloud"] is False
    assert api.put("/api/v1/schedule/tasks/weekly_roundup/model", json={"model": CLOUD}).json()["allow_cloud"] is True
    assert _row(api)["allow_cloud"] is True and _row(api)["model"] == CLOUD
    assert api.put("/api/v1/schedule/tasks/weekly_roundup/model", json={"model": PICK}).json()["allow_cloud"] is False
    api.put("/api/v1/schedule/tasks/weekly_roundup/model", json={"model": CLOUD})
    assert api.put("/api/v1/schedule/tasks/weekly_roundup/model", json={"model": ""}).json() == {"name": "weekly_roundup", "model": "", "allow_cloud": False}


def test_a_pick_is_kept_across_an_edit_of_the_task(api):
    _make(api)
    api.put("/api/v1/schedule/tasks/weekly_roundup/model", json={"model": PICK})
    assert authored.update("weekly_roundup", task="Say it shorter.").model == PICK


@pytest.mark.parametrize("body", [{"model": "not-a-pick"}, {"model": "ollama-local/not-listed"}, {"model": 7}, {}])
def test_only_a_model_an_enrolled_provider_lists_is_stored(api, body):
    _make(api)
    assert api.put("/api/v1/schedule/tasks/weekly_roundup/model", json=body).status_code == 400
    assert _row(api)["model"] == ""


def test_a_task_that_is_not_there_is_not_found_and_a_shipped_job_is_not_a_task(api):
    assert api.put("/api/v1/schedule/tasks/nobody/model", json={"model": PICK}).status_code == 404
    assert api.put("/api/v1/schedule/tasks/curate/model", json={"model": PICK}).status_code == 404


def test_a_reminder_runs_no_agent_so_it_has_no_model(api):
    _make(api, name="remind_me", kind="reminder", every="day", model=PICK)
    assert _row(api, "remind_me")["model"] == ""


def test_a_malformed_model_is_refused_by_the_job_and_costs_only_that_task_in_a_hand_edited_store(api, tmp_path):
    with pytest.raises(InvalidJob):
        Job.from_dict({"name": "x", "task": "t", "box": "console", "model": "no-slash"})
    with pytest.raises(InvalidJob):
        Job.from_dict({"name": "x", "task": "t", "box": "console", "model": 5})
    _make(api)
    _make(api, name="other_task")
    path = authored.path()
    path.write_text(path.read_text().replace('"name": "other_task"', '"name": "other_task", "model": "no-slash"'))
    assert [j.name for j in load_jobs() if j.name in ("weekly_roundup", "other_task")] == ["weekly_roundup"]


def test_the_run_is_handed_the_pick_as_its_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    conn = fresh_db(tmp_path / "t.db")
    seen = []

    class Outcome:
        status, trace_id, events, output, ok = "ok", "t1", 1, "done", True

    async def fake(conn, request, **kwargs):
        seen.append(request.provider)
        return Outcome()

    monkeypatch.setattr("core.agent.loop.run.execute_task", fake)
    for at, model in ((1, PICK), (2, "")):
        job = Job(name="nightly", task="do it", box="console", model=model)
        asyncio.run(run_job(conn, job, at, job_run_id=queue_mod.claim(conn, "nightly", at), loop=SCHEDULER_LOOP))
    assert seen == [("ollama-local", "qwen3.8"), None]
