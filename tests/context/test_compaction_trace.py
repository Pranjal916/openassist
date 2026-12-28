"""Migration 091: a compaction pass rides the model_call span it made room for."""

from __future__ import annotations

import dataclasses
import json

from core.db.events import SqliteEventSink
from core.compaction.domain.record import CompactionRecord
from core.views.reads.trace import steps_of
from core.types import Caps, Event

T0 = 1_000_000


def _sink(conn, trace: str) -> SqliteEventSink:
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "a long run", "work", "cheap", "provider:custom", Caps(), T0,
                   raw_prompt="a long run", model="stub-small")
    return sink


def _record(**over) -> CompactionRecord:
    fields = dict(rung="clear", outcome="cleared", caller="auto", trigger=23_040, window=32_768, basis="measured", before=24_100, after=17_800, freed=6_300)
    fields.update(over)
    return CompactionRecord(**fields)


def _model_call_step(trace: dict) -> dict:
    return next(s for s in trace["steps"] if s["kind"] == "model_call")


def _wire(record: CompactionRecord) -> dict:
    """The record as it reads back off the wire: JSON round-tripped."""
    return json.loads(json.dumps(dataclasses.asdict(record)))


def test_the_migration_creates_the_side_table(db):
    cols = {r["name"] for r in db.execute("PRAGMA table_info(compaction_records)")}
    assert cols == {"span_id", "trace_id", "record"}
    pk = [r["name"] for r in db.execute("PRAGMA table_info(compaction_records)") if r["pk"]]
    assert pk == ["span_id"]


def test_a_passs_record_rides_the_following_model_calls_span_and_reads_back(db):
    sink = _sink(db, "t-rides")
    record = _record()
    sink.emit(Event(trace_id="t-rides", span_id="turn-1", kind="model_call", ts=T0 + 100,
                    provider="custom", model="stub-small", tier="cheap", tokens_in=40,
                    tokens_out=9, latency_ms=300, status="ok",
                    compaction=dataclasses.asdict(record)))
    sink.finish_run("t-rides", "ok", T0 + 200, "done")

    trace = steps_of(db, "t-rides")
    call = _model_call_step(trace)
    assert call["compaction"] == _wire(record)
    assert call["compaction"]["outcome"] == "cleared"
    assert call["compaction"]["before"] == 24_100 and call["compaction"]["after"] == 17_800


def test_a_summary_pass_judged_ineffective_is_recorded_too(db):
    """A summary pass that did not help is recorded as such, with the provider's own count after it."""
    sink = _sink(db, "t-below-min")
    record = _record(rung="summary", outcome="ineffective", before=24_100, after=23_900, measured_after=21_000)
    sink.emit(Event(trace_id="t-below-min", span_id="turn-1", kind="model_call", ts=T0 + 100,
                    provider="custom", model="stub-small", status="ok",
                    compaction=dataclasses.asdict(record)))
    sink.finish_run("t-below-min", "ok", T0 + 200, "done")

    call = _model_call_step(steps_of(db, "t-below-min"))
    assert call["compaction"]["outcome"] == "ineffective"
    assert call["compaction"]["measured_after"] == 21_000


def test_a_pass_with_no_following_call_still_reads_back(db):
    """The loop's own rule (`_terminal`)."""
    sink = _sink(db, "t-no-call")
    record = _record(rung="summary", outcome="fallback", fallback="the summariser failed (TimeoutError)")
    sink.emit(Event(trace_id="t-no-call", span_id="terminal-1", kind="model_call",
                    ts=T0 + 100, status="refused", input_summary="too big to fit",
                    compaction=dataclasses.asdict(record)))
    sink.finish_run("t-no-call", "refused", T0 + 100, "too big to fit")

    trace = steps_of(db, "t-no-call")
    kinds = [s["kind"] for s in trace["steps"]]
    assert kinds == ["prompt", "model_call", "answer"], "the run's whole trace"
    call = _model_call_step(trace)
    assert call["status"] == "refused"
    assert call["compaction"]["outcome"] == "fallback"


def test_another_runs_records_never_join(db):
    sink_a, sink_b = _sink(db, "run-a"), _sink(db, "run-b")
    sink_a.emit(Event(trace_id="run-a", span_id="a-turn", kind="model_call", ts=T0 + 100,
                      status="ok", compaction=dataclasses.asdict(_record(outcome="cleared"))))
    sink_b.emit(Event(trace_id="run-b", span_id="b-turn", kind="model_call", ts=T0 + 100,
                      status="ok",
                      compaction=dataclasses.asdict(_record(rung="summary", outcome="ineffective"))))
    sink_a.finish_run("run-a", "ok", T0 + 200, "done")
    sink_b.finish_run("run-b", "ok", T0 + 200, "done")

    call_a = _model_call_step(steps_of(db, "run-a"))
    call_b = _model_call_step(steps_of(db, "run-b"))
    assert call_a["compaction"]["outcome"] == "cleared"
    assert call_b["compaction"]["outcome"] == "ineffective"
    assert db.execute("SELECT COUNT(*) c FROM compaction_records").fetchone()["c"] == 2


def test_the_trace_without_any_compaction_is_byte_identical_to_today(db):
    """No `compaction` key at all — not `None`, not omitted-then-defaulted — for the run the feature never touched."""
    sink = _sink(db, "t-plain")
    sink.emit(Event(trace_id="t-plain", span_id="turn-1", kind="model_call", ts=T0 + 100,
                    provider="custom", model="stub-small", tier="cheap", tokens_in=40,
                    tokens_out=9, latency_ms=300, status="ok"))
    sink.finish_run("t-plain", "ok", T0 + 200, "It is called the Heron.")

    trace = steps_of(db, "t-plain")
    call = _model_call_step(trace)
    assert "compaction" not in call
    assert call == {"kind": "model_call", "ts": T0 + 100, "span_id": "turn-1",
                    "parent_id": None, "provider": "custom", "model": "stub-small",
                    "tier": "cheap", "tokens_in": 40, "tokens_out": 9, "cache_read": 0,
                    "cost": 0.0, "allowed": 1, "latency_ms": 300, "status": "ok",
                    "seq": 1, "retention": "retention off: text not stored"}


def test_compaction_is_never_attached_to_a_model_skip(db):
    """The design's own line: 'the model_call step gains an optional compaction field' — never `model_skip`."""
    sink = _sink(db, "t-skip")
    sink.emit(Event(trace_id="t-skip", span_id="skip-1", kind="model_skip", ts=T0 + 50,
                    status="skipped", allowed=None, latency_ms=0))
    # A record keyed to the skip's own span, as if a bug attached one there anyway.
    db.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)",
              ("skip-1", "t-skip", '{"outcome": "cleared"}'))
    sink.emit(Event(trace_id="t-skip", span_id="turn-1", kind="model_call", ts=T0 + 100,
                    status="ok"))
    sink.finish_run("t-skip", "ok", T0 + 200, "done")

    trace = steps_of(db, "t-skip")
    skip = next(s for s in trace["steps"] if s["kind"] == "model_skip")
    call = next(s for s in trace["steps"] if s["kind"] == "model_call")
    assert "compaction" not in skip
    assert "compaction" not in call
