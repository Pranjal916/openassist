"""A background task reaching the agent with no capability is refused before it starts."""

from __future__ import annotations

import contextlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.cell import api
from core.db import migrate as migrations
from core.agent.loop import runbus
from core.agent.loop.outcome import RunRequest
from tests.doubles import fresh_db

TOKEN = "cell-token-for-this-suite-not-a-real-secret"


@pytest.fixture
def room(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", TOKEN)
    fresh_db(migrations.db_path()).close()
    runbus._reset_for_tests()
    app = FastAPI()
    api.mount(app)
    client = TestClient(app)
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    return client


def _queued(trace_id: str, *, parent: str = "") -> None:
    with contextlib.closing(migrations.connect()) as conn:
        runbus.queue_run(conn, RunRequest(text="look it up", trace_id=trace_id), trace_id)
        if parent:
            with conn:
                conn.execute("UPDATE runs SET parent_trace_id = ? WHERE trace_id = ?",
                             (parent, trace_id))


def _row(trace_id: str):
    with contextlib.closing(migrations.connect()) as conn:
        return conn.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                            (trace_id,)).fetchone()


def test_a_parented_launch_without_a_capability_is_refused_up_front(room, monkeypatch):
    def no_door(*_a, **_k):
        raise AssertionError("a parented launch with no capability reached the turn")

    monkeypatch.setattr(runbus, "launch", no_door)
    _queued("t-child", parent="t-parent")

    answer = room.post("/turn", json={"request": RunRequest(
        text="look it up", trace_id="t-child").to_dict(), "kind": "subagent"})

    assert answer.status_code == 403, answer.text
    said = answer.json()["detail"]
    assert "started without the access its parent should pass on" in said
    assert "no capability was minted" in said
    row = _row("t-child")
    assert (row["status"], row["output"]) == ("error", said)


def test_a_parented_resume_without_a_capability_is_refused_up_front(room, monkeypatch):
    monkeypatch.setattr(api, "_resume_detached", lambda *_a, **_k: pytest.fail(
        "a parented resume with no capability reached the turn"))
    _queued("t-child", parent="t-parent")
    with contextlib.closing(migrations.connect()) as conn, conn:
        conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = 't-child'")
    monkeypatch.setattr(api.replay_mod, "plan_resume",
                        lambda *_a, **_k: type("Plan", (), {"resumable": True, "reason": ""})())

    answer = room.post("/resume", json={"trace_id": "t-child"})

    assert answer.status_code == 403, answer.text
    # NOT SETTLED `error`: a resume refused leaves the pause standing, as every other refused
    # resume does (`relay.resume_in_the_room`'s `resumed: false` ending).
    assert _row("t-child")["status"] == "needs_approval"


def test_a_root_launch_without_a_capability_runs_as_before(room, monkeypatch):
    """The control: a root turn has no parent to pass access on, so it launches."""
    launched = []
    monkeypatch.setattr(runbus, "launch",
                        lambda _db, request, **kw: launched.append(request.trace_id))
    _queued("t-root")

    answer = room.post("/turn", json={"request": RunRequest(
        text="hello", trace_id="t-root").to_dict()})

    assert answer.status_code == 200, answer.text
    assert launched == ["t-root"]
    assert _row("t-root")["status"] == "queued"


def test_a_parented_launch_that_carries_a_capability_runs(room, monkeypatch):
    """The other control: the refusal is the missing capability, not the parent."""
    launched = []
    monkeypatch.setattr(runbus, "launch",
                        lambda _db, request, **kw: launched.append(request.trace_id))
    _queued("t-child", parent="t-parent")

    answer = room.post("/turn", json={"request": RunRequest(
        text="look it up", trace_id="t-child").to_dict(), "capability": "cap-for-child"})

    assert answer.status_code == 200, answer.text
    assert launched == ["t-child"]
