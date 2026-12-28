"""The run's budget in units: a cached read is not spend, the model is told at 80%, gets one wrap-up call at 100%, and a resumed run continues the sum."""

from __future__ import annotations

import json

import pytest

from core.agent import budget
from core.agent.turn import AgentLoop
from core.cost.metering import units_of
from core.inference.model import ChatResult
from core.agent.loop import replay as replay_mod
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, allow_all, brain, drive, turn  # noqa: F401 -- `brain` is a fixture
from tests.agent.test_loop import pytestmark  # noqa: F401 -- the host lane


def _result(*, tokens_in=1_000, tokens_out=100, cached=0, metered=False):
    return ChatResult(text="", model="m", provider="p", tokens_in=tokens_in, tokens_out=tokens_out, cached_in=cached, metered=metered)


def test_a_cached_read_weighs_a_tenth_and_everything_else_full():
    assert units_of(_result(tokens_in=10_000, tokens_out=500, cached=9_000, metered=True)) == 500 + 1_000 + 900


def test_a_billed_provider_that_reports_no_split_pays_full_weight_whatever_the_prefix():
    assert units_of(_result(tokens_in=10_000, tokens_out=500, metered=True), prefix=9_000) == 10_500


def test_an_unbilled_call_with_no_split_is_estimated_by_the_unchanged_prefix_and_never_by_more_than_it_read():
    assert units_of(_result(tokens_in=10_000, tokens_out=500), prefix=9_000) == 500 + 1_000 + 900
    assert units_of(_result(tokens_in=1_000, tokens_out=0), prefix=9_000) == 100, "the prefix cannot be more than the call read"
    assert units_of(_result(tokens_in=10_000, tokens_out=500), prefix=0) == 10_500, "after a pass there is no unchanged prefix"


def test_an_unbilled_call_that_reports_a_split_is_not_estimated():
    assert units_of(_result(tokens_in=10_000, tokens_out=0, cached=2_000), prefix=9_000) == 8_000 + 200


@pytest.mark.parametrize("spent, stage", [(0, "ok"), (79, "ok"), (80, "notice"), (99, "notice"), (100, "wrap"), (119, "wrap"), (120, "stop"), (500, "stop")])
def test_the_budget_has_four_stages_at_80_100_and_120_percent(spent, stage):
    assert budget.stage(spent, 100) == stage


def test_a_cached_read_is_not_spend_so_a_long_task_does_not_die_after_25_calls_for_re_reading_its_prompt(brain, monkeypatch):  # noqa: F811
    """Gap 2 of the audit: every call's whole prompt, cached reads at full weight, ended a 200k run `budget_exceeded` after 25 to 30 calls even with compaction."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    calls = [ChatResult(text="", model="qwen2.5:7b-instruct", provider="ollama", tokens_in=20_000, cached_in=19_000, tokens_out=50, metered=True,
                        tool_calls=turn("", (f"c{i}", "memory_search", {"query": "bp"})).tool_calls) for i in range(30)]
    client = ScriptedClient(*calls, turn("all done"))
    events = drive(AgentLoop(brain, client=client), Task(prompt="x", ns="memory"), Context(), Caps(max_tokens=200_000, max_tool_calls=60, max_model_calls=60))
    assert events[-1].status == "ok", "31 calls x 20,000 tokens read is 620,000 at full weight and 31 x 2,950 units here"
    assert [e.units for e in events if e.kind == "model_call"][0] == 50 + 1_000 + 1_900


def test_an_unbilled_provider_is_charged_the_unchanged_prefix_at_a_tenth_from_the_second_call_on(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(turn("", ("c1", "memory_search", {"query": "bp"}), tokens_in=1_000, tokens_out=20),
                            turn("", ("c2", "memory_search", {"query": "bp"}), tokens_in=1_100, tokens_out=20), turn("done", tokens_in=1_300, tokens_out=10))
    events = drive(AgentLoop(brain, client=client), Task(prompt="x", ns="memory"), Context(), Caps())
    weights = [e.units for e in events if e.kind == "model_call" and e.status == "ok"]
    assert weights[0] == 1_020, "the first call has no unchanged prefix: full weight"
    assert weights[1] == 20 + 100 + 100, "1,000 of its 1,100 tokens were the call before's prompt"
    assert weights[2] == 10 + 200 + 110


def test_the_model_is_told_once_at_80_percent_as_the_systems_own_line_never_as_a_user_row(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(turn("", ("c1", "memory_search", {"query": "bp"}), tokens_in=850, tokens_out=0),
                            turn("", ("c2", "memory_search", {"query": "bp"}), tokens_in=10, tokens_out=0), turn("done", tokens_in=10, tokens_out=0))
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps(max_tokens=1_000))
    assert events[-1].status == "ok"
    third = client.seen[2]
    notices = [m for m in third if m.get("name") == budget.CALL and "Budget notice" in str(m.get("content"))]
    assert len(notices) == 1 and "85%" in notices[0]["content"] and notices[0]["role"] == "tool"
    assert not any(m["role"] == "user" and "Budget" in str(m.get("content")) for m in third)
    assert not any(m.get("name") == budget.CALL for m in client.seen[0]), "nothing was said before the budget was 80% spent"


def test_the_wrap_up_call_runs_even_when_the_call_before_it_alone_passed_120_percent(brain, monkeypatch):  # noqa: F811
    """One call that takes the run from under 100% to over 120% still leaves the model its one call to say what is done and what is left."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(turn("", ("c1", "memory_search", {"query": "bp"}), tokens_in=900, tokens_out=100), turn("Done: A. Left: B.", tokens_in=50, tokens_out=10))
    adapter = AgentLoop(brain, client=client)
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(), Caps(max_tokens=500))
    assert events[-1].status == "ok" and adapter.last_output == "Done: A. Left: B." and len(client.seen) == 2
    assert not any(e.kind == "tool_call" for e in events)


