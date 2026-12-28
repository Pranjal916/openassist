"""The `payload` kind: a task that brings its own subject needs no memory search, and a sentence is not a quotation just because it has apostrophes."""

from __future__ import annotations

import pytest

from datetime import date

from core.agent.context.turnintent import _payloads, compile


def self_contained(raw: str) -> bool:
    return compile(raw, date(2026, 11, 16)).kind == "payload"


def test_a_task_carrying_its_own_content_needs_no_brain():
    raw = ('Which namespace does this belong in?\n\n"Fake invoice INV-0000-QN is unpaid '
           'after 60 days and the bank statement shows no matching transaction."')
    assert self_contained(raw)


def test_a_question_about_your_notes_still_retrieves():
    assert not self_contained("What do my notes say about Bluefin? One sentence.")


def test_a_payload_task_that_also_asks_to_look_something_up_still_retrieves():
    """The dangerous middle case: it has a payload AND a real lookup."""
    raw = ('Does this match what my notes say?\n\n"The Bluefin migration cut p99 latency '
           'from 840ms to 210ms."')
    assert not self_contained(raw)


def test_the_payload_of_a_transform_task_cannot_trigger_retrieval_by_itself():
    """`_LOOKS_OUTWARD` is matched against the instruction only."""
    raw = ("Rewrite this as one clear imperative instruction:\n\nso basically go through "
           "the project notes from last week and pull out the decisions")
    assert self_contained(raw)


#: A long question of this shape (two contractions, many `my`) must not be answered out of an empty context
#: because the payload rule thinks the task brought its own subject.
LONG_QUESTION = (
    "What can you do for me? I'm halfway through my railway layout and I've lost track of it. Which of my"
    " ideas did I rule out, how much of my budget is left after my last order, and which of my "
    "locomotives still need new wheels? Look at my track list, my baseboard notes and my weekly build "
    "hours, and tell me whether my plan still fits the space in my loft."
)


def test_a_sentence_with_two_contractions_is_not_a_supplied_payload():
    """`I'm … it's` used to hand back everything between the two apostrophes as though the owner had quoted it."""
    assert _payloads(LONG_QUESTION) == []
    assert not self_contained(LONG_QUESTION), "this question must reach the brain"


@pytest.mark.parametrize("raw", [
    "I don't know why it's stalling and can't tell what won't work about the timetable",
    "the twins' skates and Alex's car and Mira's dog and the timetable calculation here",
    "y'all should've seen what they're doing with the timetable calculation now",
])
def test_contractions_and_possessives_never_read_as_quotations(raw):
    assert _payloads(raw) == []


@pytest.mark.parametrize("raw", [
    "He said 'the timetable calculation skips late trains entirely' and then left.",
    'Classify "the timetable calculation skips late trains entirely" for me please.',
    "Summarise “the timetable calculation skips late trains entirely” in one line.",
])
def test_a_genuinely_quoted_payload_is_still_found(raw):
    """The other half, and the one that keeps the fix from being 'delete the feature'."""
    assert _payloads(raw) == ["the timetable calculation skips late trains entirely"]
