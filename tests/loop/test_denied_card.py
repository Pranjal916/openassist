"""A card's Deny is "not this, carry on with what you may do": the skip marker rides the newest checkpoint."""

from __future__ import annotations

import asyncio

import pytest

from core.agent import citations
from core.agent.turn import AgentLoop
from core.db.events import SqliteEventSink
from core.agent.loop import replay as replay_mod
from core.runs.record import ToolResult
from core.types import Caps, Context, Task, now_ms
from tests.agent.test_loop import ScriptedClient  # the loop's own harness
from tests.doubles import fresh_db


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_BRAINS_DIR", str(tmp_path / "brains"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return fresh_db(tmp_path / "m.db")


def drive(adapter, task, ctx, caps):
    async def go():
        return [event async for event in adapter.run_task(task, ctx, caps)]
    return asyncio.run(go())


def _running_run(conn, trace_id):
    SqliteEventSink(conn).start_run(trace_id, "a task", "work", "cheap", "provider:ollama-local", Caps(), now_ms())
    return trace_id


def test_a_denied_policy_pause_carries_on_only_with_the_marker(brain):
    trace = _running_run(brain, "t-denied")
    brain.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (trace,))
    brain.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at,"
        " decided_at, decision) VALUES (?, 'c1', 'memory', 'bash',"
        " 'irreversible-needs-approval', 'held', ?, ?, 'denied')", (trace, now_ms(), now_ms()))
    brain.commit()
    replay_mod.checkpoint(brain, trace, "messages", [{"role": "user", "content": "a task"}])
    held = {"span_id": "c1", "tool": "bash", "arguments": {"command": "rm -rf /workspace/*"}}
    replay_mod.checkpoint(brain, trace, "pending_approval", held)
    assert not replay_mod.plan_resume(brain, trace).resumable
    replay_mod.checkpoint(brain, trace, "pending_approval", {**held, "skipped": True})
    assert replay_mod.plan_resume(brain, trace).resumable


def test_a_refused_call_is_reported_to_the_model_and_never_runs(brain, monkeypatch):
    executed = []
    monkeypatch.setattr("core.agent.turn.tools_mod.perform",
                        lambda *a, **k: executed.append(a) or ToolResult("ran"))
    trace = _running_run(brain, "t-refused")
    client = ScriptedClient()
    adapter = AgentLoop(brain, client=client, checkpointer=replay_mod.make_checkpointer(brain))
    adapter.approved_call = {"span_id": "c1", "tool": "bash", "arguments": {"command": "rm -rf /workspace/*"},
                             "skipped": True}
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id=trace), Caps())
    assert not executed
    denied = [e for e in events if e.kind == "tool_call"]
    assert denied and denied[0].status == "denied" and denied[0].allowed == 0
    tool_msgs = [m for m in client.seen[-1] if m.get("role") == "tool"]
    told = [m["content"] for m in tool_msgs if m["content"].startswith(citations.told("Not run: the person you work for said no"))]
    assert told, "the model is told the call did not run because the user said no"
    # The model repeated "the owner denied the call" to the person. It is told to say "you said no".
    assert "the owner" not in told[0].lower() and '"you said no to this"' in told[0]
