"""A summary says what it is and nothing more: the assistant's own words about rows that may be anyone's."""

from __future__ import annotations

from core.compaction.domain import checkpoint
from core.security import provenance
from tests.compaction.fakes import ask, talk


def _summary(messages):
    return next(m for m in messages if checkpoint.is_summary(m))


def test_a_summary_says_it_is_a_summary_and_carries_no_receipt_and_no_verdict():
    result, _ = ask(talk(24, 3_000))
    assert _summary(result.messages)["origin"] == {"kind": "", "source": "summary", "receipt": ""}, "whether it folded outside words is the sentinel's word, never its own"


def test_a_run_with_no_sentinel_is_summarised_as_it_always_was():
    result, _ = ask(talk(24, 3_000, plain=True))
    assert "origin" not in _summary(result.messages)


def test_a_pass_that_could_not_be_vouched_for_marks_its_summary_so_a_later_pass_is_not_vouched_for_either(monkeypatch):
    result, _ = ask(talk(24, 3_000))
    monkeypatch.setattr(provenance, "vouch_summary", lambda trace, text: None)
    out = provenance.vouch_summaries(talk(24, 3_000), result.messages, "t-1")
    assert _summary(out)["origin"].get(provenance.DEMOTED) is True and not _summary(out)["origin"]["receipt"]
    monkeypatch.setattr(provenance, "vouch_summary", lambda trace, text: {"kind": "system", "source": "summary", "receipt": "ab" * 32, "trace": trace, "seq": 0})
    signed = provenance.vouch_summaries(talk(24, 3_000), result.messages, "t-1")
    assert _summary(signed)["origin"]["receipt"] and _summary(signed)["origin"]["role"] == "user"
