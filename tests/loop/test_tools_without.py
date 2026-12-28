"""The turn flag `tools=without:<plugin>`: the refusal's "Send without GitHub's tools"."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from core.agent.context import sources as sources_mod
from core.db.events import SqliteEventSink
from core.agent.loop import toolflag
from core.agent.loop.outcome import RunRequest
from core.agent.subagents import spawn as spawn_mod
from core.types import Caps, Route, now_ms
from tests.doubles import fresh_db
from tests.plugins.store_room import world  # noqa: F401  (the fixture)

ALL_ON = {"tools": {"get_me": "allow", "create_issue": "ask", "search_code": "allow"}, "tier_override": None, "runtime": None, "files": []}
THREE = {"tools": ["get_me", "create_issue", "search_code"]}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return fresh_db(tmp_path / "w.db")


def _run(conn, trace, flag=None):
    route = toolflag.mark(Route("provider:ollama-local", "work", Caps()), flag)
    SqliteEventSink(conn).start_run(trace, "a task", "work", "cheap", "provider:ollama-local", Caps(), now_ms(),
                                    route=json.dumps(route.to_dict()), source="chat")
    return trace


def _plugins_of(attached) -> set[str]:
    return {spec["function"]["name"].split("__")[1] for spec in attached.specs}


def test_a_turn_sent_without_a_plugin_is_offered_the_others_and_a_plain_turn_all(world, conn):  # noqa: F811
    world.write("widgets", settings=ALL_ON, **THREE)
    world.write("gazette", settings=ALL_ON, **THREE)

    plain = sources_mod.attach_mcp(conn, trace_id=_run(conn, "t-plain"))
    without = sources_mod.attach_mcp(conn, trace_id=_run(conn, "t-without", "without:widgets"))

    assert _plugins_of(plain) == {"widgets", "gazette"}, "the control: any other turn is offered both"
    assert _plugins_of(without) == {"gazette"}
    assert not without.handles("mcp__widgets__get_me")


def test_it_is_this_turn_only_and_changes_no_setting(world, conn):  # noqa: F811
    world.write("widgets", settings=ALL_ON, **THREE)
    before = world.store.read("widgets").settings

    sources_mod.attach_mcp(conn, trace_id=_run(conn, "t-once", "without:widgets"))
    after_the_turn = sources_mod.attach_mcp(conn, trace_id=_run(conn, "t-next"))

    assert world.store.read("widgets").settings == before
    assert _plugins_of(after_the_turn) == {"widgets"}, "the next turn is offered it again"


def test_a_task_spawned_from_a_turn_sent_without_a_plugin_is_sent_without_it_too(world, conn):  # noqa: F811
    world.write("widgets", settings=ALL_ON, **THREE)
    world.write("gazette", settings=ALL_ON, **THREE)
    spec, route = spawn_mod.SubagentSpec(task="t", title="t"), SimpleNamespace(provider=None, role="chat")
    _run(conn, "parent", "without:widgets")

    for parent in (spawn_mod.parent_request(conn, "parent"),                                     # a resumed leg: read from the row
                   RunRequest(text="q", trace_id="parent", tools="without:widgets")):             # the live turn
        request = spawn_mod.request_for(spec, parent, route, trace_id="child")
        assert request.tools == "without:widgets"
        child = sources_mod.attach_mcp(conn, trace_id=_run(conn, "child", request.tools))
        assert _plugins_of(child) == {"gazette"}, "the task is offered what its parent was"
        conn.execute("DELETE FROM runs WHERE trace_id = 'child'")


def test_the_carried_flag_only_narrows(conn):
    spec, route = spawn_mod.SubagentSpec(task="t", title="t"), SimpleNamespace(provider=None, role="chat")
    _run(conn, "plain")
    _run(conn, "memory", "memory")
    for trace in ("plain", "memory"):
        assert spawn_mod.parent_request(conn, trace).tools is None
    assert spawn_mod.request_for(spec, RunRequest(text="q", trace_id="p"), route, trace_id="c").tools is None
    assert spawn_mod.request_for(spec, RunRequest(text="q", trace_id="p", tools="memory"), route, trace_id="c").tools is None
