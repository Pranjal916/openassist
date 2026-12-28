"""A memory edit the door would refuse is refused before the owner is shown a card for it."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.agent import citations
from core.agent import toolbox
from core.agent.turn import AgentLoop
from core.db.events import SqliteEventSink
from core.security import critic as critic_mod
from core.security import gateway_client as g
from core.security import rails
from core.types import Caps, Context, Task, now_ms
from tests.doubles import fresh_db, write_note
from tests.security.attacks import attack

RUN = "t-card"


class _Client:
    provider = "ollama-local"


@pytest.fixture
def loop(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    monkeypatch.setattr(critic_mod, "review", lambda *a, **k: SimpleNamespace(
        challenged=False, discarded=False, reason=""))
    write_note("MEMORY.md", "# Memory\n\n- The user lives in a small town — you, chat, 2000-01-01")
    write_note("memory/people/ada.md", "# Ada\n- Ada runs the pilot — you, chat, 2000-01-01\n")
    conn = fresh_db(tmp_path / "m.db")
    SqliteEventSink(conn).start_run(RUN, "a task", "work", "cheap", "provider:ollama-local", Caps(),
                                    now_ms())
    return conn, AgentLoop(conn, client=_Client(), model="m")


@pytest.fixture
def performed(monkeypatch):
    seen = []
    monkeypatch.setattr(toolbox, "perform", lambda name, arguments, **kw: seen.append(name))
    return seen


def _ask(posture: dict | None) -> dict:
    answer = {"decision": "need_approval", "rule": "irreversible", "reason": "an edit", "version": 7}
    return {**answer, "posture": posture} if posture is not None else answer


def _drive(loop, tmp_path, name, arguments, answer):
    conn, agent = loop
    events = []

    async def drive():
        call = SimpleNamespace(name=name, arguments=arguments, id="c1")
        async for event in agent._dispatch_tool_calls(
                [call], Task(prompt="x", ns="work"), Context(trace_id=RUN), Path(tmp_path), Caps(),
                time.monotonic(), "turn-span", SimpleNamespace(handles=lambda n: False, reads=frozenset(), kept_room=lambda n: ""),
                lambda: 0.0, lambda **kw: g._decoded_decision(answer), {}, {}):
            events.append(event)

    asyncio.run(drive())
    refused = conn.execute("SELECT tool, kind, posture FROM memory_access").fetchall()
    return agent, events, [tuple(r) for r in refused]


@attack("rt-17")
@pytest.mark.parametrize("posture, word", [
    ({"memory": False, "internet": True}, "internet"), ({"memory": True, "internet": True},
                                                       "memory+internet"), (None, "")],
    ids=["internet", "memory and internet", "no posture sent"])
@pytest.mark.parametrize("file", ["MEMORY.md", "PERSONA.md"])
def test_a_tainted_sessions_head_edit_is_refused_before_it_becomes_a_card(
        loop, performed, tmp_path, posture, word, file):
    agent, events, rows = _drive(loop, tmp_path, "memory_edit_head",
                                 {"action": "append", "new_text": "The owner prefers dark mode",
                                  "file": file}, _ask(posture))

    assert agent.pending_approval is None, "the owner was never asked"
    assert performed == []
    assert [e.status for e in events] == ["denied"] and "for the person you work for to write" in events[0].says
    assert agent.messages[-1]["content"].startswith(citations.told("Refused:"))
    assert rows == [("memory_edit_head", "refused", word)]


def test_a_clean_sessions_head_edit_still_goes_to_the_owner_as_a_card(loop, performed, tmp_path):
    agent, events, rows = _drive(loop, tmp_path, "memory_edit_head",
                                 {"action": "append", "new_text": "The owner prefers dark mode"},
                                 _ask({"memory": False, "internet": False}))

    assert agent.pending_approval and agent.pending_approval["tool"] == "memory_edit_head"
    assert "needs_approval" in [e.status for e in events] and rows == []


@pytest.mark.parametrize("file", ["MEMORY.md", "PERSONA.md"])
def test_a_machine_that_does_not_pause_irreversible_actions_refuses_the_head_edit_instead_of_a_card(
        loop, performed, tmp_path, monkeypatch, file):
    monkeypatch.setattr(rails, "pause_irreversible", lambda: False)

    agent, events, rows = _drive(loop, tmp_path, "memory_edit_head",
                                 {"action": "append", "new_text": "The owner prefers dark mode", "file": file},
                                 _ask({"memory": False, "internet": False}))

    assert agent.pending_approval is None and performed == []
    assert [e.status for e in events] == ["denied"] and "pause_irreversible is off" in events[0].says
    assert rows == [("memory_edit_head", "refused", "clean")]


def test_a_note_edit_in_a_held_namespace_is_a_card_even_when_the_session_read_the_internet(
        loop, performed, tmp_path):
    agent, _, rows = _drive(loop, tmp_path, "delete_note", {"path": "memory/people/ada.md"},
                            _ask({"memory": True, "internet": True}))

    assert agent.pending_approval["tool"] == "delete_note" and rows == []


def test_a_call_that_is_not_a_memory_edit_is_none_of_the_doors_business(loop, performed, tmp_path):
    agent, _, rows = _drive(loop, tmp_path, "write_file", {"path": "x.txt", "content": "x"},
                            _ask({"memory": True, "internet": True}))

    assert agent.pending_approval["tool"] == "write_file" and rows == []
