"""The time a question asks about (`core.memory.domain.when`): a table of phrasings read against one fixed day, Tuesday 2026-11-10, the memory bench's "today". Pure: no clock is read."""

from __future__ import annotations

import pytest

from core.memory.domain import when
from core.memory.domain.when import Before, Window

TODAY = "2026-11-10"            # a Tuesday


def W(since: str | None, until: str | None) -> tuple[str | None, str | None]:
    return since, until


#: (question, the window it names). Sixty phrasings in all with the `Before` table below.
WINDOWS = [
    ("What did I cook yesterday?", W("2026-11-09", "2026-11-09")),
    ("What did we eat last night?", W("2026-11-09", "2026-11-09")),
    ("What did I note today?", W("2026-11-10", "2026-11-10")),
    ("Who did I call this morning?", W("2026-11-10", "2026-11-10")),
    ("What did I buy the day before yesterday?", W("2026-11-08", "2026-11-08")),
    ("Where did I buy coffee beans two days ago?", W("2026-11-08", "2026-11-08")),
    ("What happened 3 days ago?", W("2026-11-07", "2026-11-07")),
    ("What did Theo say a week ago?", W("2026-11-02", "2026-11-08")),
    ("What did we plan two weeks ago?", W("2026-10-26", "2026-11-01")),
    ("What did I pay a month ago?", W("2026-10-01", "2026-10-31")),
    ("Where were we a year ago?", W("2025-01-01", "2025-12-31")),
    ("What did I order from the climbing gym last week?", W("2026-11-02", "2026-11-08")),
    ("What meeting do I have this week?", W("2026-11-09", "2026-11-15")),
    ("What is on next week?", W("2026-11-16", "2026-11-22")),
    ("What did I fix earlier this week?", W("2026-11-09", "2026-11-10")),
    ("What did I book the week before last?", W("2026-10-26", "2026-11-01")),
    ("Which museum did I visit over the weekend?", W("2026-11-07", "2026-11-08")),
    ("What did we do at the weekend?", W("2026-11-07", "2026-11-08")),
    ("Where did we go last weekend?", W("2026-11-07", "2026-11-08")),
    ("Who is visiting this weekend?", W("2026-11-14", "2026-11-15")),
    ("What did I do last Friday?", W("2026-11-06", "2026-11-06")),
    ("What did I do last Tuesday?", W("2026-11-03", "2026-11-03")),
    ("What did Petra say on Sunday?", W("2026-11-08", "2026-11-08")),
    ("What did I read in the past few days?", W("2026-11-07", "2026-11-10")),
    ("What changed over the last two weeks?", W("2026-10-27", "2026-11-10")),
    ("What did I spend in the past month?", W("2026-10-11", "2026-11-10")),
    ("When were the winter tyres fitted last month?", W("2026-10-01", "2026-10-31")),
    ("What did I sort out this month?", W("2026-11-01", "2026-11-30")),
    ("What is due next month?", W("2026-12-01", "2026-12-31")),
    ("What did I set up earlier this month?", W("2026-11-01", "2026-11-10")),
    ("How much was the deduction last year?", W("2025-01-01", "2025-12-31")),
    ("What did I finish this year?", W("2026-01-01", "2026-12-31")),
    ("What happened at work in March?", W("2026-03-01", "2026-03-31")),
    ("What did I order in December?", W("2025-12-01", "2025-12-31")),
    ("What did we do in November?", W("2026-11-01", "2026-11-30")),
    ("Where did we camp in August?", W("2026-08-01", "2026-08-31")),
    ("What happened in March 2025?", W("2025-03-01", "2025-03-31")),
    ("What did I sign in May of 2024?", W("2024-05-01", "2024-05-31")),
    ("What did I buy in 2025?", W("2025-01-01", "2025-12-31")),
    ("What happened during the summer?", W("2026-06-01", "2026-08-31")),
    ("What did I plant in spring?", W("2026-03-01", "2026-05-31")),
    ("Where did we ski last winter?", W("2025-12-01", "2026-02-28")),
    ("What has changed since March?", W("2026-03-01", "2026-11-10")),
    ("What did I pay since 2025?", W("2025-01-01", "2026-11-10")),
    ("What happened since last week?", W("2026-11-02", "2026-11-10")),
    ("What did I note until September?", W(None, "2026-09-30")),
    ("What was decided after June?", W("2026-07-01", None)),
    ("What happened on 2026-03-14?", W("2026-03-14", "2026-03-14")),
    ("What did I book back in April?", W("2026-04-01", "2026-04-30")),
]

