"""`GET /api/v1/tools`: the tools a turn can be offered, by name."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from core.agent import toolbox
from core.api import create_app
from core.runs import offered as offered_mod
from tests.agent.test_local_window import _Attached
from tests.doubles import fresh_db

PLUGINS = [{"type": "function", "source": "mcp", "function": {"name": f"mcp__{plugin}__{tool}", "description": "d", "parameters": {"type": "object", "properties": {}}}}
           for plugin, tool in (("files", "list_directory"), ("github", "search_issues"))]


@pytest.fixture
def door(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    asked: list[tuple] = []

    def attach(_conn, trace_id=None, *, every=False):
        asked.append((trace_id,))
        return _Attached([spec for spec in PLUGINS if spec["function"]["name"].split("__")[1] != without(_conn, trace_id)])

    def without(conn_, trace_id):
        from core.agent.loop import toolflag

        return toolflag.without_of_run(conn_, trace_id)

    monkeypatch.setattr("core.api.v1.ops.attach_mcp", attach)
    yield TestClient(create_app(db_path)), conn
    conn.close()


def _chat_run(conn: sqlite3.Connection, trace_id: str, *, rules: str = "") -> None:
    """A foreground chat turn's row, as the route that started it left it, its route carrying the fired rules."""
    from core.sessions import store as sessions

    session = sessions.create(conn, title="t", source="chat")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id, source, route) "
                 "VALUES (?, 't', 'work', 'auto', '', 1, 'running', ?, 'chat', ?)", (trace_id, session.id, rules))
    conn.commit()


