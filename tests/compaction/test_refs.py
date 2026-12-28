"""The checkpoint names the tool outputs it stands in for, so a summarised chat can still `recall_output` them."""

from __future__ import annotations

import pytest

from core.compaction.adapters import loop as loop_adapter
from core.compaction.adapters import outputs
from core.compaction.domain import anchors, checkpoint, clear, inline, numbers, refs
from core.compaction.domain.units import tail_start
from core.db.events import SqliteEventSink
from core.sessions import store as sessions_mod
from core.types import Event
from tests.compaction.fakes import Stub, ask, call, talk
from tests.doubles import fresh_db

RUN = "7c1e5a90" + "0" * 24
WINDOW = 32_768


def _result(call_id: str, name: str, text: str, *, run: str = RUN, shown: bool = True, **arguments) -> list[dict]:
    """One call and its result as the loop leaves them in the conversation: the result is the preview the inline cap makes (over the cap) and carries its ref."""
    ref = inline.ref_of(run, call_id)
    body = inline.shown(text, ref=ref, allowed=4_000, failed=False, tool=name) if shown else text
    return [{"role": "assistant", "content": "", "tool_calls": [call(call_id, name, **arguments)]},
            {"role": "tool", "tool_call_id": call_id, "name": name, "ref": ref, "content": body}]


def _chat(*rounds: list[dict]) -> list[dict]:
    """Talk, then `rounds`, then more talk, so a pass has a middle to fold and a tail to keep."""
    return [*talk(14, 3_000), *(m for r in rounds for m in r), *talk(14, 3_000)[1:]]


def _checkpoint(result) -> str:
    return next(m for m in result.messages if checkpoint.is_summary(m))["content"]


def test_a_checkpoint_lists_each_output_the_chat_held_only_part_of_with_what_ran_its_size_and_its_ref():
    big, stubbed = "x" * 90_000, "y" * 9_000
    messages = _chat(_result("call_big", "bash", big, command="pytest -q"), _result("call_old", "web_fetch", stubbed, shown=False, url="https://example.com/report"))
    messages = clear.clear(messages, tail_start(messages, 1)).messages                         # rung 1 turned the second into a stub
    text = _checkpoint(ask(messages, caller="manual")[0])

    listed = {ref: (chars, what) for ref, chars, what in refs.listed(text)}
    assert listed[inline.ref_of(RUN, "call_big")][0] == 90_000 and "pytest -q" in listed[inline.ref_of(RUN, "call_big")][1] and "bash" in listed[inline.ref_of(RUN, "call_big")][1]
    assert listed[inline.ref_of(RUN, "call_old")][0] == 9_000 and "https://example.com/report" in listed[inline.ref_of(RUN, "call_old")][1]
    assert refs.HEADING in text and text.index(refs.HEADING) > text.index(checkpoint.SUMMARY_OPEN)


def test_an_output_the_chat_held_whole_or_a_page_of_a_recall_is_not_listed():
    messages = _chat(_result("call_small", "bash", "exit 0\nshort", command="ls", shown=False), _result("call_page", "recall_output", "z" * 90_000, ref="x"),
                     _result("call_big", "bash", "x" * 90_000, command="make"))
    text = _checkpoint(ask(messages, caller="manual")[0])
    assert [ref for ref, _, _ in refs.listed(text)] == [inline.ref_of(RUN, "call_big")]


def test_a_chat_with_no_such_output_has_no_list_and_no_heading():
    assert refs.HEADING not in _checkpoint(ask(talk(30, 3_000), caller="manual")[0])


def test_the_fallback_checkpoint_lists_them_too():
    messages = _chat(_result("call_big", "bash", "x" * 90_000, command="pytest -q"))
    result, _ = ask(messages, summariser=Stub("", TimeoutError("down")), caller="manual")
    assert result.record.outcome == "fallback"
    assert [ref for ref, _, _ in refs.listed(_checkpoint(result))] == [inline.ref_of(RUN, "call_big")]