def test_a_model_that_asks_for_tools_again_in_its_wrap_up_ends_the_run_budget_exceeded(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(*[turn("", (f"c{i}", "memory_search", {"query": "bp"}), tokens_in=300 * (i + 1), tokens_out=0) for i in range(5)])
    events = drive(AgentLoop(brain, client=client), Task(prompt="x", ns="memory"), Context(), Caps(max_tokens=500))
    assert events[-1].status == "budget_exceeded" and len(client.seen) == 3, "two calls spend it, one more is the wrap-up, and its tool call is the hard stop"
    assert "Not run: the run's budget is spent" in json.dumps(client.seen[2])


def test_a_resumed_run_continues_the_sum_of_units_and_an_old_row_counts_as_it_always_did(brain):  # noqa: F811
    def row(span, tokens_in, cache, out, units):
        brain.execute("INSERT INTO events (trace_id, span_id, ts, kind, tokens_in, tokens_out, cache_read, units, status, ns) VALUES ('t', ?, 1, 'model_call', ?, ?, ?, ?, 'ok', 'work')",
                      (span, tokens_in, out, cache, units))

    row("a", 100, 900, 50, 100 + 90 + 50)                # a unit-weighted row
    row("b", 100, 900, 50, 140)                         # an unbilled call: the estimate is what it was charged
    row("c", 200, 1_000, 30, None)                      # written before migration 149: tokens_in + cache_read + tokens_out
    brain.commit()
    assert replay_mod.prior_usage(brain, "t")[0] == 240 + 140 + 1_230


def test_the_budget_line_reaches_a_model_that_thinks_as_a_text_part_never_as_a_tool_use_it_did_not_begin():
    from core.inference import sdk_anthropic

    history = [{"role": "user", "content": "go"},
               {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "bash", "arguments": "{}"}}]},
               {"role": "tool", "tool_call_id": "c1", "name": "bash", "content": "ok"},
               *budget.exchange("budget-1", budget.notice(850, 1_000))]
    turns = sdk_anthropic.turns(history)
    assert [t["role"] for t in turns] == ["user", "assistant", "user"]
    assert all(b["type"] != "tool_use" or b["name"] == "bash" for t in turns for b in t["content"] if isinstance(t["content"], list))
    last = turns[-1]["content"]
    assert last[0]["type"] == "tool_result" and last[-1] == {"type": "text", "text": budget.notice(850, 1_000)}
