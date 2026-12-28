"""`recall_output(ref)` through the loop: a cleared tool output, returned from the run's own trace records."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from core.agent.turn import AgentLoop
from core.db.events import SqliteEventSink
from core.compaction.adapters import outputs as recall
from core.compaction.domain import clear, inline
from core.types import Caps, Context, Event, Task
from tests.doubles import asks_for_a_checkpoint, write_note
from tests.agent.test_loop import ScriptedClient, allow_all, brain, turn  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent.parent
WINDOW = 8192


def _recorded(conn, trace_id: str, span_id: str, says: str, ns: str = "memory") -> None:
    """One tool row as the room's sink writes it: the event, and its output beside it."""
    SqliteEventSink(conn).emit(Event(trace_id=trace_id, span_id=span_id, kind="tool_call",
                                     provider="ollama", model="m", tier="cheap",
                                     tool="bash", ns=ns, allowed=1, latency_ms=1,
                                     status="ok", says=says))


def test_another_run_s_call_id_returns_nothing(brain):  # noqa: F811
    """Scoped to THIS run: a model's call ids repeat across runs, and another run's output — another brain's, even — is not this run's to read."""
    _recorded(brain, "run-a", "call-1", "run a's output")
    said = recall.handle(brain, trace_id="run-b", ns="memory", conversation="", arguments={"ref": "call-1"})
    assert said.startswith("No output under ") and "this conversation" in said
    other_brain = recall.handle(brain, trace_id="run-a", ns="health", conversation="",
                                arguments={"ref": "call-1"})
    assert other_brain.startswith("No output under ")


def test_a_ref_is_required(brain):  # noqa: F811
    assert "needs a ref" in recall.handle(brain, trace_id="t", ns="memory", conversation="", arguments={})
    assert "needs a ref" in recall.handle(None, trace_id="t", ns="memory", conversation="", arguments=None)


def test_the_guard_allows_it_as_an_inert_read():
    policy = json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))
    assert recall.NAME in policy["allow"]
    table = (ROOT / "gateway" / "internal" / "effects" / "table.go").read_text(encoding="utf-8")
    entry = re.search(r'^\t"recall_output":\s*\{(?P<body>[^}]*)\}', table, re.MULTILINE)
    assert entry, "the gateway's effect table has no recall_output entry"
    assert "KindNone" in entry["body"] and '"ref"' in entry["body"]


class _Recorder(ScriptedClient):
    """The loop's scripted client, also noting which tools each loop call was offered."""

    def __init__(self, *turns):
        super().__init__(*turns)
        self.offered: list[list[str]] = []

    def chat(self, messages, **kwargs):
        system = str((messages[0] if messages else {}).get("content") or "")
        if not asks_for_a_checkpoint(messages) and not system.startswith(("You compress text",
                                                                          "You check whether one action")):
            self.offered.append([t["function"]["name"] for t in kwargs.get("tools") or []])
        return super().chat(messages, **kwargs)


def _leg(conn, adapter: AgentLoop, ctx: Context) -> list[Event]:
    sink = SqliteEventSink(conn)
    seen: list[Event] = []

    async def go():
        async for event in adapter.run_task(Task(prompt="read them all", ns="memory"), ctx,
                                            Caps()):
            sink.emit(event)
            seen.append(event)

    asyncio.run(go())
    return seen


def test_two_turns_whose_provider_sends_no_ids_keep_two_records(brain, monkeypatch):  # noqa: F811
    from core.inference.model import ChatResult, _parse_tool_calls

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    write_note("memory/first.md", "the first note " + "F" * 500)
    write_note("memory/second.md", "the second note " + "S" * 500)

    def no_id(path: str) -> ChatResult:
        return ChatResult(text="", model="m", provider="ollama", tokens_in=0, tokens_out=1,
                          tool_calls=_parse_tool_calls([{"type": "function", "function": {
                              "name": "memory_read", "arguments": json.dumps({"path": path})}}]))

    client = _Recorder(no_id("memory/first.md"), no_id("memory/second.md"),
                       turn("done", tokens_in=0))
    ctx = Context()
    events = _leg(brain, AgentLoop(brain, client=client), ctx)

    calls = [e for e in events if e.kind == "tool_call"]
    assert len(calls) == 2
    assert calls[0].span_id != calls[1].span_id, f"both calls are {calls[0].span_id!r}"
    first = recall.handle(brain, trace_id=ctx.trace_id, ns="memory", conversation="",
                          arguments={"ref": calls[0].span_id})
    assert "the first note" in first and first == calls[0].says


