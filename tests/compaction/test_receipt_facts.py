"""What a pass puts on the receipt: the facts of it ride the live span of the call it made room for."""

from __future__ import annotations

import dataclasses
import json

from core.compaction.domain.record import RECEIPT_KEYS, CompactionRecord, receipt_facts
from core.agent.loop.frames import span_frame
from core.views.reads import trace as trace_reads
from core.types import Event

RECORD = CompactionRecord(rung="summary", outcome="summarised", caller="auto", trigger=23_040, window=32_768, basis="measured", before=24_000, after=16_000, freed=8_000,
                          summary="the checkpoint " * 400, summariser={"model": "m", "units": 300}, fallback="")


def test_the_facts_are_what_the_receipt_reads_and_never_the_checkpoints_words():
    facts = receipt_facts(dataclasses.asdict(RECORD))
    assert set(facts) == set(RECEIPT_KEYS) and facts["outcome"] == "summarised" and facts["freed"] == 8_000
    assert "summary" not in facts and "summariser" not in facts
    assert receipt_facts({"outcome": "cleared"}) == {"outcome": "cleared"}, "a record from before a field existed gives what it has"


def test_the_live_span_of_the_call_a_pass_made_room_for_carries_the_facts():
    event = Event(trace_id="t", span_id="s", kind="model_call", provider="ollama-local", model="m", compaction=dataclasses.asdict(RECORD))
    frame = span_frame(event)
    assert frame["compaction"] == receipt_facts(dataclasses.asdict(RECORD))
    assert "the checkpoint" not in json.dumps(frame)


def test_a_span_with_no_pass_and_a_tool_call_carry_none():
    assert "compaction" not in span_frame(Event(trace_id="t", span_id="s", kind="model_call", model="m"))
    assert "compaction" not in span_frame(Event(trace_id="t", span_id="s", kind="tool_call", tool="bash", compaction=dataclasses.asdict(RECORD)))


def test_the_reopened_trace_agrees_with_the_live_frame_on_the_facts_it_shares():
    """The trace keeps the whole record (its page reads `before`, `after`, `freed`); every fact the live frame carries has the same value there."""
    live = span_frame(Event(trace_id="t", span_id="s", kind="model_call", provider="ollama-local", model="m", compaction=dataclasses.asdict(RECORD)))["compaction"]
    row = {"kind": "model_call", "ts": 1, "span_id": "s", "parent_id": None, "provider": "ollama-local", "model": "m", "tier": None, "tokens_in": 0, "tokens_out": 0, "cache_read": 0,
           "cost": 0.0, "allowed": 1, "latency_ms": 1, "status": "ok", "input_summary": None, "on_machine": 1, "timings": None, "purpose": None, "overhead": 0}
    stored = trace_reads._call_step(row, compaction=json.dumps(dataclasses.asdict(RECORD)))["compaction"]
    assert {k: stored[k] for k in live} == live
