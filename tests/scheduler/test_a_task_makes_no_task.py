"""A task cannot create another task: the line the Tasks page says, held in code."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from core.agent import toolbox as tools_mod
from core.api import create_app
from core.agent.context.context import _turn_tools
from core.jobs.scheduler import authored
from core.sessions import store as sessions_mod
from core.agent.subagents import tasks as subagents
from tests.doubles import fresh_db, parent_run

ROOM = {"Authorization": "Bearer a-live-turn-capability-not-a-real-secret"}
MAKES = "create_standing_task"
TASK = {"name": "friday_review", "task": "List the pull requests I still owe a review.", "every": "day", "at": "17:00", "tz": "America/Los_Angeles", "ns": "work"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    state, policy = tmp_path / "state", tmp_path / "policy"
    state.mkdir()
    policy.mkdir()
    for key, value in {"OPENASSIST_DATA_DIR": state, "OPENASSIST_POLICY_DIR": policy, "OPENASSIST_DB": state / "openassist.db",
                       "OPENASSIST_API_TOKEN": "the-owners-bearer-not-a-real-secret", "OPENASSIST_CELL_TOKEN": "the-cell-token-not-real",
                       "OPENASSIST_BRAINS_DIR": tmp_path / "brains", "OPENASSIST_BRIDGE_TOKEN_FILE": tmp_path / "bridge_token",
                       "OPENASSIST_AUDIT_DIR": tmp_path / "audit", "OPENASSIST_SCHEDULER": "1"}.items():
        monkeypatch.setenv(key, str(value))
    (tmp_path / "audit").mkdir()
    which = {"trace": "t-chat"}
    monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == "a-live-turn-capability-not-a-real-secret", which["trace"]))
    conn = fresh_db(state / "openassist.db")
    return SimpleNamespace(conn=conn, db=state / "openassist.db", which=which)


def test_a_chat_turn_is_offered_the_tool_and_no_task_run_is(world):
    conn = world.conn
    conversation = sessions_mod.create(conn, title="c").id
    chat = parent_run(conn, conversation)
    job = parent_run(conn, None, source="job", job="briefing")
    child = subagents.create_row(conn, chat, "span-1", title="t", task="x")
    assert MAKES in tools_mod.tool_names()
    assert MAKES in subagents.offered(conn, chat)
    assert MAKES not in subagents.offered(conn, job)
    assert MAKES not in subagents.offered(conn, child)


def test_a_run_that_cannot_be_read_is_not_offered_it_either(world):
    assert MAKES not in subagents.offered(world.conn, "no-such-run")
    assert MAKES not in subagents.offered(None, None)


def test_a_jobs_prompt_is_built_without_it_before_its_run_is_written(world):
    """The prompt is assembled before the row of a scheduled job exists, so the request says it is a job."""
    job = SimpleNamespace(source="job", job="briefing", tools=None)
    chat = SimpleNamespace(source="chat", job=None, tools=None)
    ctx = SimpleNamespace(trace_id="not-yet-a-row")
    assert MAKES not in _turn_tools(world.conn, job, ctx)
    assert MAKES in _turn_tools(world.conn, chat, ctx)


def test_the_door_refuses_a_task_runs_call_and_files_nothing(world):
    conn = world.conn
    job = parent_run(conn, None, source="job", job="briefing")
    child = subagents.create_row(conn, parent_run(conn, sessions_mod.create(conn, title="c").id), "span-1", title="t", task="x")
    client = TestClient(create_app(world.db))
    for trace in (job, child):
        world.which["trace"] = trace
        refused = client.post("/api/v1/courier/task", json=TASK, headers=ROOM)
        assert refused.status_code == 403 and "task_run" in refused.text and "cannot create another task" in refused.text, refused.text
    assert all(e.get("name") != "friday_review" for e in authored.entries())


def test_the_door_still_files_a_chats_task(world):
    conn = world.conn
    world.which["trace"] = parent_run(conn, sessions_mod.create(conn, title="c").id)
    made = TestClient(create_app(world.db)).post("/api/v1/courier/task", json=TASK, headers=ROOM)
    assert made.status_code == 201, made.text
    assert any(e.get("name") == "friday_review" for e in authored.entries())