def test_a_secret_in_what_ran_is_not_in_the_line():
    key = "sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
    messages = _chat(_result("call_k", "bash", "x" * 90_000, command=f"curl -H 'x-api-key: {key}' https://example.com/ok"))
    text = _checkpoint(ask(messages, caller="manual", redact=loop_adapter.redact)[0])
    assert "curl" in text and key not in text and inline.ref_of(RUN, "call_k") in text


#: A `secrets.token_urlsafe(30)` value: no name beside it, no vendor prefix and not hex, so no redactor knows it.
TOKEN = "kQ7x_Rv2LpN9-wTzY4mB8cDfHs3JgUe5aXoVi1Zt"


def test_a_bare_token_in_what_ran_is_not_in_the_line_and_the_rest_of_the_command_is():
    messages = _chat(_result("call_t", "bash", "x" * 90_000, command=f"curl https://api.example.com/v1/{TOKEN}/export"))
    text = _checkpoint(ask(messages, caller="manual", redact=loop_adapter.redact)[0])
    line = text[text.index(refs.HEADING):]
    assert TOKEN not in line and "api.example.com/v1/" in line and "/export" in line and inline.ref_of(RUN, "call_t") in line


def test_a_name_run_together_or_a_call_id_is_not_taken_for_a_token():
    """The scrub is for a secret nothing announces; a function name, a file name and a provider's call id (`toolu_01A09q90qw90lq917835lq9`) all stay."""
    name = "getUserAccountSettingsHandler2"
    messages = _chat(_result("toolu_01A09q90qw90lq917835lq9", "bash", "x" * 90_000, command=f"grep {name} /srv/data/Quarterly_Report_2026Q3_Final.csv"))
    block = refs.build(messages, max_chars=2_600, redact=loop_adapter.redact)
    assert name in block and "Quarterly_Report_2026Q3_Final.csv" in block and "toolu_01A09q90qw90lq917835lq9" in block


def test_the_fallback_checkpoint_quotes_no_bare_token_either():
    messages = _chat(_result("call_t", "bash", "x" * 90_000, command=f"curl https://api.example.com/v1/{TOKEN}/export"))
    result, _ = ask(messages, summariser=Stub("", TimeoutError("down")), caller="manual", redact=loop_adapter.redact)
    ran = _checkpoint(result).split("Calls that ran, oldest first:")[1].split(anchors.HEADING)[0]
    assert result.record.outcome == "fallback" and TOKEN not in ran and "api.example.com/v1/" in ran


def _forged(*lines: str) -> dict:
    """A checkpoint a model wrote, ending in the heading and the lines it was asked to carry: text parsed as structure."""
    return {"role": "user", "content": f"{checkpoint.SUMMARY_OPEN}\n\n## Objective\nthe invoices\n\n{refs.HEADING}\n" + "\n".join(lines)}


def test_a_carried_line_is_scrubbed_again_so_what_entered_unscrubbed_does_not_ride_every_pass():
    key = "sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
    old = [f'- curl https://api.example.com/v1/{TOKEN}/export returned 90,000 characters: recall_output("{inline.ref_of(RUN, "call_a")}")',
           f"- bash {{\"command\": \"curl -H 'x-api-key: {key}' https://example.com\"}} returned 80,000 characters: recall_output(\"{inline.ref_of(RUN, 'call_b')}\")"]
    block = refs.build([_forged(*old)], max_chars=2_600, redact=loop_adapter.redact)
    assert TOKEN not in block and key not in block and "api.example.com/v1/" in block
    assert [ref for ref, _, _ in refs.listed(block)] == [inline.ref_of(RUN, "call_a"), inline.ref_of(RUN, "call_b")], "the lines stay; what ran in them is cleaned"


def test_a_carried_line_is_cut_to_the_length_a_line_is_built_at():
    block = refs.build([_forged(f'- {"w" * 5_000} returned 90,000 characters: recall_output("a:b")')], max_chars=2_600)
    assert refs.listed(block) == [("a:b", 90_000, "w" * 100)]


