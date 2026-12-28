"""A checkpoint that will not end is stopped, thrown away and replaced by rung 1."""

from __future__ import annotations

import random

import pytest

from core.compaction.adapters.summariser import ModelSummariser
from core.compaction.domain import checkpoint, numbers, runaway
from core.compaction.ports import Reply
from core.inference.model import ChatResult
from core.security import metered
from core.util.stopped import OwnerStopped
from tests.compaction.fakes import Stub, ask, round_, talk

TARGET = 2_000
SPAN = numbers.repeat_chars(TARGET)

def prose(words: int) -> str:
    """Words that do not repeat: random letters, since a numbered list is a counter and would be stopped as one."""
    rng = random.Random(7)
    return " ".join("".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(rng.randint(3, 9))) for _ in range(words))


REQUEST = "Run these two commands, one call each, and tell me their exit codes: `echo checking {n}`, `test -d /workspace`.\n"


def counter(n: int, first: int = 37) -> str:
    """A small model's runaway list: one line per request, only the number changing."""
    return "".join("- " + REQUEST.format(n=first + i) for i in range(n))


def checkpoint_text(done_lines: int) -> str:
    """A well-formed checkpoint with a numbered `Done` list of `done_lines` commands, as a complete summary has."""
    done = "".join(f"{i + 1}. `echo checking {1000 + i // 2}` -> exit code 0 [tool: bash], 2026-11-15\n" if i % 2 == 0 else f"{i + 1}. `test -d /workspace` -> exit code 0 [tool: bash], 2026-11-15\n"
                   for i in range(done_lines))
    return ("## Objective\nRun commands and check the workspace.\n\n## Owner's requirements\n- Give the exit code of each command.\n\n## Decisions\n- Keep going as asked.\n\n"
            f"## Done\n{done}\n## Work state\nCompleted\n\n## Next move\nNone\n\n## Corrections\n- None\n\n## References\n- memory/2026-11-15.md\n")


def test_a_loop_is_half_of_what_the_checkpoint_was_asked_to_write():
    assert [numbers.repeat_chars(t) for t in (2_000, 10_000)] == [4_000, 20_000]


@pytest.mark.parametrize("text", [
    "## Done\n" + counter(120),                                              # the measured loop: only the counter differs
    "Run the next command. " * 400,                                          # one sentence on one line, no newline to split on
    "- " + "the same line over and over and over\n- " * 300,                 # an exact loop
    "## Done\n1. read the file\n" + "." * (SPAN + 200),                      # a run of one character
])
def test_a_tail_that_is_one_block_over_and_over_is_repeating(text):
    assert runaway.repeats(text, span=SPAN)


@pytest.mark.parametrize("text", [
    checkpoint_text(33),                                                      # the second run's complete checkpoint: 33 commands, 17 pairs
    checkpoint_text(2),
    "short",
    "## Objective\n" + "".join(f"- fact {chr(97 + i % 26)}{i * 7919 % 1000} about {'x' * (i % 11)}\n" for i in range(200)),
])
def test_a_checkpoint_that_lists_its_work_is_not_repeating(text):
    assert not runaway.repeats(text, span=SPAN)


def table(rows: int) -> str:
    """A numeric table as a checkpoint ends with: every row differs by its digits alone, which `repeats` folds to one row."""
    return "| n | amount | date |\n|---|---|---|\n" + "".join(f"| {i + 1} | {1_000 + i * 37}.{i % 100:02d} | 2026-11-{i % 28 + 1:02d} |\n" for i in range(rows))


@pytest.mark.parametrize("rows", [5, 30, 60, 100])
def test_a_checkpoint_that_ends_in_a_numeric_table_is_not_repeating_while_the_table_is_short_of_the_span(rows):
    """The digits are folded, so every row of a table reads the same."""
    text = checkpoint_text(33) + table(rows)
    assert len(table(rows)) < SPAN
    assert not runaway.repeats(text, span=SPAN)


def test_a_table_that_fills_the_span_is_a_loop_to_the_watch_and_a_prose_line_between_its_rows_ends_that():
    """What the fold costs, said: a table the size of half the checkpoint reads as a counter. A row of words in between breaks the period."""
    assert runaway.repeats(checkpoint_text(2) + table(400), span=SPAN)
    broken = "".join(f"| {i + 1} | {1_000 + i} | 2026-11-01 |\n" + (f"note {'abcdefghij'[i % 10]}{'klmnop'[i % 6]} on row {i}\n" if i % 3 == 0 else "") for i in range(400))
    assert len(broken) > SPAN and not runaway.repeats(checkpoint_text(2) + broken, span=SPAN)


