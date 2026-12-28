"""`tools=memory` over the wire: the one value that narrows a turn, and where it is recorded."""
from __future__ import annotations

import asyncio
import concurrent.futures

import pytest
from fastapi.testclient import TestClient

from core import chat as chat_mod
from core.api import create_app
from tests.doubles import fresh_db
from core.inference import routewords
from core.agent.loop import run as run_mod
from core.agent.loop.outcome import RunRequest
from core.agent.subagents import tasks as subagents_mod
from tests.doubles import use_scripted_model

TOKEN = "tools-flag-token"


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client
    conn.close()


@pytest.fixture()
def launched(monkeypatch):
    seen: list = []

    def launch(_db_path, request, **kwargs):
        seen.append(request)
        done: concurrent.futures.Future = concurrent.futures.Future()
        done.set_result(None)
        return done

    monkeypatch.setattr(chat_mod.runbus_mod, "launch", launch)
    return seen


def _chat(client, **body):
    made = client.post("/api/v1/sessions", json={}).json()
    return client.post(f"/api/v1/sessions/{made['id']}/chat", json={"content": "what is open?", **body})


def test_tools_memory_rides_the_run_request(wired, launched):
    assert _chat(wired, tools="memory").status_code == 200
    assert [r.tools for r in launched] == ["memory"]


def test_a_turn_naming_no_tools_keeps_the_full_set(wired, launched):
    _chat(wired)
    _chat(wired, tools=None)
    assert [r.tools for r in launched] == [None, None]


@pytest.mark.parametrize("wider", ["all", "full", "", "Memory", ["memory"], 1, True])
def test_any_other_value_is_a_400_naming_the_allowed_ones(wired, launched, wider):
    refused = _chat(wired, tools=wider)

    assert refused.status_code == 400 and "['memory', 'without:<plugin>', 'heavy']" in refused.json()["detail"]
    assert launched == [], "a refused flag starts no run"


def test_about_frames_the_task_and_not_the_row(wired, launched):
    made = wired.post("/api/v1/sessions", json={}).json()
    wired.post(f"/api/v1/sessions/{made['id']}/chat",
               json={"content": "what is open?", "tools": "memory", "about": "what needs me"})

    assert "what needs me" in launched[0].framing and launched[0].text == "what is open?", "the frame rides beside the question; the question is what they typed"
    rows = wired.get(f"/api/v1/sessions/{made['id']}").json()["messages"]
    assert [m["content"] for m in rows if m["role"] == "user"] == ["what is open?"]


def test_about_without_the_flag_names_the_block_and_claims_no_memory_contract(wired, launched):
    _chat(wired, about="what needs me")

    assert "what needs me" in launched[0].framing and "memory alone" not in launched[0].framing


def test_about_with_the_memory_flag_adds_the_memory_alone_clause(wired, launched):
    _chat(wired, about="what needs me", tools="memory")

    assert "what needs me" in launched[0].framing and "memory alone" in launched[0].framing


def test_a_turn_with_no_about_is_sent_as_typed(wired, launched):
    _chat(wired, tools="memory")

    assert launched[0].text == "what is open?"


def test_about_is_cut_to_the_policy_bound(wired, launched):
    _chat(wired, about="x" * 5000)

    assert len(launched[0].text) < 400


def test_the_flag_is_a_fired_rule_on_the_run_row_and_has_words(db, monkeypatch):
    use_scripted_model(monkeypatch, lambda: None)

    async def executes(*args, **kwargs):
        return "ok", "done", 1

    monkeypatch.setattr(run_mod, "execute_provider", executes)
    flagged = asyncio.run(run_mod.execute_task(
        db, RunRequest(text="what is open?", interactive=True, tools="memory")))
    plain = asyncio.run(run_mod.execute_task(
        db, RunRequest(text="what is open?", interactive=True)))

    route = lambda t: db.execute("SELECT route FROM runs WHERE trace_id = ?", (t,)).fetchone()[0]
    assert "tools-narrowed(memory)" in route(flagged.trace_id)
    assert "tools-narrowed" not in route(plain.trace_id)
    assert subagents_mod.offered(db, flagged.trace_id) == {"memory_search", "memory_read"}
    assert "reading your memory" in routewords.route_words(["tools-narrowed(memory)"])


def test_the_flag_crosses_the_wire_to_the_room_and_back():
    request = RunRequest(text="x", tools="memory")

    assert RunRequest.from_dict(request.to_dict()) == request
