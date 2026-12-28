"""The loop's side of compaction, driven: the window decides, a clear costs no model call, a summary pass is two in a row from stopping, and a pass lets go of the pinned prefix."""

from __future__ import annotations

import json

from core.agent.turn import AgentLoop
from core.compaction.adapters import loop as loop_adapter
from core.compaction.domain import clear, numbers
from core.inference import window as window_mod
from core.sessions import store as sessions_mod
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, allow_all, brain, drive, turn  # noqa: F401 -- `brain` is a fixture
from tests.agent.test_loop import pytestmark  # noqa: F401 -- the host lane


def _thread(rounds: int, chars: int) -> list[dict]:
    out = [{"role": "user", "content": "please look into the invoices"}]
    for n in range(rounds):
        out += [{"role": "assistant", "content": "", "tool_calls": [{"id": f"call_{n}", "type": "function", "function": {"name": "memory_search", "arguments": json.dumps({"query": f"q{n}"})}}]},
                {"role": "tool", "tool_call_id": f"call_{n}", "name": "memory_search", "content": f"result {n} " + "x" * chars}]
    return out


def test_a_claude_sized_window_is_not_compacted_at_8k_tokens_as_it_was(brain, monkeypatch):  # noqa: F811
    """Gap 1 of the audit, at the loop: a 200,000-token model with a 20,000-token conversation was compacted before every call, because the trigger was a fixed 8,000."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 200_000)
    client = ScriptedClient(turn("done"))
    adapter = AgentLoop(brain, client=client, model="big")
    adapter.messages = _thread(18, 4_000)
    events = drive(adapter, Task(prompt="and now", ns="memory"), Context(), Caps())
    assert events[-1].status == "ok" and client.summarised == 0 and not adapter.compactions
    assert not any(clear.is_stub(str(m.get("content"))) for m in client.seen[0]), "nothing was cleared either"


def test_a_pass_that_clears_costs_no_model_call_and_a_pass_that_cannot_asks_for_the_checkpoint(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8_192)
    clearing = ScriptedClient(turn("done"))
    adapter = AgentLoop(brain, client=clearing, model="big")
    adapter.messages = [{"role": "system", "content": "s"}, *_thread(8, 4_000)]
    drive(adapter, Task(prompt="and now", ns="memory"), Context(), Caps())
    assert [r.rung for r in adapter.compactions] == ["clear"] and clearing.summarised == 0
    assert any(clear.is_stub(str(m.get("content"))) for m in clearing.seen[0])

    summarising = ScriptedClient(turn("done"))
    adapter = AgentLoop(brain, client=summarising, model="big")
    adapter.messages = [{"role": "system", "content": "s"}, *[{"role": "user" if i % 2 == 0 else "assistant", "content": f"line {i} " + "x" * 2_500} for i in range(14)]]
    drive(adapter, Task(prompt="and now", ns="memory"), Context(), Caps())
    assert [r.rung for r in adapter.compactions] == ["summary"] and summarising.summarised == 1


def test_two_summary_passes_that_did_not_help_stop_the_automatic_ones_and_the_guard_says_so(brain, monkeypatch):  # noqa: F811
    from core.compaction.domain.record import CompactionRecord

    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8_192)

    adapter = AgentLoop(brain, client=ScriptedClient(), model="big")
    record = CompactionRecord(rung="summary", outcome="summarised", caller="auto", trigger=10_000, window=16_384, basis="measured", before=11_000, after=9_000, freed=2_000)
    for expected in (False, True):
        adapter._pending_compaction = record
        adapter.compactions.append(record)
        adapter._judge_pass(9_000)                                  # 90% of the trigger: above the 85% line
        assert adapter._compaction_stopped is expected
    adapter._pending_compaction = record
    adapter.compactions.append(record)
    adapter._judge_pass(5_000)
    assert adapter._compaction_stopped is False and adapter._ineffective == 0, "one pass that helped starts the count again"
    adapter._compaction_stopped = True
    adapter.messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "x" * 90_000}]
    assert window_mod.COMPACTION_STOPPED.strip()[:30] in adapter._cannot_fit([])


def test_a_conversation_whose_last_two_passes_were_ineffective_starts_the_next_run_stopped(brain):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    for n in (1, 2):
        brain.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES (?, ?, 1, 'x', 'work', 'mid', 'ollama', 'ok')", (f"old-{n}", session.id))
        brain.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)", (f"s{n}", f"old-{n}", json.dumps({"outcome": "ineffective"})))
    brain.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES ('now', ?, 2, 'x', 'work', 'mid', 'ollama', 'running')", (session.id,))
    brain.commit()
    adapter = AgentLoop(brain, client=ScriptedClient(), model="big")
    adapter._seed_compaction_stop("now")
    assert adapter._compaction_stopped is True


def test_the_owners_summariser_role_is_used_when_set_and_the_runs_own_model_otherwise(monkeypatch):
    run_client = object()
    assert loop_adapter.chosen(run_client, "big") == (run_client, "big")
    monkeypatch.setattr(loop_adapter.dial_mod, "current", lambda: type("D", (), {"summariser": lambda self: ("anthropic", "small")})())
    from core.inference import model as model_mod
    built = object()
    monkeypatch.setattr(model_mod, "client_for", lambda **kw: built if kw["model"] == "small" else None)
    assert loop_adapter.chosen(run_client, "big") == (built, "small")
    monkeypatch.setattr(model_mod, "client_for", lambda **kw: (_ for _ in ()).throw(model_mod.ModelUnavailable("no key")))
    assert loop_adapter.chosen(run_client, "big") == (run_client, "big"), "a role that cannot be built falls back to the run's model"


def test_a_summary_pass_lets_go_of_the_pinned_prefix_and_a_clear_does_not(brain):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    brain.execute("UPDATE sessions SET context_block = 'old persona and MEMORY.md head', context_paths = '[]', context_ns = 'memory' WHERE id = ?", (session.id,))
    brain.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES ('t-1', ?, 1, 'x', 'memory', 'mid', 'ollama', 'running')", (session.id,))
    brain.commit()
    adapter = AgentLoop(brain, client=ScriptedClient(), model="big")
    system = {"role": "system", "content": "the old system message"}
    ctx = Context(trace_id="t-1", system_prompt="a fresher persona")
    task = Task(prompt="x", ns="memory")
    out = adapter._reread_system(task, ctx, system)
    assert out["content"].startswith("a fresher persona") and out is not system
    assert brain.execute("SELECT context_block FROM sessions WHERE id = ?", (session.id,)).fetchone()[0] is None, "the next turn reads the persona and the MEMORY.md head afresh"
    assert numbers.INEFFECTIVE_PASSES == 2


def test_a_summary_call_that_came_back_no_smaller_is_still_the_runs_spend_and_changes_nothing(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    client = ScriptedClient(summary="x" * 400_000)
    adapter = AgentLoop(brain, client=client, model="big")
    thread = [{"role": "system", "content": "s"}, *[{"role": "user" if i % 2 == 0 else "assistant", "content": f"line {i} " + "x" * 2_500} for i in range(24)]]
    adapter.messages = list(thread)
    spent = adapter._compacted(Task(prompt="x", ns="memory"), Context(trace_id="t-1"), Caps(), tools=[], caller="overflow")
    assert client.summarised == 1 and spent == 630 and adapter.messages == thread and not adapter.compactions


def test_a_summary_pass_tells_the_screen_it_is_compacting_and_when_it_is_over_and_a_clear_says_nothing(brain, monkeypatch):  # noqa: F811
    """The wait before the first word is the checkpoint being written: the owner is told, in a frame of the run's own topic, and told again when it ends ("Receipt per answer" in the LLD)."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8_192)
    said: list = []
    clearing = AgentLoop(brain, client=ScriptedClient(turn("done")), model="big")
    clearing.messages = [{"role": "system", "content": "s"}, *_thread(8, 4_000)]
    clearing.announce = lambda kind, trace, payload: said.append((kind, payload))
    drive(clearing, Task(prompt="and now", ns="memory"), Context(), Caps())
    assert [r.rung for r in clearing.compactions] == ["clear"] and said == []

    summarising = AgentLoop(brain, client=ScriptedClient(turn("done")), model="big")
    summarising.messages = [{"role": "system", "content": "s"}, *[{"role": "user" if i % 2 == 0 else "assistant", "content": f"line {i} " + "x" * 2_500} for i in range(14)]]
    summarising.announce = lambda kind, trace, payload: said.append((kind, payload))
    drive(summarising, Task(prompt="and now", ns="memory"), Context(), Caps())
    assert said == [("compacting", {"done": False, "on_machine": False, "budget_s": 180}), ("compacting", {"done": True, "trimmed": False})]


