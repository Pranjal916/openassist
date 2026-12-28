"""The plan card's Reject, in both languages: the reason it sends and the sentence it leaves."""
from __future__ import annotations

import re
from pathlib import Path

from core.db import run_stop

ROOT = Path(__file__).resolve().parents[2]
WIRE = ROOT / "frontend" / "src" / "contract" / "wire.ts"
PLAN_CARD = ROOT / "frontend" / "src" / "surfaces" / "chat" / "PlanCard.tsx"

DECLARED = re.compile(
    r'export const PLAN_REJECTED = \{\s*reason:\s*"([^"]+)",\s*says:\s*"([^"]+)"\s*\}')


def _declared() -> tuple[str, str]:
    found = DECLARED.search(WIRE.read_text(encoding="utf-8"))
    assert found, "PLAN_REJECTED is not declared in wire.ts in the shape this test expects"
    return found.group(1), found.group(2)


def test_the_card_sends_the_reason_the_server_reads():
    assert _declared()[0] == run_stop.PLAN_REJECTED == "plan-rejected"


def test_the_card_says_what_the_server_stores():
    assert _declared()[1] == run_stop.PLAN_REJECTED_SAYS


def test_the_plan_card_draws_the_same_sentence():
    """The prototype's rejected card is a `Rejected` tag and "Nothing ran.": the server's one sentence, "Plan rejected."""
    start, end = run_stop.PLAN_REJECTED_SAYS.split(". ", 1)
    card = PLAN_CARD.read_text(encoding="utf-8")
    assert end in card and start.removeprefix("Plan ").capitalize() in card


def test_the_stop_sentence_it_replaces_is_a_different_one():
    """A control for the two above: they hold the card and the server together, and would hold just as well if both had been set to the generic stop line."""
    assert run_stop.PLAN_REJECTED_SAYS != run_stop.stopped_while_waiting()
