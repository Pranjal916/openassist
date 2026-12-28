"""Tokens by context section: the cut points of a prompt, counted with the budget's own estimate."""

from __future__ import annotations

import json

from core.compaction.domain import units
from core.agent.context import sections
from core.cost.metering import event_for
from core.db.events import SqliteEventSink
from core.agent.loop import contextpin as contextpin_mod
from core.inference.model import ChatResult
from core.views.reads.trace import steps_of
from core.types import Caps, Context

PERSONA, MEMORY = "p" * 400, "m" * 1200


def _messages():
    system = "\n\n".join([PERSONA, "b" * 80, MEMORY])
    return [{"role": "system", "content": system},
            {"role": "user", "content": "u" * 40},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "function": {"name": "t"}}]},
            {"role": "tool", "content": "o" * 800, "tool_call_id": "1"},
            {"role": "user", "content": "w" * 120}]


def test_each_section_is_counted_with_the_budgets_own_estimate():
    got = sections.tokens_by_section(_messages(), Context(persona=PERSONA, memory=MEMORY))
    est = lambda text: units.estimate_tokens([{"content": text}])
    assert got["persona"] == est(PERSONA) == 100 and got["memory"] == est(MEMORY) == 300
    assert got["results"] == est("o" * 800) + units.estimate_tokens(
        [{"content": "", "tool_calls": _messages()[2]["tool_calls"]}])
    assert got["history"] == est("u" * 40) + est("w" * 120)
    assert got["system"] == units.estimate_tokens(_messages()[:1]) - 100 - 300
    assert sum(got.values()) == units.estimate_tokens(_messages())


def test_the_tool_list_the_call_offers_is_a_section_of_its_own_beside_the_tool_results():
    """The schemas lead the request and were the largest part of a local call, so the breakdown names them; `results` stays the tool results."""
    got = sections.tokens_by_section(_messages(), Context(persona=PERSONA, memory=MEMORY), 700)
    assert got["schemas"] == 700 and got["results"] == sections.tokens_by_section(_messages(), Context())["results"]
    assert sections.tokens_by_section(_messages(), Context())["schemas"] == 0


def test_a_run_with_no_memory_or_persona_counts_zero_for_them():
    got = sections.tokens_by_section(_messages()[1:2], Context())
    assert got["persona"] == got["memory"] == got["system"] == got["results"] == 0 and got["history"] == 10


def test_the_counts_ride_the_model_call_row_and_read_back_in_the_trace(db):
    sink = SqliteEventSink(db)
    sink.start_run("t-sec", "q", "work", "cheap", "provider:custom", Caps(), 1_000_000, raw_prompt="q",
                   model="stub")
    call = event_for(ChatResult(text="a", model="stub", provider="custom", tokens_in=10, tokens_out=1,
                                latency_ms=5, status="ok"), trace_id="t-sec", ns="work")
    counts = sections.tokens_by_section(_messages(), Context(persona=PERSONA, memory=MEMORY))
    call.timings = {**call.timings, "context_tokens": counts}
    sink.emit(call)
    step = next(s for s in steps_of(db, "t-sec")["steps"] if s["kind"] == "model_call")
    timings = step["timings"]
    assert (json.loads(timings) if isinstance(timings, str) else timings)["context_tokens"] == counts


def test_a_pinned_turn_counts_the_same_memory_as_the_turn_that_pinned_it(db):
    """Both turns enter the way `run.py` does (`Context(trace_id=...)`, no system prompt)."""
    from types import SimpleNamespace

    from core.agent.context.context import _assembled_context
    from core.sessions import store as sessions_mod

    session = sessions_mod.create(db, ns="work").id
    memory = "- a remembered claim. " * 20
    route = SimpleNamespace(adapter="provider:custom", ns="work", model="stub")
    request = SimpleNamespace(workdir_key=session, spoken=False, source=None)
    first, _ = _assembled_context(db, request, route, Context(trace_id="t1"), [], None, memory)
    pinned = contextpin_mod.pinned_context(db, session, "work")
    assert pinned is not None and first.memory == memory
    second, _ = _assembled_context(db, request, route, Context(trace_id="t2"), [], pinned, "")
    assert second.memory == memory
    supplement = "- fresh hit for this turn. " * 10

    def counts(ctx, tail=""):
        messages = [{"role": "system", "content": ctx.system_prompt},
                    {"role": "user", "content": "question" + tail}]
        return sections.tokens_by_section(messages, ctx), messages

    one, _ = counts(first)
    two, messages = counts(second, "\n\n" + supplement)
    assert one["memory"] > 0 and two["memory"] == one["memory"] == units.estimate_tokens(
        [{"content": memory}])
    assert two["system"] >= 0 and sum(two.values()) == units.estimate_tokens(messages)


def test_prompt_size_prints_a_new_chats_fixed_prompt_by_section_with_the_receipts_own_counter(db_conn, capsys, monkeypatch):
    """`openassist prompt-size` counts through `tokens_by_section`, the receipt's "What was sent", never a second path."""
    from core.cli.ops import _cmd_prompt_size
    from core.cli.parser import build_parser

    counted = []
    real = sections.tokens_by_section
    monkeypatch.setattr(sections, "tokens_by_section", lambda *a, **k: counted.append(real(*a, **k)) or counted[-1])
    args = build_parser().parse_args(["prompt-size"])
    assert args.func is _cmd_prompt_size and args.func(args) == 0
    [parts] = counted
    assert parts["persona"] > 0 and parts["system"] > 0 and parts["schemas"] > 0 and parts["history"] == parts["results"] == 0
    out = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in out] == [*parts, "total"]
    assert out[0].split()[1] == f"{parts['persona']:,}" and out[-1].split()[1] == f"{sum(parts.values()):,}"
