"""The summary request is the last normal request plus one trailing instruction, so a cloud call reads the cache; and what comes back is kept, retried or replaced by the fallback."""

from __future__ import annotations

import pytest

from core.compaction.adapters.summariser import ModelSummariser
from core.compaction.domain import checkpoint, numbers
from core.compaction.ports import Reply
from core.inference.model import ChatResult
from tests.compaction.fakes import Stub, ask, conversation, talk, with_tools


class Client:
    """A `ModelClient` that records exactly the keyword arguments it is called with."""

    provider = "anthropic"

    def __init__(self, *results):
        self.calls, self.results = [], list(results)

    def chat(self, messages, **kwargs):
        self.calls.append((list(messages), kwargs))
        return self.results.pop(0) if self.results else ChatResult(text="## Objective\nx", model="m", provider="anthropic", tokens_in=900, tokens_out=60, cached_in=800, metered=True)


TOOLS = [{"type": "function", "function": {"name": "bash"}}, {"type": "function", "function": {"name": "recall_output"}}]


def _summariser(client, **kw):
    return ModelSummariser(client, "m", ns="work", trace_id="t-1", tools=TOOLS, think=kw.pop("think", None), timeout_s=30, thinking=2_048, **kw)


def test_the_request_is_the_runs_own_messages_tools_and_model_plus_one_trailing_instruction(monkeypatch):
    from core.security import metered
    monkeypatch.setattr(metered, "record", lambda *a, **k: True)
    history = conversation(3, 500)
    client = Client()
    reply = _summariser(client).summarise([*history, {"role": "user", "content": "the instruction"}], target=2_000, cap=3_000)

    sent, kwargs = client.calls[0]
    assert sent[:-1] == history and sent[-1] == {"role": "user", "content": "the instruction"}
    assert kwargs["model"] == "m" and kwargs["tools"] == TOOLS and kwargs["think"] is None
    assert "tool_choice" not in kwargs, "a tool_choice change drops the message cache"
    assert reply.cached_in == 800 and reply.text.startswith("## Objective")


def test_a_thinking_field_the_normal_call_carried_is_carried_too(monkeypatch):
    from core.security import metered
    monkeypatch.setattr(metered, "record", lambda *a, **k: True)
    client = Client()
    _summariser(client, think=False).summarise([{"role": "user", "content": "x"}], target=2_000, cap=3_000)
    assert client.calls[0][1]["think"] is False


@pytest.mark.parametrize("target", [2_000, 10_000])
def test_the_wire_cap_is_the_summary_cap_plus_the_thinking_allowance_never_the_old_800(monkeypatch, target):
    """Every provider wants a number: the cap on the words (`compaction_summary_cap_percent` of the size asked for) and room for the thinking a model spends inside the same number."""
    from core.security import metered
    monkeypatch.setattr(metered, "record", lambda *a, **k: True)
    client = Client()
    cap = numbers.summary_cap(target)
    _summariser(client).summarise([{"role": "user", "content": "x"}], target=target, cap=cap)
    assert client.calls[0][1]["max_tokens"] == cap + 2_048 == int(target * 1.5) + 2_048 > 800


@pytest.mark.parametrize("percent, target, cap", [(150, 2_000, 3_000), (100, 2_000, 2_000), (125, 4_000, 5_000), (50, 2_000, 2_000)])
def test_the_summary_cap_is_the_owners_share_of_the_size_asked_for_and_never_below_it(percent, target, cap):
    assert numbers.summary_cap(target, percent) == cap


def test_the_engine_hands_the_summariser_the_cap_the_owner_set_and_fits_the_request_with_it():
    result, stub = ask(talk(24, 3_000), cap_percent=200)
    assert stub.targets == [2_000] and stub.caps == [4_000]
    default, stub = ask(talk(24, 3_000))
    assert stub.caps == [3_000]


def test_the_summariser_sees_the_tool_calls_by_name_and_arguments_and_asks_for_the_checkpoint_in_the_documented_headings():
    """Gap 4 of the audit: the summariser saw `[assistant] ` for a call and `[tool] exit 0` for its result, so it could not say which command produced a fact."""
    result, stub = ask(with_tools())
    sent = stub.requests[0]
    asked = [c for m in sent if m.get("tool_calls") for c in m["tool_calls"]]
    assert asked and asked[0]["function"]["name"] == "bash" and "step 0" in asked[0]["function"]["arguments"]
    last = sent[-1]
    assert last["role"] == "user" and last["content"].startswith("Stop here. Do not call a tool.")
    for heading in ("## Objective", "## Owner's requirements", "## Decisions", "## Done", "## Work state", "## Next move", "## Corrections", "## References"):
        assert heading in last["content"]


def test_the_size_asked_for_follows_the_content_and_an_earlier_checkpoint_is_updated_not_stacked():
    first, stub = ask(talk(24, 3_000))
    assert stub.targets == [2_000] and "Update it into one checkpoint" not in stub.requests[0][-1]["content"]
    grown = [*first.messages, *talk(24, 3_000)[1:]]
    second, stub2 = ask(grown, summariser=Stub())
    assert "An earlier checkpoint is above. Update it into one checkpoint" in stub2.requests[0][-1]["content"]
    assert sum(checkpoint.is_summary(m) for m in second.messages) == 1, "one checkpoint stands however many passes ran"


def test_a_reply_that_asks_for_a_tool_is_ignored_and_asked_once_more_then_the_fallback_is_written():
    stub = Stub("", Reply(text="I'll call a tool", called_tool=True, units=5), Reply(text="again", called_tool=True, units=5))
    result, _ = ask(talk(24, 3_000), summariser=stub)
    assert len(stub.requests) == 2 and result.record.outcome == "fallback" and "asked for a tool" in result.record.fallback
    assert result.record.summariser["units"] == 10, "both attempts are the run's spend"
    summary = next(m for m in result.messages if checkpoint.is_summary(m))
    assert "could not be written" in summary["content"] and "I'll call a tool" not in summary["content"]


def test_a_reply_that_asks_for_a_tool_once_and_then_answers_is_taken():
    stub = Stub("", Reply(text="x", called_tool=True), Reply(text="## Objective\nthe invoices"))
    result, _ = ask(talk(24, 3_000), summariser=stub)
    assert len(stub.requests) == 2 and result.record.outcome == "summarised"


def test_a_summariser_that_fails_or_times_out_leaves_a_deterministic_checkpoint_never_a_count_of_dropped_messages():
    result, _ = ask(with_tools(), summariser=Stub("", TimeoutError("no answer in 180 s")))
    assert result.record.outcome == "fallback" and "TimeoutError" in result.record.fallback
    summary = next(m for m in result.messages if checkpoint.is_summary(m))["content"]
    assert "step 0" in summary and "dropped" not in summary, "what ran is listed; nobody is told 'N messages were dropped'"
