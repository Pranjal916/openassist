"""What a checkpoint keeps: no gender for the owner, the exact values the next step needs and not what a tool listed."""

from __future__ import annotations

import re

from core.compaction.adapters import loop as loop_adapter
from core.compaction.domain import anchors, checkpoint
from core.types import CONTEXT_CALL
from tests.compaction.fakes import Stub, ask, call, owner, talk


def _summary(result) -> str:
    return next(m for m in result.messages if checkpoint.is_summary(m))["content"]


def _with_result(content: str, *, said: str = "") -> list[dict]:
    """A long chat with one tool call and its result in the folded part, and the owner's `said` before it."""
    return [*talk(14, 3_000), *([owner(said, 99)] if said else []),
            {"role": "assistant", "content": "", "tool_calls": [call("k", "web_search", query="weather")]},
            {"role": "tool", "tool_call_id": "k", "name": "web_search", "content": content}, *talk(14, 3_000)[1:]]


def test_the_instruction_never_genders_the_owner_and_a_stray_pronoun_in_the_checkpoint_is_made_they():
    asked = checkpoint.instruction(2_000, earlier=True)
    assert not re.search(r"\b(he|him|his|she|her|hers)\b", asked, re.IGNORECASE), asked
    words = "## Objective\n- Owner is testing his own recipe; he wants proof she's right.\n## Corrections\n- He said to skip it; told her that."
    summary = _summary(ask(talk(30, 3_000), caller="manual", summariser=Stub(words))[0])
    assert "testing their own recipe; they want proof they're right" in summary and "They said to skip it; told them that" in summary
    assert not re.search(r"\b(he|him|his|she|her)\b", summary, re.IGNORECASE), summary


def test_a_reply_the_model_wrote_after_its_checkpoint_is_not_kept_and_a_paragraph_under_a_heading_is():
    """A checkpoint that ended "Separately, on your test message: received it ... I'm now stopped and waiting on you" read as a chat message."""
    words = "## Next move\n\nRetry the booking tomorrow.\n\n## References\n- CAB-2231\n\nSeparately, on your last message: noted, I will watch the snow."
    summary = _summary(ask(talk(30, 3_000), caller="manual", summariser=Stub(words))[0])
    assert "Retry the booking tomorrow." in summary and "- CAB-2231" in summary and "Separately" not in summary


def test_a_list_a_tool_returned_and_its_amounts_stay_out_of_the_index_while_what_was_said_or_chosen_stays():
    links = [f"https://weather.example.com/town/{n}" for n in range(8)]
    messages = _with_result("Results:\n" + "\n".join(links) + "\nFrom $300 a night. /srv/notes/a.md /srv/notes/b.md /srv/notes/c.md /srv/notes/d.md",
                            said="Book the cabin at https://cabins.example.com/42 for $1,240.50, and use what is at https://weather.example.com/town/3")
    summary = _summary(ask(messages, redact=loop_adapter.redact)[0])
    index = summary[summary.index(anchors.HEADING):]
    assert "https://cabins.example.com/42" in index and "$1,240.50" in index, "the owner's own values"
    assert "https://weather.example.com/town/3" in index, "a listed link the owner named too"
    assert not any(link in index for n, link in enumerate(links) if n != 3), "the rest of the list"
    assert "$300" not in index and "/srv/notes/a.md" not in index, "a result's amount and its listing of files"


def test_a_phone_number_or_email_address_is_masked_in_the_checkpoint_and_its_index():
    words = "## Work state\n- Waiting on Ana (ana.lopez@example.com, +12125550123, (212) 555-0188)."
    messages = _with_result("Contact: ana.lopez@example.com or 212-555-0188. Ticket INV-1042 at /srv/data/report.pdf")
    summary = _summary(ask(messages, summariser=Stub(words), redact=loop_adapter.redact)[0])
    assert "ana.lopez" not in summary and "5550123" not in summary and "555-0188" not in summary, summary
    assert "a***@example.com" in summary and "+121****0123" in summary and "***-***-0188" in summary
    assert "INV-1042" in summary and "/srv/data/report.pdf" in summary, "an id and a path stay"


def test_a_failed_summariser_leaves_the_summarys_headings_the_earlier_checkpoint_and_the_owners_older_asks():
    earlier = {"role": "user", "content": f"{checkpoint.SUMMARY_OPEN}\n\n## Objective\n- Plan the report with Dana.\n## Decisions\n- The chart moves north.\n\n{anchors.HEADING}\nIds: INV-7"}
    messages = [talk(1)[0], earlier, owner("first, price the matte tiles " + "q" * 9_000, 1), *talk(14, 3_000)[1:],
                {"role": "assistant", "content": "", "tool_calls": [call("k", "bash", command="ls /srv/plans")]},
                {"role": "tool", "tool_call_id": "k", "name": "bash", "content": "ok"}, *talk(14, 3_000)[1:]]
    result, _ = ask(messages, summariser=Stub("", TimeoutError("down")), redact=loop_adapter.redact)
    summary = _summary(result)
    assert result.record is not None and result.record.outcome == "fallback"
    assert [line for line in summary.splitlines() if line.startswith("## ")] == [
        "## Objective", "## Owner's requirements", "## Decisions", "## Done", "## Work state", "## Next move", "## Corrections"]
    assert 'Asked earlier: "first, price the matte tiles' in summary, "an ask the owner-row budget did not keep"
    assert "ls /srv/plans" in summary and "### Decisions\n- The chart moves north." in summary
    assert summary.count(anchors.HEADING) == 1, "the earlier index is rebuilt, not carried twice"


def test_the_checkpoint_keeps_the_whole_objective_and_leaves_the_notes_a_turn_was_handed_out():
    """A long walk: the checkpoint copied memory preferences the chat never touched, and its objective narrowed to the newest topic."""
    asked = checkpoint.instruction(2_000, earlier=True)
    assert "whole goal and every topic still open, not only the latest" in asked and "each open thread" in asked
    assert "turn_context lookup (your notes, memory, rules) are given again when needed, so leave them out" in asked
    assert "keep its Objective, adding what is new rather than narrowing it to the newest topic" in asked
    notes = [{"role": "assistant", "content": "", "tool_calls": [call("context-t1", CONTEXT_CALL)]},
             {"role": "tool", "tool_call_id": "context-t1", "name": CONTEXT_CALL, "content": "Notes: sign emails as R.; see /srv/notes/prefs.md and INV-5521"}]
    messages = [*talk(14, 3_000), *notes, *talk(14, 3_000)[1:]]
    for summariser in (Stub(), Stub("", TimeoutError("down"))):
        summary = _summary(ask(messages, summariser=summariser, redact=loop_adapter.redact)[0])
        assert "prefs.md" not in summary and "INV-5521" not in summary and CONTEXT_CALL not in summary, summary
