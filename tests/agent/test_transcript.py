"""The loop keeps one transcript per conversation, and no exit from it leaves a tool call without a result."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from core.agent import toolbox as tools_mod
from core.agent.turn import AgentLoop
from core.db.events import SqliteEventSink
from core.agent.loop import runbus as runbus_mod
from core.agent.loop.executors import _owned_loop
from core.agent.loop.outcome import RunRequest
from core.runs import cancel as cancel_mod
from core.runs.record import ToolResult
from core.security.gateway_client import Decision
from core.sessions import blocks as blocks_mod
from core.sessions import store as sessions_mod
from core.types import Caps, Context, Task, new_id, now_ms
from tests.agent.test_loop import ScriptedClient, allow_all, brain, drive, turn  # noqa: F401

pytestmark = pytest.mark.usefixtures("host_lane")

SYSTEM = "You are the assistant."


def _ask(conn, session, text: str):
    return sessions_mod.append(conn, session.id, "user", text)


def _answer_turn(conn, session, asked, client, *, caps: Caps | None = None, text: str | None = None,
                 trace: str | None = None):
    """One chat turn through the real executor seam (`_owned_loop`), the way the room runs it, and the thread's answer row after it."""
    trace = trace or new_id()
    request = RunRequest(text=text or asked.content, history_of=session.id, asked_id=asked.id, source="chat")
    runbus_mod.queue_run(conn, request, trace, conversation_id=session.id, anchor_message_id=asked.id)
    SqliteEventSink(conn).start_run(trace, asked.content, "memory", "cheap", "ollama", Caps(), now_ms())
    prior = sessions_mod.history_without(conn, session.id, asked.id)
    route = SimpleNamespace(model="qwen2.5:7b-instruct", caps=caps or Caps())

    async def go():
        return await _owned_loop(Task(prompt=text or asked.content, ns="memory"), route,
                                 Context(trace_id=trace, system_prompt=SYSTEM), SqliteEventSink(conn),
                                 conn=conn, client=client, prior=prior)

    status, output, _ = asyncio.run(go())
    sessions_mod.append_answer(conn, session.id, output, trace_id=trace, status=status)
    return trace, status


def _results(messages: list[dict]) -> set[str]:
    return {m["tool_call_id"] for m in messages if m.get("role") == "tool"}


def _asked(messages: list[dict]) -> set[str]:
    return {c["id"] for m in messages for c in m.get("tool_calls") or []}


# ----------------------------------------------------------------------------------- the carried transcript


# ------------------------------------------------------------------- every exit closes every call it asked for


def _two_writes(*, then="after"):
    return ScriptedClient(turn("", ("c1", "memory_write", {"text": "a"}), ("c2", "memory_write", {"text": "b"})), turn(then))


def _exits(brain, monkeypatch):
    """Each way a run ends with calls still owed: the scenario's client, caps, and what to do while the first call runs."""
    session = sessions_mod.create(brain, title="t")
    asked = _ask(brain, session, "write two notes")
    return session, asked


@pytest.mark.parametrize("exit_", ["stop", "tool_budget", "wall_clock", "crash", "approval"])
def test_every_exit_leaves_every_call_with_a_result(brain, monkeypatch, exit_):
    session, asked = _exits(brain, monkeypatch)
    trace_holder: dict = {}
    caps = Caps()
    decide = allow_all

    def perform(name, arguments, **kw):
        if exit_ == "stop":
            cancel_mod.request(brain, kw["trace_id"], by="owner", reason="test")
        if exit_ == "wall_clock":
            import time
            time.sleep(1.2)
        if exit_ == "crash":
            raise RuntimeError("a tool bug")
        return ToolResult("written")

    if exit_ == "tool_budget":
        caps = Caps(max_tool_calls=1)
    if exit_ == "wall_clock":
        caps = Caps(max_wall_clock_s=1.0)
    if exit_ == "approval":
        def decide(**kw):
            return Decision("need_approval", "irreversible-needs-approval", "Write is irreversible")
    monkeypatch.setattr(tools_mod, "perform", perform)
    monkeypatch.setattr("core.agent.turn.authorize", decide)

    client = _two_writes()
    if exit_ == "crash":
        with pytest.raises(RuntimeError, match="a tool bug"):
            _answer_turn(brain, session, asked, client, caps=caps)
        trace = brain.execute("SELECT trace_id FROM runs ORDER BY started_ts DESC LIMIT 1").fetchone()[0]
    else:
        trace, status = _answer_turn(brain, session, asked, client, caps=caps)
        # A conversation's turn at its step limit wraps up and ends `ok` (`core.runs.capped`); the call it did not run still has its result.
        assert status != "ok" or exit_ == "tool_budget", status
    trace_holder["trace"] = trace

    stored = [blocks_mod.to_message(json.loads(r[0])) for r in brain.execute(
        "SELECT block FROM run_blocks WHERE trace_id = ? ORDER BY seq", (trace,))]
    owed = _asked(stored) - _results(stored)
    # the one call waiting on the owner's card is answered by its own resume; every other call has its result now
    assert owed == ({"c1"} if exit_ == "approval" else set()), (exit_, stored)
    assert _asked(stored) == {"c1", "c2"}