def test_the_measured_loop_is_stopped_after_a_fraction_of_the_5048_tokens_it_ran_to():
    watch = runaway.Runaway(target=TARGET, cap=numbers.summary_cap(TARGET))
    text, written = "## Done\n" + counter(400), ""
    for piece in (text[i:i + 4] for i in range(0, len(text), 4)):
        written += piece
        if watch.feed("answer", piece):
            break
    assert watch.reason == runaway.REPEATING
    assert len(written) // 4 < 1_800, "stopped inside the 2,000 tokens it was asked for, not at the 5,048 it ran to"


def test_a_counter_split_across_pieces_is_still_a_counter():
    """A model streams `12` and `34` for 1234: the digits are folded over the tail, not piece by piece."""
    watch = runaway.Runaway(target=TARGET, cap=numbers.summary_cap(TARGET))
    text = "## Done\n" + counter(120, first=1000)
    pieces = [text[i:i + 3] for i in range(0, len(text), 3)]
    assert any(watch.feed("answer", p) for p in pieces) and watch.reason == runaway.REPEATING


def test_words_past_the_cap_end_the_stream_whatever_they_say():
    cap = numbers.summary_cap(TARGET)
    watch = runaway.Runaway(target=TARGET, cap=cap)
    words = prose(5_000)
    fed = 0
    while not watch.feed("answer", words[fed:fed + 40]):
        fed += 40
    assert watch.reason == runaway.LENGTH and cap * 4 <= fed <= cap * 4 + 80


def test_a_model_s_thinking_is_not_counted_against_the_checkpoint():
    watch = runaway.Runaway(target=TARGET, cap=numbers.summary_cap(TARGET))
    assert not any(watch.feed("thinking", "hmm " * 2_000) for _ in range(20)) and watch.reason == ""
    assert not watch.feed("answer", "## Objective\nfine")


