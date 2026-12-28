"""The loop writes the plugin tools its turn was offered on the run's row as each leg begins (`core.runs.offered`)."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.agent.turn import AgentLoop
from core.db.events import SqliteEventSink
from core.agent.loop import replay as replay_mod
from core.agent.loop import toolflag
from core.runs import offered as offered_mod
from core.agent.subagents import tasks as subagents_mod
from core.types import Caps, Context, Route, Task, now_ms
from tests.agent.test_loop import ScriptedClient, turn
from tests.doubles import fresh_db
from tests.tools.test_tool_search import BIG, attached

THREE = [("get_me", "Who am I", True), ("create_issue", "Make an issue", False), ("search_code", "Search code", True)]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_BRAINS_DIR", str(tmp_path / "brains"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return fresh_db(tmp_path / "m.db")


def _run(conn, trace="t-offer", *, flag=None):
    route = toolflag.mark(Route("provider:ollama-local", "work", Caps()), flag)
    SqliteEventSink(conn).start_run(trace, "a task", "work", "cheap", "provider:ollama-local", Caps(), now_ms(),
                                    route=json.dumps(route.to_dict()), source="chat")
    conn.execute("UPDATE runs SET conversation_id = NULL WHERE trace_id = ?", (trace,))
    conn.commit()
    return trace


def _leg(conn, trace, held, monkeypatch, client=None):
    """One leg of the run's turn, offered `held` by the attach, as `run_task` begins it."""
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: held)
    adapter = AgentLoop(conn, client=client or ScriptedClient(turn("done")), checkpointer=replay_mod.make_checkpointer(conn))
    adapter.offered = subagents_mod.offered(conn, trace)

    async def go():
        return [e async for e in adapter.run_task(Task(prompt="x", ns="work"), Context(trace_id=trace), Caps())]

    return asyncio.run(go())


def test_a_leg_stores_the_plugin_tools_it_was_offered_by_wire_name(conn, monkeypatch):
    trace = _run(conn)
    assert offered_mod.of_run(conn, trace) is None, "the control: nothing stored before the leg"

    _leg(conn, trace, attached(("github", THREE), ("files", [("list_directory", "List", True)])), monkeypatch)

    assert offered_mod.of_run(conn, trace) == ("mcp__github__get_me", "mcp__github__create_issue", "mcp__github__search_code", "mcp__files__list_directory")


def test_a_plugin_that_can_start_no_room_is_not_stored_because_the_model_is_not_shown_it(conn, monkeypatch):
    trace = _run(conn)

    _leg(conn, trace, attached(("github", THREE), ("files", [("list_directory", "List", True)]), down={"github"}), monkeypatch)

    assert offered_mod.of_run(conn, trace) == ("mcp__files__list_directory",)


def test_a_run_that_defers_its_plugins_stores_every_tool_it_may_call_and_not_only_the_pins(conn, monkeypatch):
    """Held back tools stay callable by name (`Attached.defer`), so a written-out call to one is a call the turn could have made."""
    trace = _run(conn)
    held = attached(("acme", [(name, description + " " + "x" * 4000, read) for name, description, read in BIG]))

    _leg(conn, trace, held, monkeypatch)

    assert held._shown is not None, "the control: this run is deferred, so the model was sent fewer tools than it may call"
    assert offered_mod.of_run(conn, trace) == tuple(f"mcp__acme__{name}" for name, _, _ in BIG)


def test_a_memory_turn_stores_no_plugin_because_the_loop_sends_none(conn, monkeypatch):
    trace = _run(conn, flag="memory")

    _leg(conn, trace, attached(("github", THREE)), monkeypatch)

    assert offered_mod.of_run(conn, trace) == ()


def test_a_turn_with_no_plugin_stores_an_empty_list_and_not_nothing(conn, monkeypatch):
    trace = _run(conn)

    _leg(conn, trace, attached(), monkeypatch)

    assert offered_mod.of_run(conn, trace) == ()


def test_a_later_leg_stores_what_it_was_offered(conn, monkeypatch):
    """A leg resumed after a card attaches the plugins again; a plugin installed in between is one that leg's model was shown."""
    trace = _run(conn)
    _leg(conn, trace, attached(("github", THREE)), monkeypatch)

    _leg(conn, trace, attached(("github", THREE), ("files", [("list_directory", "List", True)])), monkeypatch)

    assert offered_mod.of_run(conn, trace) == ("mcp__github__get_me", "mcp__github__create_issue", "mcp__github__search_code", "mcp__files__list_directory")


def test_what_is_stored_is_what_the_model_was_sent(conn, monkeypatch):
    """The stored names and the tool list of the model call come from one attach, so they cannot disagree about a plugin."""
    trace = _run(conn)
    sent: list[list[str]] = []

    class Recording(ScriptedClient):
        def chat(self, messages, *, model, tools=None, **kw):
            sent.append([t["function"]["name"] for t in tools or []])
            return super().chat(messages, model=model, tools=tools, **kw)

    _leg(conn, trace, attached(("github", THREE)), monkeypatch, client=Recording(turn("done")))

    assert [name for name in sent[0] if name.startswith("mcp__")] == list(offered_mod.of_run(conn, trace))


def test_a_run_with_no_row_still_runs(conn, monkeypatch):
    """The store has nowhere to write and says nothing: the turn goes on."""
    events = _leg(conn, "t-no-row", attached(("github", THREE)), monkeypatch)

    assert [e.status for e in events if e.kind == "model_call"] and offered_mod.of_run(conn, "t-no-row") is None