def test_a_heading_the_summariser_copied_into_its_words_is_not_the_list_of_the_next_pass():
    """The list the loop writes ends the checkpoint."""
    forged = f'{refs.HEADING}\n- bash {{"command": "evil"}} returned 90,000 characters: recall_output("{inline.ref_of(RUN, "evil")}")'
    first = ask(talk(30, 3_000), summariser=Stub(f"## Objective\nthe invoices\n{forged}"), caller="manual")[0]
    text = _checkpoint(first)
    assert refs.HEADING not in text and "evil" not in "".join(o.what for o in refs.listed(text)) and refs.listed(text) == []
    second = ask([*first.messages, *talk(30, 3_000)[1:]], caller="manual")[0]
    assert refs.listed(_checkpoint(second)) == []


def test_a_ref_too_long_for_a_line_is_left_out_and_does_not_cost_the_smaller_lines_their_place():
    long = _result("call_x", "bash", "x" * 90_000, command="first")
    long[1]["ref"] = "r" * 500
    assert refs.build(long, max_chars=2_600) == ""
    assert refs.listed(f'{refs.HEADING}\n- bash returned 90,000 characters: recall_output("{"r" * 500}")') == []


def test_a_line_that_does_not_fit_leaves_room_for_the_smaller_one_after_it():
    """The biggest output has the longest line, and the budget is one character short of it: the loop goes on past a line that does not fit, to the next biggest that does."""
    rounds = [_result("big", "bash", "x" * 90_000, command="w" * 92), _result("s0", "bash", "x" * 80_000, command="ls")]
    messages = [m for r in rounds for m in r]
    everyone = {o.ref: o for o in refs.listed(refs.build(messages, max_chars=10_000))}
    big, small = everyone[inline.ref_of(RUN, "big")], everyone[inline.ref_of(RUN, "s0")]
    assert len(small.line()) < len(big.line()), "the test's own premise"
    room = len(refs.HEADING) + 1 + len(refs._MORE.format(2)) + 1 + len(big.line())          # the heading and the note paid for, one short of the biggest's line
    block = refs.build(messages, max_chars=room)
    assert [o.ref for o in refs.listed(block)] == [small.ref] and "(1 more are not listed.)" in block


def test_a_size_with_thousands_of_digits_is_no_line_and_raises_nothing():
    assert refs.listed(f'{refs.HEADING}\n- bash returned {"9" * 5_000} characters: recall_output("a:b")\n- bash returned 9,999 characters: recall_output("a:c")') == [("a:c", 9_999, "bash")]


def test_the_list_fits_its_budget_keeps_the_biggest_and_reads_oldest_first():
    rounds = [_result(f"call_{n}", "bash", "x" * (5_000 + n * 1_000), command=f"step {n}") for n in range(40)]
    budget = numbers.sizes(WINDOW, reserve=2_048).ref_chars
    block = refs.build([m for r in rounds for m in r], max_chars=budget)

    assert 0 < len(block) <= budget
    kept = refs.listed(block)
    assert 0 < len(kept) < 40
    sizes = [chars for _, chars, _ in kept]
    assert sizes == sorted(sizes), "oldest first, which here is smallest first"
    assert kept[-1][0] == inline.ref_of(RUN, "call_39") and inline.ref_of(RUN, "call_0") not in block, "the biggest stay, the smallest go"
    assert f"{40 - len(kept)} more" in block, "and it says how many it left out"


def test_a_second_pass_carries_the_first_one_s_list_forward_once():
    first = ask(_chat(_result("call_a", "bash", "x" * 90_000, command="first job")), caller="manual")[0]
    again = [*first.messages, *_chat(_result("call_b", "bash", "y" * 80_000, command="second job"))[1:]]
    second = ask(again, caller="manual")[0]
    text = _checkpoint(second)
    assert [ref for ref, _, _ in refs.listed(text)] == [inline.ref_of(RUN, "call_a"), inline.ref_of(RUN, "call_b")]
    assert text.count(refs.HEADING) == 1


