"""What the model read, what it re-read, and where the wait went."""

from __future__ import annotations

import json

from core.cost import metering
from tests.doubles import fresh_db


class _Result:
    """The six-field contract `event_for` documents, plus the two fields under test.

    Deliberately not a `ChatResult`: `event_for` is unannotated on purpose so that pricing
    does not drag `core.inference.model` into the import cycle, and a test that imported the class
    to build its input would quietly assert the opposite of that design.
    """

    def __init__(self, *, tokens_in, cached_in=0, tokens_out=100, provider="openai",
                 model="gpt-4o", timings=None, metered=True):
        self.tokens_in = tokens_in
        self.cached_in = cached_in
        self.tokens_out = tokens_out
        self.provider = provider
        self.model = model
        self.latency_ms = 1200
        self.status = "ok"
        self.metered = metered
        self.timings = timings or {}


def test_a_cache_read_is_not_billed_as_a_fresh_read():
    """The defect in one line."""
    fresh = metering.event_for(_Result(tokens_in=10_000), trace_id="t")
    cached = metering.event_for(_Result(tokens_in=10_000, cached_in=9_000), trace_id="t")
    assert cached.cost < fresh.cost, 'a mostly-cached call cost the same as one the model read from scratch'


def test_the_split_matches_what_the_events_table_says_it_holds():
    """`001_init.sql`: `tokens_in` is UNCACHED input and total input is that plus `cache_read`."""
    event = metering.event_for(_Result(tokens_in=10_000, cached_in=9_000), trace_id="t")
    assert event.tokens_in == 1_000
    assert event.cache_read == 9_000
    assert event.total_input == 10_000


def test_a_producer_that_reports_nonsense_does_not_bill_negative_tokens():
    """More cached than total means the producer is wrong about one of the two."""
    event = metering.event_for(_Result(tokens_in=100, cached_in=900), trace_id="t")
    assert event.tokens_in == 0
    assert event.cost >= 0.0


def test_a_producer_with_no_cached_field_is_unchanged():
    """`event_for` takes anything meeting the six-field contract in its docstring."""
    class _Old:
        tokens_in, tokens_out = 500, 50
        provider, model = "ollama-local", "qwen3.8"
        latency_ms, status = 900, "ok"
        metered = False

    event = metering.event_for(_Old(), trace_id="t")
    assert event.tokens_in == 500
    assert event.cache_read == 0
    assert event.cost == 0.0


def test_the_timings_land_in_the_ledger_and_absence_stays_null(tmp_path, monkeypatch):
    """NULL rather than `{}` for a producer that does not decompose its latency — which is both provider dialects."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    from core.db import events as events_mod

    conn = fresh_db(tmp_path / "openassist.db")
    sink = events_mod.SqliteEventSink(conn)

    sink.emit(metering.event_for(
        _Result(tokens_in=10, provider="ollama-local", model="qwen3.8", metered=False,
                timings={"total_ms": 9_000, "load_ms": 7_000}), trace_id="local"))
    sink.emit(metering.event_for(_Result(tokens_in=10), trace_id="remote"))

    rows = {r["trace_id"]: r["timings"] for r in
            conn.execute("SELECT trace_id, timings FROM events").fetchall()}
    assert json.loads(rows["local"]) == {"total_ms": 9_000, "load_ms": 7_000}
    assert rows["remote"] is None, "a producer that does not say wrote an empty object"
    conn.close()
