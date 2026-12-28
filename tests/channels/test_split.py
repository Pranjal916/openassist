"""The fence-aware split: the bodies are the text byte for byte, every piece fits, and a fence cut by a piece is closed and reopened."""

from __future__ import annotations

import pytest

from core.channels.domain.split import FENCE_MAX_RUN, MIN_CHARS, split
from tests.channels.contract import balanced, long_answer


def test_a_text_that_fits_is_one_piece_as_it_is():
    assert [p.shown for p in split("hello\n```\nx\n```", 2000)] == ["hello\n```\nx\n```"]
    assert [p.shown for p in split("", 2000)] == [""]


@pytest.mark.parametrize("limit", [MIN_CHARS, 80, 333, 2000])
def test_every_piece_fits_and_the_bodies_are_the_text(limit):
    text = long_answer()
    pieces = split(text, limit)
    assert "".join(p.body for p in pieces) == text
    assert all(len(p.shown) <= limit and p.body for p in pieces)


def test_a_fence_cut_by_a_piece_is_closed_and_opened_again_with_its_language():
    text = "Intro line.\n```python\n" + "".join(f"x_{i} = {i}\n" for i in range(40)) + "```\nAfter.\n"
    pieces = split(text, 120)
    assert all(balanced(p.shown) for p in pieces)
    inside = [p for p in pieces[1:] if p.reopen]
    assert inside and all(p.reopen == "```python\n" for p in inside)
    assert pieces[0].close in ("```", "\n```")


def test_a_tilde_fence_and_a_longer_backtick_run_close_by_their_own_kind():
    text = "~~~~\n" + "a ``` b\n" * 30 + "~~~~\nend\n"
    pieces = split(text, 64)
    assert all(p.reopen in ("", "~~~~\n") for p in pieces) and any(p.reopen for p in pieces)
    assert all(p.close in ("", "~~~~", "\n~~~~") for p in pieces)


def test_a_cut_prefers_a_line_end_over_the_middle_of_a_word():
    pieces = split("alpha beta gamma delta\n" * 10, 50)
    assert all(p.body.endswith("\n") for p in pieces)


def test_a_text_with_no_break_is_cut_hard_and_still_whole():
    pieces = split("x" * 100, MIN_CHARS)
    assert "".join(p.body for p in pieces) == "x" * 100 and all(len(p.shown) <= MIN_CHARS for p in pieces)


def test_an_unclosed_fence_in_the_text_is_not_closed_at_its_end():
    pieces = split("```\n" + "line\n" * 30, 40)
    assert pieces[-1].close == ""


def test_a_limit_too_small_for_a_fence_is_refused():
    with pytest.raises(ValueError):
        split("text", MIN_CHARS - 1)


def test_a_run_too_long_to_be_a_fence_is_cut_as_text_and_every_piece_still_fits():
    text = "`" * 1200 + "\n" + "word " * 2000 + "\n" + "`" * 1200 + "\n"
    pieces = split(text, 2000)
    assert "".join(p.body for p in pieces) == text
    assert all(len(p.shown) <= 2000 for p in pieces) and len(pieces) < 10
    fenced = "`" * FENCE_MAX_RUN + "\n" + "x = 1\n" * 400 + "`" * FENCE_MAX_RUN + "\n"
    assert any(p.reopen for p in split(fenced, 200)), "a run at the limit is still a fence"


def test_a_cut_inside_a_fences_opening_line_cuts_before_it():
    """A cut in the opening fence's info string left a partial fence with no close."""
    text = "x" * 20 + "\n```python " + "word " * 12 + "\n" + "code\n" * 10 + "```\n"
    pieces = split(text, 64)
    assert "".join(p.body for p in pieces) == text
    assert all(balanced(p.shown) and len(p.shown) <= 64 for p in pieces)
    assert pieces[0].body == "x" * 20 + "\n", "the piece ends before the fence line, not inside it"


def test_an_opening_line_too_long_for_a_piece_is_closed_where_it_is_cut():
    text = "```" + " w" * 60 + "\n" + "code\n" * 4 + "```\n"
    pieces = split(text, MIN_CHARS)
    assert "".join(p.body for p in pieces) == text
    assert all(balanced(p.shown) and len(p.shown) <= MIN_CHARS for p in pieces)