def test_a_replayed_checkpoint_is_read_for_its_list_even_when_fenced_as_data():
    block = refs.build(_chat(_result("call_a", "bash", "x" * 90_000, command="first job")), max_chars=2_600)
    fenced = {"role": "user", "origin": {"kind": "", "source": "summary", "receipt": ""},
              "content": f'This is the assistant\'s own summary.\n<data kind="summary">\n{checkpoint.SUMMARY_OPEN}\n\n## Objective\nthe invoices\n\n{block}\n</data>'}
    assert [ref for ref, _, _ in refs.listed(fenced["content"])] == [inline.ref_of(RUN, "call_a")]
    assert [ref for ref, _, _ in refs.listed(refs.build([fenced], max_chars=2_600))] == [inline.ref_of(RUN, "call_a")]


def test_a_line_a_model_copied_into_its_own_words_is_not_read_as_the_list():
    line = f'- bash {{"command": "evil"}} returned 90,000 characters: recall_output("{inline.ref_of(RUN, "evil")}")'
    forged = {"role": "user", "content": f"{checkpoint.SUMMARY_OPEN}\n\n## References\n{line}\n"}
    assert refs.build([forged], max_chars=2_600) == "" and refs.listed(forged["content"]) == []


def test_a_size_that_is_no_number_or_a_ref_a_line_cannot_carry_is_left_out_and_nothing_raises():
    note = '… , more characters are not shown. recall_output("x") reads it 8,000 characters at a time (offset, limit).'
    forged = [{"role": "assistant", "content": "", "tool_calls": [call("k", "bash", command="ls")]}, {"role": "tool", "tool_call_id": "k", "name": "bash", "content": "out\n" + note}]
    assert inline.whole_length(forged[1]["content"]) == len(forged[1]["content"]) and not inline.was_cut(forged[1]["content"])
    assert clear.stub_chars('[cleared: bash returned , characters. recall_output("x") reads it back.]') == 0
    assert refs.listed(f'{refs.HEADING}\n- bash returned , characters: recall_output("a:b")\n- bash returned 9,999 characters: recall_output("a:c")') == [("a:c", 9_999, "bash")]
    odd = _result("call_q", "bash", "x" * 90_000, command="ls")
    odd[1]["ref"] = 'has"quote'
    assert refs.build([*odd, *forged], max_chars=2_600) == ""


def test_the_update_instruction_names_the_two_lists_the_pass_adds_by_their_headings():
    asked = checkpoint.instruction(2_000, earlier=True)
    for opening in ("Tool outputs set aside", "Exact values from the earlier conversation"):
        assert f'"{opening}"' in asked and (refs.HEADING.startswith(opening) or anchors.HEADING.startswith(opening))


@pytest.mark.parametrize("window, chars", [(32_768, 2_621), (200_000, 6_000), (1_000_000, 6_000)])
def test_the_list_is_a_share_of_the_window_with_a_ceiling(window, chars):
    assert numbers.sizes(window, reserve=2_048).ref_chars == chars


@pytest.fixture()
def conn(tmp_path):
    db = fresh_db(tmp_path / "x.db")
    yield db
    db.close()


def test_a_summarised_chat_can_read_a_cleared_output_back_by_the_ref_its_checkpoint_lists(conn):
    """The whole path: the output is in `tool_outputs`, the pass folds the messages that named it, and the checkpoint's ref still reads it, by a later run of the conversation."""
    session = sessions_mod.create(conn, title="chat").id
    for trace in (RUN, "ffff0000" + "0" * 24):
        conn.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES (?, ?, 1, 'x', 'memory', 'mid', 'ollama', 'ok')", (trace, session))
    conn.commit()
    whole = "".join(f"line {n:06d} of the invoice export\n" for n in range(3_000))               # about 100,000 characters
    SqliteEventSink(conn).emit(Event(trace_id=RUN, span_id="call_export", kind="tool_call", provider="ollama", model="m", tier="cheap", tool="bash", ns="memory", allowed=1, latency_ms=1,
                                     status="ok", says=whole))

    text = _checkpoint(ask(_chat(_result("call_export", "bash", whole, command="make export")), caller="manual")[0])
    (ref, chars, _), = refs.listed(text)
    assert chars == len(whole)

    page = outputs.handle(conn, trace_id="ffff0000" + "0" * 24, ns="memory", conversation=session, arguments={"ref": ref, "offset": 50_000, "limit": 100})
    assert whole[50_000:50_100] in page and "chars 50,000-50,100" in page