class Streaming:
    """A model client that writes `pieces` through the stream callback `metered.live_delta()` hands it, as the SDK dialects do, and closes as they do when the callback stops it."""

    provider = "ollama-local"
    on_machine = True

    def __init__(self, pieces, *, status="ok", usage=True, thinking=""):
        self.pieces, self.status, self.calls, self.written, self.usage, self.thinking, self.said = list(pieces), status, [], 0, usage, thinking, ""

    def chat(self, messages, **kwargs):
        self.calls.append(kwargs)
        emit, said = metered.live_delta(), ""
        assert emit is not None, "a call with a watch must be streamed, or it cannot be stopped"
        try:
            if self.thinking:
                emit("thinking", self.thinking)
            for piece in self.pieces:
                self.written += 1
                emit("answer", piece)
                said += piece
        except OwnerStopped:
            said += self.pieces[self.written - 1]
            self.said = said
            return ChatResult(text=said, thinking=self.thinking, model="m", provider="ollama-local", status="ok")        # a stopped stream reports no usage
        self.said = said
        usage = {"tokens_in": 900, "tokens_out": len(said) // 4} if self.usage else {}                                  # a server that ignores `include_usage` reports none
        return ChatResult(text=said, thinking=self.thinking, model="m", provider="ollama-local", status=self.status, **usage)


def _summariser(client):
    return ModelSummariser(client, "m", ns="work", trace_id="t-1", tools=[], think=None, timeout_s=30, thinking=2_048)


def _ask(client, monkeypatch, target=TARGET):
    monkeypatch.setattr(metered, "record", lambda *a, **k: True)
    return _summariser(client).summarise([{"role": "user", "content": "x" * 400}], target=target, cap=numbers.summary_cap(target))


def test_the_summary_call_is_streamed_with_nobody_else_watching_and_a_loop_ends_it(monkeypatch):
    text = "## Done\n" + counter(400)
    client = Streaming([text[i:i + 8] for i in range(0, len(text), 8)])
    reply = _ask(client, monkeypatch)
    assert reply.cut == runaway.REPEATING and client.written < len(client.pieces)
    assert reply.tokens_out > 0 and reply.units > 0, "a stream we ended reports no usage: the call is counted at its estimate, not as free"


def test_a_checkpoint_that_comes_to_its_end_is_taken_whole(monkeypatch):
    text = checkpoint_text(6)
    client = Streaming([text[i:i + 8] for i in range(0, len(text), 8)])
    reply = _ask(client, monkeypatch)
    assert reply.cut == "" and reply.text == text.strip()


def test_the_providers_own_limit_is_a_cut_too(monkeypatch):
    client = Streaming(["## Objective\nthe invoices"], status="truncated")
    assert _ask(client, monkeypatch).cut == runaway.LENGTH


def test_the_wire_room_is_the_cap_and_the_thinking_allowance_and_the_stream_ends_at_the_cap_alone(monkeypatch):
    """A model that does not think leaves the thinking allowance unspent, so the wire's number alone would let it write 2,048 tokens past the cap."""
    cap = numbers.summary_cap(TARGET)
    words = prose(8_000)
    client = Streaming([words[i:i + 40] for i in range(0, len(words), 40)])
    reply = _ask(client, monkeypatch)
    assert client.calls[0]["max_tokens"] == cap + 2_048
    assert reply.cut == runaway.LENGTH and len(reply.text) // 4 <= cap + 20


def test_a_call_that_reports_no_usage_is_counted_at_its_estimate_whether_or_not_it_was_cut(monkeypatch):
    """A server that ignores `include_usage` answers a whole checkpoint with no usage object, and a summary of 2,000 tokens must not be entered at nothing."""
    text = checkpoint_text(6)
    client = Streaming([text[i:i + 8] for i in range(0, len(text), 8)], usage=False)
    reply = _ask(client, monkeypatch)
    assert reply.cut == ""
    assert reply.tokens_out == len(text) // 4 and reply.tokens_in > 0 and reply.units > 0


def test_a_call_that_reports_its_usage_keeps_the_providers_figures(monkeypatch):
    text = checkpoint_text(6)
    reply = _ask(Streaming([text[i:i + 8] for i in range(0, len(text), 8)]), monkeypatch)
    assert (reply.tokens_in, reply.tokens_out) == (900, len(text) // 4)


def test_the_estimate_of_a_stopped_stream_counts_the_thinking_it_wrote_too(monkeypatch):
    """A stream we ended reports no usage; a model that thinks has spent those tokens as surely as the answer's, and the run's spend reads them."""
    text = "## Done\n" + counter(400)
    thinking = "hmm " * 500
    client = Streaming([text[i:i + 8] for i in range(0, len(text), 8)], thinking=thinking)
    reply = _ask(client, monkeypatch)
    assert reply.cut == runaway.REPEATING
    assert reply.tokens_out == (len(client.said) + len(thinking)) // 4, "the answer's characters and the thinking's, at the estimator's rate"


def test_a_scratchpad_written_into_the_answer_as_a_think_block_is_spent_against_the_cap():
    """KNOWN LIMIT, pinned so a doc cannot outrun it: the watch counts what arrives on the answer channel."""
    cap = numbers.summary_cap(TARGET)
    watch = runaway.Runaway(target=TARGET, cap=cap)
    words = "<think>" + prose(5_000)
    fed = 0
    while not watch.feed("answer", words[fed:fed + 40]):
        fed += 40
    assert watch.reason == runaway.LENGTH and fed <= cap * 4 + 80, "no checkpoint had begun: the scratchpad alone was the cap"


def test_the_stream_is_looked_at_for_a_loop_at_each_line_and_at_a_long_stretch_without_one(monkeypatch):
    """One regex over the tail per streamed piece is thousands of passes for one checkpoint; a loop shows at a line's end, and a loop of one long line is looked for every `LINELESS_CHARS`."""
    looked = []
    real = runaway.repeats
    monkeypatch.setattr(runaway, "repeats", lambda text, *, span: looked.append(1) or real(text, span=span))
    watch = runaway.Runaway(target=TARGET, cap=numbers.summary_cap(TARGET))
    lines = [f"- fact number {i} about the invoices, written once\n" for i in range(60)]
    for line in lines:
        for i in range(0, len(line), 4):
            assert not watch.feed("answer", line[i:i + 4])
    assert len(looked) == len(lines), "once per line, not once per four characters"
    looked.clear()
    one_line = prose(400)                                                                   # about 2,000 characters and no newline
    for i in range(0, len(one_line), 4):
        watch.feed("answer", one_line[i:i + 4])
    assert 1 <= len(looked) <= len(one_line) // runaway.LINELESS_CHARS + 1


def test_a_loop_that_is_one_long_line_is_still_stopped_without_a_newline_to_look_at():
    watch = runaway.Runaway(target=TARGET, cap=numbers.summary_cap(TARGET))
    text = "Run the next command. " * 400
    assert any(watch.feed("answer", text[i:i + 4]) for i in range(0, len(text), 4)) and watch.reason == runaway.REPEATING


def _middle_with_a_little_to_clear():
    """Past the trigger, three tool rounds of about 750 tokens each before the tail: rung 1 can free about 2,250, under its 5,760 payoff, and rung 2 has a middle to fold."""
    rounds = [m for n in range(3) for m in round_(n, 3_000)]
    return [*talk(10, 3_000), *rounds, *talk(20, 3_000)[1:]]


def test_a_checkpoint_that_ran_past_its_cap_is_not_kept_and_rung_1_stands_in():
    messages = _middle_with_a_little_to_clear()
    stub = Stub("", Reply(text="## Objective\nhalf of a list", cut=runaway.LENGTH, units=400, tokens_out=3_000))
    result, _ = ask(messages, summariser=stub)
    record = result.record
    assert len(stub.requests) == 1, "a thrown-away checkpoint is not asked for again"
    assert (record.rung, record.outcome) == ("clear", "cleared") and "ran past its cap" in record.fallback and record.freed > 0
    assert record.freed < numbers.sizes(32_768, reserve=2_048).payoff, "rung 1 alone would not have paid; it stands in below its payoff"
    assert not any(checkpoint.is_summary(m) for m in result.messages) and "half of a list" not in str(result.messages)
    assert any("[cleared:" in str(m.get("content")) for m in result.messages)
    assert result.spent["units"] == 400 and record.summariser["units"] == 400, "the call was made: it is the run's spend"
    assert record.hold == record.after + numbers.sizes(32_768, reserve=2_048).payoff, "the next automatic pass waits for the prompt to grow by what a pass could pay for"


def test_a_thrown_away_checkpoint_says_why_on_the_result_and_on_the_record_it_leaves():
    for cut in (runaway.LENGTH, runaway.REPEATING):
        result, _ = ask(_middle_with_a_little_to_clear(), summariser=Stub("", Reply(text="x", cut=cut)))
        assert result.cut == cut and result.record.cut == cut
        nothing_to_clear, _ = ask(talk(30, 3_000), summariser=Stub("", Reply(text="x", cut=cut)))
        assert nothing_to_clear.record is None and nothing_to_clear.cut == cut
    kept, _ = ask(_middle_with_a_little_to_clear())
    assert kept.cut == "" and kept.record.cut == ""


def test_a_checkpoint_that_began_to_repeat_says_so_in_the_record():
    result, _ = ask(_middle_with_a_little_to_clear(), summariser=Stub("", Reply(text="- a\n- a\n", cut=runaway.REPEATING)))
    assert "began to repeat" in result.record.fallback and result.record.outcome == "cleared"


def test_a_cut_checkpoint_with_nothing_for_rung_1_to_clear_changes_nothing_and_waits():
    messages = talk(30, 3_000)                                                # talk only: no tool result to stub
    stub = Stub("", Reply(text="x", cut=runaway.REPEATING, units=300))
    result, _ = ask(messages, summariser=stub)
    sizes = numbers.sizes(32_768, reserve=2_048)
    assert result.record is None and result.messages == messages and result.reason == "not smaller"
    assert result.spent["units"] == 300 and result.hold > sizes.payoff


def test_a_manual_compact_whose_checkpoint_is_cut_changes_nothing():
    """`/compact` is rung 2 only: there is no rung 1 to stand in, and the owner is told the summary did not come out smaller."""
    messages = _middle_with_a_little_to_clear()
    result, _ = ask(messages, summariser=Stub("", Reply(text="x", cut=runaway.LENGTH)), caller="manual")
    assert result.record is None and result.messages == messages and result.reason == "not smaller"
