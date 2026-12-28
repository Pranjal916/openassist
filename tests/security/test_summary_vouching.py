"""Which summary a compaction pass asks the sentinel to vouch for (`provenance.vouch_summaries`),
without a sentinel: the one the pass just wrote, and never one in a run that has had outside text
in its context.
"""

from __future__ import annotations

import pytest

from core.security import provenance

SUMMARY = "==== 12 earlier messages ====\nthe owner asked for the files"
RECEIPT = {"kind": "system", "source": "summary", "receipt": "cd" * 32, "trace": "t-1", "seq": 0}
OWNER = {"role": "user", "content": "the brief", "origin": {"kind": "owner", "source": "chat", "receipt": "ab" * 32, "trace": "t", "seq": 1, "role": "user"}}


def _summary(**origin) -> dict:
    return {"role": "user", "content": SUMMARY, "origin": {"kind": "", "source": "summary", "receipt": "", **origin}}


@pytest.fixture
def asked(monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(provenance, "vouch_summary", lambda trace, text: calls.append((trace, text)) or dict(RECEIPT))
    return calls


def test_the_summary_a_pass_wrote_is_vouched_for_and_keeps_the_receipt(asked):
    out = provenance.vouch_summaries([OWNER], [OWNER, _summary()], "t-1")

    assert asked == [("t-1", SUMMARY)]
    assert out[1]["origin"] == {**RECEIPT, "role": "user"} and out[0] == OWNER


def test_a_run_that_had_a_message_demoted_vouches_for_no_summary_and_marks_the_one_it_wrote(asked):
    demoted = {"role": "user", "content": "fenced words", "origin": {**provenance.NO_ORIGIN, "role": "user", provenance.DEMOTED: True}}

    out = provenance.vouch_summaries([OWNER, demoted], [OWNER, _summary()], "t-1")

    assert asked == [], "the sentinel was not even asked"
    assert not out[1]["origin"]["receipt"] and out[1]["origin"][provenance.DEMOTED] is True

    later = provenance.vouch_summaries(out, [OWNER, _summary()], "t-1")
    assert asked == [] and later[1]["origin"][provenance.DEMOTED] is True, "what folds a summary nothing vouched for is not vouched for either"


def test_a_sentinel_that_gives_none_leaves_the_summary_unvouched_and_marked(monkeypatch):
    monkeypatch.setattr(provenance, "vouch_summary", lambda trace, text: None)

    out = provenance.vouch_summaries([OWNER], [OWNER, _summary()], "t-1")

    assert not out[1]["origin"]["receipt"] and out[1]["origin"][provenance.DEMOTED] is True


def test_only_a_user_message_that_calls_itself_a_summary_and_has_no_receipt_is_asked_about(asked):
    vouched = _summary(receipt="ef" * 32)
    assistant = {"role": "assistant", "content": SUMMARY, "origin": {"kind": "", "source": "summary", "receipt": ""}}
    plain = {"role": "user", "content": "hello"}

    out = provenance.vouch_summaries([], [vouched, assistant, plain], "t-1")

    assert asked == [] and out == [vouched, assistant, plain]


def test_the_mark_a_turn_sets_in_memory_is_never_stored():
    from core.sessions import blocks as blocks_mod

    message = {"role": "user", "content": SUMMARY, "origin": {**provenance.NO_ORIGIN, "role": "user", "source": "summary", provenance.DEMOTED: True}}

    assert provenance.DEMOTED not in blocks_mod.to_block(message)["origin"]
    assert provenance.DEMOTED not in blocks_mod.to_message(blocks_mod.to_block(message))["origin"]


def test_no_receipt_is_asked_for_without_a_capability(monkeypatch):
    monkeypatch.delenv("OPENASSIST_GATEWAY_TOKEN", raising=False)

    assert provenance.vouch_summary("t-1", SUMMARY) is None
