"""A policy file broken while the clock runs stalls every tick, and the stall is said where the owner looks."""

from __future__ import annotations

import asyncio

import pytest

from core.views import reads
from core.jobs.scheduler import daemon as daemon_mod
from core.jobs.scheduler import liveness
from core.security import rails
from tests.doubles import fresh_db
from core.agent.loop.bootstrap import SCHEDULER_LOOP

BROKEN = "agent.silent_days is required in /policy.json and must be a positive integer; the file does not carry it"


@pytest.fixture
def db(tmp_path):
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def _clock(db, monkeypatch, loader, ticks):
    """The clock for `ticks` passes, with `loader` standing in for the policy-reading `running_jobs`."""
    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        return []

    async def fake_recover(conn, *, log=None, loop=None):
        return []

    said: list[str] = []
    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])
    monkeypatch.setattr(daemon_mod, "running_jobs", loader)
    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=said.append, loop=SCHEDULER_LOOP).serve(max_ticks=ticks))
    return said


def _breaks(*_a, **_k):
    raise rails.PolicyKeyError(BROKEN)


def test_a_clock_whose_policy_read_fails_every_tick_records_the_key_and_the_count(db, monkeypatch):
    said = _clock(db, monkeypatch, _breaks, ticks=3)
    found = liveness.state(db)
    assert found["failed_ticks"] == 3
    assert "agent.silent_days" in found["tick_error"] and found["tick_error"].startswith("PolicyKeyError")
    assert found["last_ok_ms"] is None
    assert any("tick error" in line for line in said), "the log line stays"


def test_one_failing_tick_followed_by_a_good_one_clears_the_line(db, monkeypatch):
    """The control: a hiccup is not a stall, and the screen forgets it."""
    calls = []

    def once(*_a, **_k):
        calls.append(1)
        if len(calls) == 1:
            raise rails.PolicyKeyError(BROKEN)
        return []

    _clock(db, monkeypatch, once, ticks=2)
    found = liveness.state(db)
    assert found["failed_ticks"] == 0 and found["tick_error"] is None
    assert found["last_ok_ms"] is not None


def test_the_error_is_bounded_and_carries_no_bearer(db, monkeypatch):
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "s3cr3t-bearer-value-0123456789abcdef")

    def breaks(*_a, **_k):
        raise RuntimeError("x" * 5000 + " s3cr3t-bearer-value-0123456789abcdef")

    _clock(db, monkeypatch, breaks, ticks=1)
    said = liveness.state(db)["tick_error"]
    assert len(said) <= liveness.TICK_ERROR_CHARS and "s3cr3t" not in said


def test_the_schedule_read_carries_the_stall(db, monkeypatch):
    _clock(db, monkeypatch, _breaks, ticks=2)
    scheduler = reads.schedule_dict(db)["scheduler"]
    assert scheduler["failed_ticks"] == 2 and "agent.silent_days" in scheduler["tick_error"]
    assert scheduler["last_ok_ms"] is None


def test_a_database_behind_the_columns_still_answers(db):
    """Migration 140 may not have run where the door is newer than the clock's database."""
    db.execute("ALTER TABLE scheduler_pulse DROP COLUMN tick_error")
    db.commit()
    assert liveness.ticks(db) is None


def test_a_failed_job_tells_the_owner_once_a_day_whichever_way_it_failed(db):
    """Built-in jobs (topics, curate, memory-embed) deliver to no Today card: a failure is a notice in the bell, deduped per job per day."""
    from core.jobs.scheduler import queue as queue_mod

    def row(job, status="running", trace=None):
        with db:
            return db.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, status, attempt, trace_id) VALUES (?, ?, 1, ?, 1, ?)",
                              (job, db.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0], status, trace)).lastrowid

    queue_mod.finish(db, row("topics"), "failed", reason="custom/claude/haiku unreachable")
    queue_mod.finish(db, row("topics"), "failed", reason="unreachable again")
    queue_mod.finish(db, row("ideas"), "ok")
    queue_mod.finish_running(db, row("curate"), "failed", reason="the answer was not usable JSON")
    row("memory-embed", "needs_approval", "t-embed")
    queue_mod.finish_resumed(db, "t-embed", "error", False, "the vault was not reachable")

    told = {r["label"]: r["detail"] for r in db.execute("SELECT label, detail FROM operations WHERE kind = 'notice'")}
    assert set(told) == {"topics (scheduled job)", "curate (scheduled job)", "memory-embed (scheduled job)"}, told
    assert "haiku unreachable" in told["topics (scheduled job)"]
