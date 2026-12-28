"""A request that does not fit the summariser's window is shortened in levels, decided from our own estimate: Ollama truncates silently and never says."""

from __future__ import annotations

from core.compaction.domain import checkpoint, clear, units
from tests.compaction.fakes import Stub, ask, conversation, tokens


def test_a_request_that_fits_is_sent_as_it_is():
    messages = conversation(4, 1_000)
    fitted, level = checkpoint.fit(messages, extra=1_000, window=32_768)
    assert level == 0 and fitted == messages


def test_level_one_cuts_each_big_result_to_a_thousand_characters_at_each_end():
    messages = conversation(5, 20_000)
    fitted, level = checkpoint.fit(messages, extra=1_000, window=tokens(messages) - 2_000)
    assert level == 1
    big = [m for m in fitted if m["role"] == "tool"]
    assert all(len(m["content"]) < 2_100 and m["content"].startswith("result") and m["content"].endswith("x" * 100) for m in big)
    assert [m.get("tool_calls") for m in fitted] == [m.get("tool_calls") for m in messages], "calls and their ids are untouched"


def test_level_two_makes_the_old_results_stubs_and_level_three_drops_the_oldest_units_never_the_newest():
    messages = conversation(30, 20_000)
    stubbed, level = checkpoint.fit(messages, extra=1_000, window=12_000)
    assert level == 2 and all(clear.is_stub(m["content"]) for m in stubbed if m["role"] == "tool" and m is not stubbed[-1])
    dropped, level = checkpoint.fit(messages, extra=1_000, window=1_200)
    assert level == 3 and dropped[-2] == messages[-2] and dropped[-1]["tool_call_id"] == messages[-1]["tool_call_id"], "the newest unit is never dropped"
    assert units.unpaired(dropped) == set() and dropped[0]["role"] == "system" and dropped[1]["role"] == "user"
    assert tokens(dropped) < tokens(messages)


def test_the_fit_is_decided_before_sending_with_no_provider_error_the_ollama_case():
    """A 32k model asked to summarise 41k tokens is never sent the 41k: the summariser's window is the limit, and the request that reaches it has been shortened."""
    messages = conversation(10, 16_000)
    stub = Stub(window=16_000, thinking=2_000)
    result, _ = ask(messages, window=200_000, summariser=stub, caller="manual")
    sent = stub.requests[0]
    assert tokens(sent) + 2_000 + 2_000 <= 16_000
    assert result.record.levels >= 1 and result.record.outcome == "summarised"


def test_the_tool_schemas_the_request_carries_count_toward_the_fit():
    """The summary call is sent with the run's tool list, which costs `held` tokens on top of the history: a request that fits without them can be silently cut by Ollama with them."""
    messages = conversation(8, 8_000)
    window = tokens(messages) + 3_700                 # the history, the instruction and the room for the answer, and not a token more
    fits, stub = ask(messages, caller="manual", summariser=Stub(window=window))
    assert fits.record.levels == 0 and tokens(stub.requests[0]) == tokens(messages) + tokens([stub.requests[0][-1]])
    tipped, stub = ask(messages, caller="manual", summariser=Stub(window=window), held=1_000)
    assert tipped.record.levels >= 1 and tokens(stub.requests[0]) < tokens(messages)


def test_the_room_reserved_for_the_answer_is_the_wire_number_not_the_target():
    """`max_tokens` on the wire is 1.5 x the target plus the thinking allowance, and a local model spends it inside its window."""
    messages = conversation(8, 8_000)
    window = tokens(messages) + tokens([{"content": checkpoint.instruction(2_000, earlier=False)}]) + 2_500    # fits the target (2,000) and the instruction, not the wire number (3,000)
    result, _ = ask(messages, caller="manual", summariser=Stub(window=window))
    assert result.record.levels >= 1


def test_level_three_reads_each_message_once_however_long_the_history_is(monkeypatch):
    """Dropping the oldest units re-estimated the whole remaining history for every unit it dropped, a quadratic walk the summary pass paid for on exactly the longest chats."""
    messages = conversation(300, 20_000)                      # 601 messages, far over a 1,200-token window
    counted = {"messages": 0}
    real = units.estimate_tokens

    def counting(batch):
        counted["messages"] += len(batch)
        return real(batch)

    monkeypatch.setattr(units, "estimate_tokens", counting)
    dropped, level = checkpoint.fit(messages, extra=1_000, window=1_200)
    assert level == 3 and units.unpaired(dropped) == set()
    assert counted["messages"] < 8 * len(messages), f"{counted['messages']} messages estimated for {len(messages)}"