#: (question, the anchor, the window the anchor names or None).
BEFORES = [
    ("Where did Mara live before Marrowick?", ("marrowick",), None),
    ("What did Mara drive before the Ioniq?", ("ioniq",), None),
    ("What router did the homelab have before?", (), None),
    ("Which floor was Mara's desk on before October?", (), W(None, "2026-09-30")),
    ("What did I weigh before 2025?", (), W(None, "2024-12-31")),
    ("When was the Kyoto trip originally planned?", (), None),
    ("When was the Harbor launch first planned for?", (), None),
    ("Who was Mara's manager at her old job?", (), None),
    ("Where did I used to climb?", (), None),
    ("What did the savings account pay earlier in the year?", (), None),
    ("How big was the emergency fund at the start of the year?", (), None),
]

NONE = [
    "Where does Mara live now?",
    "How old is Biscuit?",
    "What is the wifi password?",
    "When did I get the new car?",
    "May I see the notes on the lease?",
    "What does the old Harlow landlord do now?",
    "Where does she work these days, before or after the move?",
]


def test_the_table_holds_sixty_phrasings():
    assert len(WINDOWS) + len(BEFORES) >= 60


@pytest.mark.parametrize(("question", "days"), WINDOWS, ids=[q for q, _ in WINDOWS])
def test_a_phrase_names_its_days(question, days):
    found = when.parse(question, TODAY)
    assert isinstance(found, Window), found
    assert (found.since, found.until) == days


@pytest.mark.parametrize(("question", "anchor", "within"), BEFORES, ids=[q for q, _, _ in BEFORES])
def test_a_question_about_before_a_change_is_a_before(question, anchor, within):
    found = when.parse(question, TODAY)
    assert isinstance(found, Before), found
    assert found.anchor == anchor
    assert (None if found.within is None else (found.within.since, found.within.until)) == within


@pytest.mark.parametrize("question", NONE)
def test_a_question_that_names_no_time_has_none(question):
    assert when.parse(question, TODAY) is None


def test_a_month_named_alone_is_the_last_one_on_or_before_today():
    assert (when.parse("in March", "2026-02-10").since, when.parse("in March", "2026-04-02").since) == ("2025-03-01", "2026-03-01")
    assert when.parse("in winter", "2026-01-15") == Window("2025-12-01", "2026-02-28", "in winter")


def test_a_window_holds_its_days_inclusive_and_never_an_undated_claim():
    week = Window("2026-11-02", "2026-11-08")
    assert [week.holds(d) for d in ("2026-11-02", "2026-11-08", "2026-11-09", "2026-11-01", "", None)] == [True, True, False, False, False, False]
    assert week.holds("2026-11-05T09:00") and Window(None, "2026-01-01").holds("1999-05-05") and Window("2026-01-01", None).holds("2030-01-01")


def test_history_is_a_before_question_or_asked_for_and_the_models_window_wins():
    assert when.asked("Where did Mara live before Marrowick?", TODAY).history
    assert not when.asked("Where does Mara live?", TODAY).history
    assert when.asked("Where does Mara live?", TODAY, history=True).history
    asked = when.asked("What did I book last week?", TODAY, since="2026-01-01")
    assert (asked.window.since, asked.window.until) == ("2026-01-01", None)
    assert when.asked("Which floor was Mara's desk on before October?", TODAY).window == Window(None, "2026-09-30")


def test_a_claim_names_a_window_in_the_questions_own_words_whatever_day_it_was_said():
    assert when.parse("What renews in February?", TODAY).named_in("The Linear seat renews in February")
    assert when.parse("What was the deduction last year?", TODAY).named_in("The deduction was 1,200 dollars last year")
    assert not when.parse("What renews in February?", TODAY).named_in("The Linear seat renews in March")
    assert not Window("2026-01-01", "2026-01-31").named_in("anything in January"), "a window the model named by its days names no words"
