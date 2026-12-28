"""The numbers of a pass, as functions of the window: the three worked columns of the LLD, exactly, and the rule that no pass fires under the trigger at any window."""

from __future__ import annotations

import pytest

from core.compaction.domain import numbers
from tests.compaction.fakes import ask, conversation, tokens

#: window -> (trigger, rung-1 payoff, tail, owner rows, anchor chars, ineffective line): "The numbers" in docs/specs/compaction-v2.md.
COLUMNS = {
    32_768: (23_040, 5_760, 6_553, 1_638, 2_000, 19_584),
    200_000: (148_464, 37_116, 10_000, 10_000, 2_000, 126_194),
    1_000_000: (200_000, 50_000, 25_000, 20_000, 2_000, 170_000),
}


@pytest.mark.parametrize("window", COLUMNS)
def test_the_three_worked_columns_of_the_design_are_what_the_code_computes(window):
    got = numbers.sizes(window, reserve=2_048)
    assert (got.trigger, got.payoff, got.tail, got.owner_rows, got.anchor_chars, got.ineffective_line) == COLUMNS[window]


def test_an_unknown_window_is_32768_until_an_overflow_teaches_the_real_one():
    assert numbers.sizes(None, reserve=2_048) == numbers.sizes(32_768, reserve=2_048)
    assert numbers.sizes(0, reserve=2_048).window == numbers.UNKNOWN_WINDOW


def test_the_owner_keys_move_the_trigger_and_the_ceiling():
    assert numbers.sizes(200_000, reserve=2_048, percent=50).trigger == 98_976
    assert numbers.sizes(1_000_000, reserve=2_048, max_prompt=120_000).trigger == 120_000


@pytest.mark.parametrize("folded, window, target", [(1_000, 32_768, 2_000), (30_000, 32_768, 2_000), (8_000, 200_000, 2_000), (12_000, 200_000, 2_400), (20_000, 200_000, 3_000), (100_000, 200_000, 3_000),
                                                    (60_000, 1_000_000, 3_000)])
def test_the_checkpoint_is_sized_to_what_it_replaces(folded, window, target):
    """A fifth of what it replaces, at least 2,000 tokens, at most a twentieth of the window and 3,000 (800 flat tokens is why deep history decayed to a paragraph)."""
    assert numbers.summary_target(folded, window) == target


def test_the_ceiling_is_what_a_cloud_model_writes_in_about_thirty_seconds_and_a_small_window_never_reaches_it():
    """A hosted model writes about 100 tokens a second, as measured."""
    assert numbers.summary_target(1_000_000, 200_000) == numbers.summary_target(1_000_000, 1_000_000) == 3_000
    assert numbers.summary_cap(3_000) == 4_500, "the cap is a runaway guard whose breach throws the pass away: it keeps its 150%, the size asked for is what moved"
    assert numbers.summary_target(1_000_000, 32_768) == 2_000


def test_a_200k_window_is_not_compacted_at_8k_tokens_as_it_was():
    """Gap 1 of the audit: the trigger was a fixed 8,000 prompt tokens on every model, so a Claude chat began clearing and summarising after a handful of tool rounds."""
    messages = conversation(8, chars=4_000)                       # about 8,600 tokens
    assert 8_000 < tokens(messages) < 20_000
    result, stub = ask(messages, window=200_000)
    assert result.record is None and result.messages == messages and not stub.requests


@pytest.mark.parametrize("window", [None, 8_192, 32_768, 200_000])
def test_no_pass_fires_under_the_trigger_and_one_fires_over_it(window):
    sizes = numbers.sizes(window, reserve=2_048)
    under, over = [], []
    for rounds in range(1, 400):
        messages = conversation(rounds, chars=2_000)
        (under if tokens(messages) <= sizes.trigger else over).append(messages)
        if over:
            break
    assert under and over
    assert ask(under[-1], window=window)[0].record is None
    assert ask(over[0], window=window)[0].record is not None
