"""A background task's report does not end on a line that only cites the owner's notes."""

from __future__ import annotations

import pytest

from core.agent.subagents import delivery

FINDING = "The three invoices total 412, due on the 3rd, 10th and 17th."


def report(body: str) -> str:
    return delivery.report_text("add up the invoices", "ok", body, "t-none")


@pytest.mark.parametrize("tail", [
    "(memory/2026-11-15.md)",
    "[memory/2026-11-15.md:3]",
    "Source: memory/2026-11-15.md",
    "Sources: memory/2026-11-15.md, memory/areas/home.md",
    "(you, chat, 2026-11-15)",
    "— [own] you, chat, 2026-11-15",
    "*(MEMORY.md)*",
])
def test_a_report_does_not_end_on_a_line_that_only_cites_a_note(tail):
    text = report(f"{FINDING}\n\n{tail}")
    assert text.endswith(FINDING) and tail not in text
    assert text.startswith("Background · add up the invoices · ok")


def test_two_citation_lines_at_the_end_both_go():
    assert report(f"{FINDING}\n(memory/2026-11-15.md)\n[memory/areas/home.md]").endswith(FINDING)


@pytest.mark.parametrize("body", [
    f"{FINDING} See memory/2026-11-15.md for the dates.",                  # a note named inside a sentence
    f"{FINDING}\n\nNext step: check memory/2026-11-15.md",                  # a last line that says more
    f"{FINDING}\n\n(memory/2026-11-15.md)\n\nThe neighbour also wrote.",     # not at the end
    "(memory/2026-11-15.md)",                                                # nothing else to say: said as it was
    "See https://example.com/memory/2026-11-15.md",
])
def test_a_report_that_says_more_than_the_citation_is_kept_as_it_was(body):
    assert body in report(body) or body.strip() in report(body)
