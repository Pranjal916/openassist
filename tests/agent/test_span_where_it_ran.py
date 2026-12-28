"""A call's span says where it ran as the row recorded it, and says nothing when nobody did."""

from __future__ import annotations

import pytest

from core.agent.loop.frames import span_frame
from core.views.reads import trace as trace_reads
from core.types import Event


def _event(on_machine):
    return Event(trace_id="t", span_id="s", kind="model_call", provider="ollama-local", model="m", on_machine=on_machine)


@pytest.mark.parametrize("recorded,expected", [(True, {"local": True}), (False, {"local": False}), (None, {})])
def test_the_live_frame_carries_what_the_row_recorded_and_nothing_when_nobody_did(recorded, expected):
    """The live frame says where a call ran as its row recorded."""
    frame = span_frame(_event(recorded))
    assert {k: v for k, v in frame.items() if k == "local"} == expected


@pytest.mark.parametrize("stored,expected", [(1, {"local": True}), (0, {"local": False}), (None, {})])
def test_the_reopened_trace_says_the_same(stored, expected):
    """The reopened trace says where a call ran as its row recorded."""
    row = {"kind": "model_call", "ts": 1, "span_id": "s", "parent_id": None, "provider": "openai", "model": "m", "tier": None, "tokens_in": 0,
           "tokens_out": 0, "cache_read": 0, "cost": 0.0, "allowed": 1, "latency_ms": 1, "status": "ok", "input_summary": None, "on_machine": stored,
           "timings": None, "purpose": None, "overhead": 0}
    step = trace_reads._call_step(row, compaction=None)
    assert {k: v for k, v in step.items() if k == "local"} == expected
