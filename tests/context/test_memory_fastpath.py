"""The fast path: which turns pay for a prefetch, and which never may be skipped."""

from __future__ import annotations

import pytest

from datetime import date

from core.agent.context import turnintent


def _ladder(text: str) -> bool:
    """The decision as the context stage reads it: the turn intent's, payload rule included."""
    return turnintent.compile(text, date(2026, 11, 16)).searches


def test_the_turn_that_burned_us_before():
    """A message of this shape is why this rule defaults to retrieving."""
    assert _ladder("what is my weekend looking like right now, checking my calendar and "
                   "the open slots I have")


def test_the_turn_that_refused_the_looser_guard():
    """A question about the machine joined to one about the user's own things must retrieve."""
    assert _ladder("what can you do for me and what is the warranty card saying and the cost")


@pytest.mark.parametrize("text", [
    "How many board games do I have?",
    "how many laps did i swim at the pool last month, can you check?",
    "From my notes only, in one sentence: what is in my railway brain? Cite one note path.",
    "which bits of the track plan could u sort out without me",
    "what comes first for my baseboard this weekend?",
    "what did I decide about the paint colour",
    "thanks, now what did I decide about the paint",     # courtesy is not a prefix match
    "",                                                   # nothing to read is not a licence
    "   ",
])
def test_a_turn_about_the_owners_world_always_retrieves(text):
    """Questions about the user's own things always search; the last three rows are not questions at all."""
    assert _ladder(text)


@pytest.mark.parametrize("text", [
    "what are your capabilities? Do you run in a sandbox",
    "any new changes on you this week?",
    "What are your capabilites?",
    "who are you",
    "whats your architecture",
])
def test_a_question_about_the_machine_needs_no_note(text):
    """The machine itself is a common thing to ask about, and needs no note."""
    assert not _ladder(text)


@pytest.mark.parametrize("text", ["hello", "thanks!", "hi", "good morning", "ok", "cheers"])
def test_bare_courtesy_needs_no_note(text):
    """A bare `hello` must not pay for a prefetch."""
    assert not _ladder(text)


def test_the_rule_is_not_a_prefix_match():
    """`search` instead of `fullmatch` on the courtesy pattern is how this would have quietly
    become a prefix match and started eating real questions."""
    assert _ladder("hi — what does my warranty say about the repair window")


def test_the_skip_rate_on_a_sample_is_stated_not_assumed():
    """The rule is a tradeoff, so its operating point is pinned rather than left to drift."""
    turns = [
        # thirteen sample turns, in a mix of the shapes that arrive
        "How many board games do I have?", "What are your capabilites?",
        "How many wagons are on the shelf in my loft?",
        "any new changes on you this week?",
        "how many laps did i swim at the pool last month, can you check?",
        "what can you do for me?", "hello what can you do for me?",
        "what are your capabilities? Do you run in a sandbox",
        "From my notes only, in one sentence: what is in my railway brain?",
        "what is happening?", "hello", "thanks!",
        "what can you do for me and what is the warranty card saying and the cost",
    ]
    skipped = [t for t in turns if not _ladder(t)]
    assert len(skipped) == 5, f"the operating point moved: {skipped}"
    assert all("my" not in t.lower().split() for t in skipped)