def test_a_run_that_clears_then_recalls_gets_the_whole_output_back(brain, monkeypatch):  # noqa: F811
    """A run that clears an output and recalls it gets the whole output back."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: WINDOW)
    for i in range(8):
        write_note(f"memory/big{i}.md", f"note {i} " + chr(65 + i) * 3000)

    # NO USAGE REPORTED (`tokens_in=0`), so every check is on the four-to-one estimate. The
    # scripted default of 20 would be a MEASUREMENT, and the trigger would believe it.
    reads = [turn("", (f"r{i}", "memory_read", {"path": f"memory/big{i}.md"}), tokens_in=0)
             for i in range(8)]
    client = _Recorder(*reads, turn("", ("rr", recall.NAME, {"ref": "r0"}), tokens_in=0),
                       turn("done", tokens_in=0))
    adapter = AgentLoop(brain, client=client)

    ctx = Context()
    events = _leg(brain, adapter, ctx)

    assert events[-1].status == "ok", adapter.last_output
    assert adapter.compactions and {r.rung for r in adapter.compactions} == {"clear"}, [r.line() for r in adapter.compactions]

    first, last = client.seen[0], client.seen[-1]
    original = next(m["content"] for m in client.seen[1] if m.get("tool_call_id") == "r0")
    assert "note 0" in original

    masked = next(m["content"] for m in last if m.get("tool_call_id") == "r0")
    assert masked != original and clear.is_stub(masked) and f'recall_output("{inline.ref_of(ctx.trace_id, "r0")}")' in masked, masked

    recalled = next(m["content"] for m in last if m.get("tool_call_id") == "rr")
    # Each result a model reads opens with its source number, so a recall is a source of its own.
    assert recalled.split("\n", 1)[1] == original.split("\n", 1)[1], (
        "recall did not return the output it masked")

    for kept in ("system", "user"):
        assert [m for m in last if m["role"] == kept] == \
            [m for m in first if m["role"] == kept], f"a {kept} message was rewritten"
    results = [m for m in last if m["role"] == "tool"]
    assert not clear.is_stub(results[-1]["content"]), results[-1]["content"][:80]

    assert all(recall.NAME in offered for offered in client.offered), (
        "a call of the run was not offered recall_output; a tool that joins mid-run moves the "
        "start of every later request")
    assert len({tuple(offered) for offered in client.offered}) == 1, (
        "the tool list changed between calls of one run")


def test_a_resumed_leg_recalls_a_ref_cleared_in_an_earlier_leg(brain, monkeypatch):  # noqa: F811
    """A resumed leg recalls a ref cleared in an earlier leg."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: WINDOW)
    for i in range(6):
        write_note(f"memory/leg{i}.md", f"leg note {i} " + chr(70 + i) * 3000)
    ctx = Context()

    reads = [turn("", (f"l{i}", "memory_read", {"path": f"memory/leg{i}.md"}), tokens_in=0)
             for i in range(6)]
    one = AgentLoop(brain, client=_Recorder(*reads, turn("paused here", tokens_in=0)))
    _leg(brain, one, ctx)
    masked = next(m["content"] for m in one.messages if m.get("tool_call_id") == "l0")
    assert clear.is_stub(masked), "leg one never cleared the oldest read"
    original = recall.handle(brain, trace_id=ctx.trace_id, ns="memory", conversation="",
                             arguments={"ref": "l0"})
    assert original.startswith("(memory/leg0.md)")

    client = _Recorder(turn("", ("again", recall.NAME, {"ref": "l0"}), tokens_in=0),
                       turn("done", tokens_in=0))
    two = AgentLoop(brain, client=client)
    two.messages = [*one.messages, {"role": "user", "content": "carry on"}]
    _leg(brain, two, ctx)

    assert recall.NAME in client.offered[0], "a resumed leg was not offered it on its first call"
    back = next(m["content"] for m in two.messages if m.get("tool_call_id") == "again")
    assert back.split("\n", 1)[1] == original, "the recall is a numbered source of its own"
