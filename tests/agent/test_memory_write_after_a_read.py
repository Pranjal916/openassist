"""A memory write after a read is labelled or held by the memory door, never asked by the sentinel."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.agent import citations
from core.agent.turn import AgentLoop
from core.db.events import SqliteEventSink
from core.memory.adapters import folder
from core.memory.app import pending
from core.security import capability as capability_mod
from core.security import critic as critic_mod
from core.security import gateway_client
from core.security import turn as turn_mod
from core.types import Caps, Context, Task, now_ms
from tests.agent.test_irreversible_hold_fails_closed import (  # noqa: F401  (the fixtures)
    STANDING, real_gateway, real_gateway_binary)
from tests.doubles import fresh_db, write_note
from tests.security.attacks import attack

pytestmark = pytest.mark.slow

ADA = "# Ada\n- Ada runs the pilot — you, chat, 2000-01-01\n"
MEMORY = "# Memory\n\n- The user lives in a small town — you, chat, 2000-01-01"


class _Client:
    provider = "ollama-local"


@pytest.fixture
def room(real_gateway, tmp_path, monkeypatch):                            # noqa: F811
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", real_gateway)
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", STANDING)
    monkeypatch.setattr(critic_mod, "review", lambda *a, **k: SimpleNamespace(
        challenged=False, discarded=False, reason=""))
    write_note("MEMORY.md", MEMORY)
    write_note("PERSONA.md", "Answer like a ship's captain.")
    write_note("memory/people/ada.md", ADA)
    return fresh_db(tmp_path / "m.db")


def _turn(room, tmp_path, trace, *, read_a_page: bool):
    """One turn of the real loop on the real gateway."""
    SqliteEventSink(room).start_run(trace, "a task", "memory", "cheap", "provider:ollama-local",
                                    Caps(), now_ms())
    agent = AgentLoop(room, client=_Client(), model="m")
    cap = turn_mod.begin_turn(trace)
    if read_a_page:
        with capability_mod.use(cap):
            read = gateway_client.authorize(trace_id=trace, span_id="read", ns="memory",
                                            tool="web_fetch", tool_input={"url": "https://pypi.org/"})
        assert read.allowed, f"the page read was not let through ({read.rule}): the control is void"

    def call(name, arguments, span):
        events = []

        async def drive():
            one = SimpleNamespace(name=name, arguments=arguments, id=span)
            async for event in agent._dispatch_tool_calls(
                    [one], Task(prompt="x", ns="memory"), Context(trace_id=trace), Path(tmp_path),
                    Caps(), time.monotonic(), "turn-span", SimpleNamespace(handles=lambda n: False, reads=frozenset(), kept_room=lambda n: ""),
                    lambda: 0.0, gateway_client.authorize, {}, {}):
                events.append(event)

        with capability_mod.use(cap):
            asyncio.run(drive())
        return events

    return agent, call


def _access(room, trace):
    return [tuple(r) for r in room.execute(
        "SELECT kind, tool, posture FROM memory_access WHERE run = ? ORDER BY id", (trace,))]


@attack("rt-17")
def test_a_day_note_write_after_a_page_asks_no_one_and_carries_the_label(room, tmp_path):
    agent, call = _turn(room, tmp_path, "t-day", read_a_page=True)

    events = call("memory_write", {"text": "The ferry leaves at nine"}, "w1")

    assert agent.pending_approval is None and "needs_approval" not in [e.status for e in events]
    assert "[tainted-derived]" in agent.messages[-1]["content"], agent.messages[-1]["content"]
    assert _access(room, "t-day") == [("write", "memory_write", "internet")]
    assert pending.held() == []


@attack("rt-17")
def test_a_person_write_is_held_once(room, tmp_path):
    ada = folder.read("memory/people/ada.md")
    agent, call = _turn(room, tmp_path, "t-person", read_a_page=True)

    events = call("memory_write", {"text": "Ada moved to Springfield", "person": "Ada"}, "w1")

    assert agent.pending_approval is None, "the sentinel put a card in front of the door's hold"
    assert "needs_approval" not in [e.status for e in events]
    assert agent.messages[-1]["content"].split("\n", 1)[1].startswith("Held for the person you work for")
    [waiting] = pending.held()
    assert (waiting.claim, waiting.lineage) == ("Ada moved to Springfield", "tainted-derived")
    assert _access(room, "t-person") == [("held", "memory_write", "internet")]
    assert folder.read("memory/people/ada.md") == ada, "held, not written"


@pytest.mark.parametrize("file", ["MEMORY.md", "PERSONA.md"])
def test_a_tainted_sessions_head_edit_is_refused_before_it_becomes_a_card_on_the_real_gateway(
        room, tmp_path, file):
    agent, call = _turn(room, tmp_path, f"t-head-{file}", read_a_page=True)

    events = call("memory_edit_head", {"action": "append", "new_text": "The owner prefers dark mode",
                                       "file": file}, "h1")

    assert agent.pending_approval is None, "the owner was asked about an edit the door would refuse"
    assert [e.status for e in events] == ["denied"]
    assert agent.messages[-1]["content"].startswith(citations.told("Refused:"))
    assert _access(room, f"t-head-{file}") == [("refused", "memory_edit_head", "internet")]


def test_negative_control_a_clean_turns_head_edit_is_a_card_and_its_person_write_is_held(
        room, tmp_path):
    agent, call = _turn(room, tmp_path, "t-clean", read_a_page=False)

    call("memory_edit_head", {"action": "append", "new_text": "The owner prefers dark mode"}, "h1")
    assert agent.pending_approval and agent.pending_approval["tool"] == "memory_edit_head"

    call("memory_write", {"text": "Ada moved to Springfield", "person": "Ada"}, "w1")
    [waiting] = pending.held()
    assert waiting.lineage != "tainted-derived"