def test_the_read_names_every_built_in_tool_and_the_one_that_rides_every_call(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db_path = tmp_path / "openassist.db"
    fresh_db(db_path).close()

    got = TestClient(create_app(db_path)).get("/api/v1/tools")

    assert got.status_code == 200, got.text
    assert got.json()["builtin"] == [*toolbox.tool_names(), "recall_output"]
    assert {"memory_search", "web_fetch", "bash"} <= set(got.json()["builtin"])


def test_a_turn_with_no_flag_is_offered_every_built_in_and_every_plugin_tool(door):
    client, conn = door
    _chat_run(conn, "t-all")

    got = client.get("/api/v1/tools", params={"trace": "t-all"}).json()

    assert set(toolbox.tool_names()) - {"heavy"} <= set(got["builtin"]) and "recall_output" in got["builtin"]
    assert "heavy" not in got["builtin"]
    assert got["plugins"] == ["mcp__files__list_directory", "mcp__github__search_issues"]


def test_a_memory_turn_is_offered_the_two_readers_and_no_plugin(door):
    client, conn = door
    _chat_run(conn, "t-memory", rules="tools-narrowed(memory)")

    got = client.get("/api/v1/tools", params={"trace": "t-memory"}).json()

    assert set(got["builtin"]) == {"memory_search", "memory_read", "recall_output"} and got["plugins"] == []


def test_a_turn_sent_without_a_plugin_is_offered_none_of_its_tools(door):
    client, conn = door
    _chat_run(conn, "t-without", rules="tools-narrowed(without:github)")

    got = client.get("/api/v1/tools", params={"trace": "t-without"}).json()

    assert got["plugins"] == ["mcp__files__list_directory"] and "bash" in got["builtin"]


def test_the_read_with_no_trace_names_every_plugin_tool_too(door):
    client, _conn = door

    got = client.get("/api/v1/tools").json()

    assert got["builtin"] == [*toolbox.tool_names(), "recall_output"]
    assert got["plugins"] == ["mcp__files__list_directory", "mcp__github__search_issues"]


def _offer(conn: sqlite3.Connection, trace_id: str, names: list[str]) -> None:
    """What the loop stored on the run when its leg began (`core.runs.offered`)."""
    offered_mod.record(conn, trace_id, names)
    conn.commit()


def test_the_plugins_half_is_what_the_turn_was_offered_not_what_is_installed_now(door, monkeypatch):
    """A plugin installed after the turn is not one it was offered, and one removed since still is: the list the loop stored on the run is the answer, and no attach is made."""
    client, conn = door
    _chat_run(conn, "t-old")
    _offer(conn, "t-old", ["mcp__files__list_directory", "mcp__gone__fetch"])
    asked = []
    monkeypatch.setattr("core.api.v1.ops.attach_mcp", lambda _conn, trace_id=None, **_: asked.append(trace_id) or _Attached(PLUGINS))

    got = client.get("/api/v1/tools", params={"trace": "t-old"}).json()

    assert got["plugins"] == ["mcp__files__list_directory", "mcp__gone__fetch"], "github is installed now and was not offered; gone is not installed now and was"
    assert got["plugins_from"] == "turn" and asked == []


def test_a_turn_offered_no_plugin_is_offered_none_though_two_are_installed(door):
    client, conn = door
    _chat_run(conn, "t-none")
    _offer(conn, "t-none", [])

    got = client.get("/api/v1/tools", params={"trace": "t-none"}).json()

    assert got["plugins"] == [] and got["plugins_from"] == "turn"


def test_a_run_with_no_stored_list_falls_back_to_the_installed_set_and_says_so(door):
    """A run from before the column: today's answer, named as the fallback so a screen does not take it for the turn's own."""
    client, conn = door
    _chat_run(conn, "t-before")

    got = client.get("/api/v1/tools", params={"trace": "t-before"}).json()

    assert got["plugins"] == ["mcp__files__list_directory", "mcp__github__search_issues"]
    assert got["plugins_from"] == "installed_fallback"


def test_the_fallback_still_honours_the_flags_the_turn_carried(door):
    client, conn = door
    _chat_run(conn, "t-without-old", rules="tools-narrowed(without:github)")

    got = client.get("/api/v1/tools", params={"trace": "t-without-old"}).json()

    assert got["plugins"] == ["mcp__files__list_directory"] and got["plugins_from"] == "installed_fallback"


def test_a_stored_value_that_is_no_list_falls_back_too(door):
    client, conn = door
    _chat_run(conn, "t-bad")
    conn.execute("UPDATE runs SET offered_plugin_tools = 'not json' WHERE trace_id = 't-bad'")
    conn.commit()

    got = client.get("/api/v1/tools", params={"trace": "t-bad"}).json()

    assert got["plugins"] == ["mcp__files__list_directory", "mcp__github__search_issues"] and got["plugins_from"] == "installed_fallback"


def test_a_memory_turn_names_no_plugin_whatever_the_run_stored(door):
    client, conn = door
    _chat_run(conn, "t-memory-stored", rules="tools-narrowed(memory)")
    _offer(conn, "t-memory-stored", ["mcp__files__list_directory"])

    got = client.get("/api/v1/tools", params={"trace": "t-memory-stored"}).json()

    assert got["plugins"] == [] and got["plugins_from"] == "turn"


def test_a_trace_nobody_started_is_the_installed_set_as_a_fallback(door):
    client, _conn = door

    got = client.get("/api/v1/tools", params={"trace": "t-nobody"}).json()

    assert got["plugins"] == ["mcp__files__list_directory", "mcp__github__search_issues"] and got["plugins_from"] == "installed_fallback"


def test_with_no_trace_the_plugins_are_the_installed_set_and_not_a_fallback(door, monkeypatch):
    """Every plugin, whichever space names it: a chat in no space is offered fewer, and another space's plugin is still one a chat can call."""
    client, _conn = door
    asked = []
    monkeypatch.setattr("core.api.v1.ops.attach_mcp", lambda _conn, trace_id=None, **kw: asked.append((trace_id, kw)) or _Attached(PLUGINS))

    assert client.get("/api/v1/tools").json()["plugins_from"] == "installed" and asked == [(None, {"every": True})]
