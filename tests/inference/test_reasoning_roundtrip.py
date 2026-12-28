"""A provider's reasoning goes back to the model that produced it, and to no other."""

from __future__ import annotations

from types import SimpleNamespace

from core.agent.messages import _assistant_message
from core.inference import sdk_anthropic, sdk_openai
from core.inference.model import ChatResult, ToolCall

THOUGHT = {"type": "thinking", "text": "I should read it first", "signature": "sig-1"}
HIDDEN = {"type": "redacted_thinking", "data": "opaque-1"}


def _asked(**extra) -> dict:
    return {"role": "assistant", "content": "reading", "reasoning": [THOUGHT, HIDDEN],
            "produced_by": {"provider": "anthropic", "model": "claude-sonnet-5-5-20261001"},
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "memory_read", "arguments": "{\"path\": \"a.md\"}"}}], **extra}


def test_the_models_own_signed_thoughts_lead_their_turn_back_to_it():
    sent = sdk_anthropic.turns([{"role": "user", "content": "q"}, _asked(),
                                {"role": "tool", "tool_call_id": "c1", "name": "memory_read", "content": "r"}], "claude-sonnet-5-5")

    assert [b["type"] for b in sent[1]["content"]] == ["thinking", "redacted_thinking", "text", "tool_use"]
    assert sent[1]["content"][0] == {"type": "thinking", "thinking": "I should read it first", "signature": "sig-1"}
    assert sent[1]["content"][1] == {"type": "redacted_thinking", "data": "opaque-1"}


def test_another_models_thoughts_are_not_handed_to_this_one_and_its_words_stay():
    sent = sdk_anthropic.turns([{"role": "user", "content": "q"}, _asked()], "claude-opus-5-5")

    assert [b["type"] for b in sent[1]["content"]] == ["text", "tool_use"]


def test_a_model_whose_name_is_the_start_of_the_one_that_signed_is_not_that_model():
    """A name prefix is not the same model: its thoughts stay behind."""
    message = _asked(produced_by={"provider": "anthropic", "model": "claude-opus-4-5-20261001"})
    other = sdk_anthropic.turns([{"role": "user", "content": "q"}, message], "claude-opus-4")
    same = sdk_anthropic.turns([{"role": "user", "content": "q"}, message], "claude-opus-4-5")
    assert [b["type"] for b in other[1]["content"]] == ["text", "tool_use"]
    assert [b["type"] for b in same[1]["content"]][0] == "thinking"


def test_the_answer_carries_the_providers_reasoning_as_parts():
    """Signed and redacted thinking are kept whole on the answer."""
    blocks = [SimpleNamespace(type="thinking", thinking="why", signature="sig-9"),
              SimpleNamespace(type="redacted_thinking", data="d"),
              SimpleNamespace(type="text", text="hi")]
    message = SimpleNamespace(content=blocks, model="claude-x", stop_reason="end_turn",
                              usage=SimpleNamespace(cache_read_input_tokens=0, cache_creation_input_tokens=0, input_tokens=1, output_tokens=1))
    answer = sdk_anthropic._answer(message, None)
    assert answer["reasoning"] == [{"type": "thinking", "text": "why", "signature": "sig-9"}, {"type": "redacted_thinking", "data": "d"}]
    assert answer["thinking"] == "why"


def test_a_reasoning_message_with_no_tool_call_is_carried_the_same_way():
    plain = {"role": "assistant", "content": "done", "reasoning": [THOUGHT],
             "produced_by": {"provider": "anthropic", "model": "claude-sonnet-5-5"}}

    sent = sdk_anthropic.turns([{"role": "user", "content": "q"}, plain], "claude-sonnet-5-5")

    assert [b["type"] for b in sent[1]["content"]] == ["thinking", "text"]


def test_a_thought_with_no_signature_is_not_a_thought_the_provider_will_take():
    unsigned = {"type": "thinking", "text": "scratch"}      # a local model's reasoning: words, not a signed block
    message = _asked(reasoning=[unsigned])

    sent = sdk_anthropic.turns([{"role": "user", "content": "q"}, message], "claude-sonnet-5-5")

    assert [b["type"] for b in sent[1]["content"]] == ["text", "tool_use"]


def test_the_loops_message_keeps_the_parts_and_who_signed_them():
    result = ChatResult(text="x", model="claude-x", provider="anthropic", reasoning=(THOUGHT,),
                        tool_calls=(ToolCall(id="c1", name="memory_read", arguments={"path": "a.md"}),))

    message = _assistant_message(result)

    assert message["reasoning"] == [THOUGHT] and message["produced_by"] == {"provider": "anthropic", "model": "claude-x"}
    assert "reasoning" not in _assistant_message(ChatResult(text="x", model="m", provider="p")), "a model with no reasoning gets no new keys"


def test_the_chat_completions_wire_never_carries_a_key_its_endpoint_would_refuse():
    payload = sdk_openai.request("openai", "gpt-x", [{"role": "user", "content": "q"}, _asked()], temperature=0.0, max_tokens=10,
                                 tools=None, off=None)

    assert all(set(m) <= {"role", "content", "tool_calls", "tool_call_id", "name"} for m in payload["messages"])
    assert payload["messages"][1]["tool_calls"], "the call it asked for is still there"
