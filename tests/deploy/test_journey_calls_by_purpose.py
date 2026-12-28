"""`calls_by_purpose`: the two model-call walls count a turn's calls by what each is."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.deploy import journey_view

REPO = Path(__file__).resolve().parents[2]


journey = pytest.fixture(journey_view.load, scope="module", name="journey")


@pytest.mark.parametrize("rows, counted", [
    ([{"status": "ok"}, {"purpose": None}], {"chat": 2}),
    ([{"purpose": "recall", "overhead": True}, {}, {}], {"chat": 2, "rewrite": 1}),
    ([{"purpose": "recall", "overhead": 1}, {"purpose": "answer", "overhead": None}], {"rewrite": 1, "chat": 1}),
    ([{"purpose": "intent", "overhead": True}, {}], {"utility": 1, "chat": 1}),
    ([{"purpose": "curate", "overhead": None}], {"chat": 1}),
    ([{}, {}], {"chat": 2}),
])
def test_a_turns_calls_are_counted_by_their_overhead_flag_and_purpose(journey, rows, counted):
    assert dict(journey.calls_by_purpose(rows)) == counted


def test_the_rewrite_purpose_is_one_metered_knows_and_no_turn_makes_the_call_any_more(journey):
    from core.security import metered

    assert journey.REWRITE_PURPOSE in metered.PURPOSES
    src = (REPO / "core/agent/context/context.py").read_text()
    assert f'purpose="{journey.REWRITE_PURPOSE}"' not in src, "no model is asked before the first token"
