"""`POST /job` on `core.cell.api` — the clock's own door into the agent."""

from __future__ import annotations


from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.cell import api
from core.jobs.scheduler.job import Job
from core.security import capability as capability_mod

TOKEN = "cell-token-for-this-suite-not-a-real-secret"


def _client(monkeypatch) -> TestClient:
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", TOKEN)
    app = FastAPI()
    api.mount(app)
    return TestClient(app)


def _bearer(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _a_job(**over) -> Job:
    base = dict(name="nightly-note", task="write tonight's note", ns="work", tier="cheap",
                allow_cloud=False, memory=True, memory_k=8)
    base.update(over)
    return Job(box="console", **base)


def test_the_route_needs_the_shared_bearer(monkeypatch):
    client = _client(monkeypatch)
    answer = client.post("/job", json={"job": "nightly-note", "trace_id": "t-1"})
    assert answer.status_code == 401, answer.text


def test_an_unknown_job_name_is_404(monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setattr("core.jobs.scheduler.schedule.load_jobs", lambda: [])
    answer = client.post("/job", json={"job": "nope", "trace_id": "t-1"},
                         headers=_bearer())
    assert answer.status_code == 404, answer.text


def test_a_missing_field_is_400(monkeypatch):
    """`nightly-note` is an agent-loop job here (`handler=""`, `_a_job()`'s default)."""
    client = _client(monkeypatch)
    monkeypatch.setattr("core.jobs.scheduler.schedule.load_jobs", lambda: [_a_job()])
    answer = client.post("/job", json={"job": "nightly-note"}, headers=_bearer())
    assert answer.status_code == 400, answer.text
    answer = client.post("/job", json={"trace_id": "t-1"}, headers=_bearer())
    assert answer.status_code == 400, answer.text


def test_the_job_is_looked_up_here_not_trusted_off_the_wire(monkeypatch):
    """The body carries only the name — the agent builds the `RunRequest` from its OWN copy of the schedule."""
    client = _client(monkeypatch)
    job = _a_job(allow_cloud=False)
    monkeypatch.setattr("core.jobs.scheduler.schedule.load_jobs", lambda: [job])

    seen = {}

    def _fake_launch(db_path, request, *, kind="chat", **kwargs):
        seen["request"] = request
        seen["kind"] = kind
        seen["capability"] = capability_mod.current()
        return object()

    monkeypatch.setattr("core.agent.loop.runbus.launch", _fake_launch)

    answer = client.post("/job", json={
        "job": "nightly-note", "kind": "job", "trace_id": "t-known",
        "capability": "a-capability-not-a-real-one",
        # IGNORED: a caller that sent its own caps or task does not get to spend more
        # than the shipped job allows.
        "task": "spend unboundedly", "allow_cloud": True,
    }, headers=_bearer())

    assert answer.status_code == 200, answer.text
    assert answer.json() == {"trace_id": "t-known", "accepted": True}

    request = seen["request"]
    assert request.trace_id == "t-known"
    assert request.job == "nightly-note"
    assert request.text == job.task, "the shipped job's own task did not win"
    assert request.allow_cloud is False, "the wire's own allow_cloud leaked past the lookup"
    assert request.unattended is True
    assert seen["kind"] == "job"
    assert seen["capability"] == "a-capability-not-a-real-one", (
        "runbus.launch did not run under the capability the console minted for this job")


def test_a_task_pinned_to_a_model_runs_on_it_in_the_agent_too_and_a_wire_pick_is_ignored(monkeypatch):
    """The agent reads the pick off its own copy of the schedule, as it reads `allow_cloud`: a body that names another model changes nothing."""
    client = _client(monkeypatch)
    monkeypatch.setattr("core.jobs.scheduler.schedule.load_jobs", lambda: [_a_job(model="ollama-local/qwen3.8")])
    seen = []
    monkeypatch.setattr("core.agent.loop.runbus.launch", lambda db_path, request, **kw: seen.append(request.provider))
    answer = client.post("/job", json={"job": "nightly-note", "trace_id": "t-1", "provider": ["anthropic", "claude-opus"]}, headers=_bearer())
    assert answer.status_code == 200, answer.text
    assert seen == [("ollama-local", "qwen3.8")]


def test_a_handler_job_is_refused_here_because_it_runs_in_the_console(monkeypatch):
    """A handler job (`curate`) runs where the clock runs it, asking its model there."""
    client = _client(monkeypatch)
    job = _a_job(handler="curate")
    monkeypatch.setattr("core.jobs.scheduler.schedule.load_jobs", lambda: [job])
    launched = []
    monkeypatch.setattr("core.agent.loop.runbus.launch", lambda *a, **k: launched.append(a))

    answer = client.post("/job", json={"job": "nightly-note", "job_run_id": 1,
                                       "capability": "a-capability-not-a-real-one",
                                       "tapped": True}, headers=_bearer())

    assert answer.status_code == 400, answer.text
    assert "handler job" in answer.text and "console" in answer.text
    assert launched == [], "a handler job was launched as an agent turn"