def test_every_model_call_records_the_window_its_prompt_is_measured_against_for_the_receipt(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 16_384)
    adapter = AgentLoop(brain, client=ScriptedClient(turn("done")), model="big")
    events = drive(adapter, Task(prompt="hello", ns="memory"), Context(), Caps())
    (call,) = [e for e in events if e.kind == "model_call"]
    assert call.timings["context_window"] == 16_384
    assert "context_assumed" not in call.timings, "a window somebody published is not an assumed one"


def test_a_call_whose_window_nobody_knows_says_the_window_it_is_measured_against_is_assumed(brain, monkeypatch):  # noqa: F811
    """The receipt's share is of the figure compaction falls back to when no window is known, so a turn on such a model is told it is a guess, not drawn as "Context 100%"."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: None)
    adapter = AgentLoop(brain, client=ScriptedClient(turn("done")), model="big")
    events = drive(adapter, Task(prompt="hello", ns="memory"), Context(), Caps())
    (call,) = [e for e in events if e.kind == "model_call"]
    assert call.timings["context_window"] == 32_768 and call.timings["context_assumed"] is True


def test_a_run_records_the_request_it_sends_once_and_again_only_when_it_changes(brain, monkeypatch):  # noqa: F811
    """The manual `/compact` repeats the last normal call's system message, tool list and `think` so a cloud provider reads the cache that call wrote: the run files what it sent, under the run ("/compact" in the LLD)."""
    from core.agent.loop import replay

    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 200_000)
    client = ScriptedClient(turn("", ("c1", "system_state", {}), tokens_in=0), turn("", ("c2", "system_state", {}), tokens_in=0), turn("done", tokens_in=0))
    adapter = AgentLoop(brain, client=client, model="big", checkpointer=replay.make_checkpointer(brain))
    ctx = Context()
    drive(adapter, Task(prompt="look", ns="memory"), ctx, Caps())
    held = [json.loads(r[0]) for r in brain.execute("SELECT payload FROM checkpoints WHERE trace_id = ? AND kind = 'request' ORDER BY seq", (ctx.trace_id,))]
    assert len(held) == 1, "three calls with one list and one system message are one record"
    names = [t["function"]["name"] for t in held[0]["tools"]]
    assert "recall_output" in names and held[0]["think"] is None and held[0]["system"] == client.seen[0][0]["content"]


