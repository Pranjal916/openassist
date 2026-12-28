"""The daily prune of kept prompt and response text empties what is past the owner's days and nothing else."""

from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest

from core.db.events import SqliteEventSink
from core.jobs import builtin as builtin_mod
from core.jobs import call_text_prune
from core.views.reads.trace import steps_of
from core.jobs.scheduler.schedule import load_jobs
from core.settings import store as settings_mod
from core.types import Caps, Event
from tests.doubles import fresh_db

DAY = 86_400_000
NOW = 100 * DAY


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    c = fresh_db(tmp_path / "m.db")
    return c


def _kept_call(conn, trace_id, age_days):
    """A finished turn whose one model call was made `age_days` ago, with its text kept."""
    sink = SqliteEventSink(conn)
    sink.start_run(trace_id, "ask", "memory", "cheap", "agent", Caps(), NOW - age_days * DAY,
                   raw_prompt="ask")
    sink.emit(Event(trace_id=trace_id, span_id=f"{trace_id}-1", kind="model_call",
                    ts=NOW - age_days * DAY, provider="ollama", model="m",
                    call_text={"system": "persona", "request": [{"role": "user", "content": "ask"}],
                               "response": "the answer"}))
    sink.finish_run(trace_id, "ok", NOW - age_days * DAY + 1, "the answer")


def _call(conn, trace_id):
    return next(s for s in steps_of(conn, trace_id)["steps"] if s["kind"] == "model_call")


def test_the_prune_empties_text_past_the_days_and_the_trace_says_no_longer_kept(conn):
    settings_mod.set_value(conn, "retention.days", 7)
    _kept_call(conn, "old", 9)
    _kept_call(conn, "fresh", 2)
    said = call_text_prune.run(conn, now=NOW)
    assert "1 model call" in said and "7 days" in said
    old = _call(conn, "old")
    assert old["retention"] == "text no longer kept"
    assert "request" not in old and "response" not in old
    # CONTROL: the call inside the window survives, whole.
    fresh = _call(conn, "fresh")
    assert fresh["response"] == "the answer" and "retention" not in fresh
    # the prune is the text and nothing else: the event row and its sizes are still there
    assert conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'model_call'").fetchone()[0] == 2
    assert steps_of(conn, "old")["steps"][-1]["text"] == "the answer"


def test_switching_off_stops_new_writes_and_the_next_prune_removes_the_rest(conn):
    settings_mod.set_value(conn, "retention.days", 30)
    _kept_call(conn, "inside", 2)
    settings_mod.set_value(conn, "retention.days", 0)
    call_text_prune.run(conn, now=NOW)
    assert _call(conn, "inside")["retention"] == "text no longer kept"
    assert conn.execute("SELECT COUNT(*) FROM call_text WHERE response IS NOT NULL").fetchone()[0] == 0


def test_a_second_prune_has_nothing_left_to_do(conn):
    settings_mod.set_value(conn, "retention.days", 7)
    _kept_call(conn, "old", 9)
    call_text_prune.run(conn, now=NOW)
    assert "0 model call" in call_text_prune.run(conn, now=NOW + 1)


def test_the_job_is_scheduled_daily_in_its_own_zone_and_has_a_handler(conn):
    job = next(j for j in load_jobs() if j.name == call_text_prune.JOB)
    assert job.enabled and job.every == "day" and job.tz
    outcome = builtin_mod.handler_for(call_text_prune.JOB)(conn, job)
    assert outcome.status == "ok" and "retention is off" in outcome.detail


def test_an_unreadable_lever_fails_the_prune_and_deletes_nothing(conn):
    settings_mod.set_value(conn, "retention.days", 7)
    _kept_call(conn, "old", 9)
    conn.execute("UPDATE settings SET json = 'not json' WHERE key = 'retention.days'")
    with pytest.raises(RuntimeError, match="retention.days"):
        call_text_prune.run(conn, now=NOW)
    assert conn.execute("SELECT COUNT(*) FROM call_text WHERE pruned_ms IS NULL").fetchone()[0] == 1


def test_the_prune_also_removes_note_write_history_past_its_window_and_says_so(conn, tmp_path, monkeypatch):
    trail = tmp_path / "memwrite"
    trail.mkdir()
    monkeypatch.setenv("OPENASSIST_MEMWRITE_DIR", str(trail))
    now = datetime(2026, 11, 14, 4, 15, tzinfo=timezone.utc)
    old, young = trail / "memwrite-2026-06-01.jsonl", trail / "memwrite-2026-11-13.jsonl"
    old.write_text("{}\n", encoding="utf-8")
    young.write_text("{}\n", encoding="utf-8")
    (trail / "memwrite").mkdir()
    stale = trail / "memwrite" / "t-1.diff"
    stale.write_text("--- a\n", encoding="utf-8")
    os.utime(stale, (0, 0))

    said = call_text_prune.run(conn, now=int(now.timestamp() * 1000))

    assert not old.exists() and not stale.exists() and young.exists()
    assert "removed 1 day(s) and 1 diff(s) of note-write history past its window" in said