def test_a_paused_run_checkpoints_a_conversation_the_provider_will_accept(brain, monkeypatch):
    session, asked = _exits(brain, monkeypatch)
    monkeypatch.setattr("core.agent.turn.authorize",
                        lambda **k: Decision("allow", "allowed", "ok") if k["span_id"] == "c1"
                        else Decision("need_approval", "irreversible-needs-approval", "irreversible"))
    monkeypatch.setattr(tools_mod, "perform", lambda name, arguments, **kw: ToolResult("written"))
    client = ScriptedClient(turn("", ("c1", "memory_write", {"text": "a"}), ("c2", "memory_write", {"text": "b"}),
                                 ("c3", "memory_write", {"text": "c"})))

    trace, status = _answer_turn(brain, session, asked, client)

    assert status == "needs_approval"
    messages = json.loads(brain.execute(
        "SELECT payload FROM checkpoints WHERE trace_id = ? AND kind = 'messages' ORDER BY seq DESC LIMIT 1",
        (trace,)).fetchone()[0])
    assert _asked(messages) - _results(messages) == {"c2"}, "the call the owner is asked about is the only one without a result"
    assert next(m for m in messages if m.get("tool_call_id") == "c3")["content"].startswith("Not run")


def test_a_stop_in_the_middle_of_a_group_tells_the_model_what_did_not_run(brain, monkeypatch):
    session, asked = _exits(brain, monkeypatch)
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)

    def perform(name, arguments, **kw):
        cancel_mod.request(brain, kw["trace_id"], by="owner", reason="test")
        return ToolResult("written")
    monkeypatch.setattr(tools_mod, "perform", perform)
    client = _two_writes()

    trace, _ = _answer_turn(brain, session, asked, client)

    follow = ScriptedClient(turn("fine"))
    _answer_turn(brain, session, _ask(brain, session, "carry on"), follow)
    replayed = follow.seen[0]
    assert _asked(replayed) == _results(replayed) == {"c1", "c2"}
    assert next(m for m in replayed if m.get("tool_call_id") == "c2")["content"].startswith("Not run")


# ---------------------------------------------------------------- the transcript is a sequence of events


def test_a_compaction_is_written_to_the_transcript_and_the_next_run_starts_from_it(brain, monkeypatch):
    from tests.agent.test_prefix_stable import _reads
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    # A window of 7,000 puts the inline cap above a 4,000-character read and, at a trigger of 60% of the room (2,971 tokens), the second call under the trigger and the third over it,
    # so a pass clears the first read.
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 7000)
    from tests.agent.test_prefix_stable import _trigger_at_sixty
    _trigger_at_sixty(monkeypatch)
    _reads("snap", 2)
    session = sessions_mod.create(brain, title="t")
    first = ScriptedClient(turn("", ("a", "memory_read", {"path": "memory/snap0.md"}), tokens_in=0),   # no measured size, so the estimate decides
                           turn("", ("b", "memory_read", {"path": "memory/snap1.md"}), tokens_in=0), turn("done", tokens_in=0))
    first.provider = "ollama-local"
    trace, status = _answer_turn(brain, session, _ask(brain, session, "read them"), first)
    assert status == "ok"

    snaps = brain.execute("SELECT COUNT(*) FROM run_blocks WHERE trace_id = ? AND kind = 'snapshot'", (trace,)).fetchone()[0]
    assert snaps > 0, "the run cleared what it read and wrote nothing down"

    second = ScriptedClient(turn("ok"))
    second.provider = "ollama-local"
    _answer_turn(brain, session, _ask(brain, session, "again"), second)

    replayed = json.dumps(second.seen[0])
    assert "A" * 200 not in replayed, "the next run was handed back the output the last one set aside"
    assert "[cleared:" in replayed


def test_a_run_with_no_thread_keeps_no_transcript(brain, monkeypatch):
    """A run outside any conversation writes no transcript blocks."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    drive(AgentLoop(brain, client=ScriptedClient(turn("", ("c1", "memory_search", {"query": "bp"})), turn("done"))),
          Task(prompt="x", ns="memory"), Context(), Caps())
    assert brain.execute("SELECT COUNT(*) FROM run_blocks").fetchone()[0] == 0


def test_source_numbers_continue_across_the_conversation(brain, monkeypatch):
    """A second run's first result is [Source 2], so two runs never both cite [1]."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    session = sessions_mod.create(brain, title="t")
    for question in ("one", "two"):
        client = ScriptedClient(turn("", ("c-" + question, "memory_search", {"query": "bp"})), turn("done"))
        _answer_turn(brain, session, _ask(brain, session, question), client)
    heads = [m["content"].split("\n", 1)[0] for m in client.seen[-1] if m.get("role") == "tool"]
    assert heads == ["[Source 1]", "[Source 2]"], heads