def test_a_summary_that_comes_back_no_smaller_is_not_asked_for_again_before_every_model_call_but_when_the_history_has_grown(brain, monkeypatch):  # noqa: F811
    """Plugin schemas on a 32k model keep the prompt over the trigger while the folded middle is small: each step of the run paid a full summary call, up to 180 s, until the budget ended it."""
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    client = ScriptedClient(summary="x" * 400_000)
    adapter = AgentLoop(brain, client=client, model="big")
    thread = [{"role": "system", "content": "s"}, *[{"role": "user" if i % 2 == 0 else "assistant", "content": f"line {i} " + "x" * 2_500} for i in range(40)]]
    adapter.messages = list(thread)
    task, ctx = Task(prompt="x", ns="memory"), Context(trace_id="t-1")

    for _ in range(3):
        adapter._compacted(task, ctx, Caps(), tools=[])
    assert client.summarised == 1 and adapter.messages == thread, "three calls over the trigger, one summary asked for"

    adapter.messages = [*thread, *[{"role": "assistant" if i % 2 else "user", "content": f"more {i} " + "y" * 10_000} for i in range(3)]]     # about 7.5k tokens: past the rung-1 payoff
    adapter._compacted(task, ctx, Caps(), tools=[])
    assert client.summarised == 2, "the history grew by what a pass could pay for: it is tried again"


def test_a_forced_pass_after_a_provider_refusal_ignores_the_wait(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    client = ScriptedClient(summary="x" * 400_000)
    adapter = AgentLoop(brain, client=client, model="big")
    adapter.messages = [{"role": "system", "content": "s"}, *[{"role": "user" if i % 2 == 0 else "assistant", "content": f"line {i} " + "x" * 2_500} for i in range(40)]]
    task, ctx = Task(prompt="x", ns="memory"), Context(trace_id="t-1")
    adapter._compacted(task, ctx, Caps(), tools=[])
    adapter._compacted(task, ctx, Caps(), tools=[], caller="overflow")
    assert client.summarised == 2
