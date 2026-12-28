"""The Automation screen stops assuming the daemon is alive."""

from __future__ import annotations

import sqlite3

import pytest

from core.views import reads
from core.jobs.scheduler import liveness
from core.types import now_ms
from tests.doubles import fresh_db
from core.agent.loop.bootstrap import SCHEDULER_LOOP


@pytest.fixture
def conn(tmp_path):
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


@pytest.fixture
def wanted(monkeypatch):
    """An instance whose profile says a scheduler should be running."""
    monkeypatch.setattr(liveness, "_wanted", lambda: True)


def test_a_scheduler_that_has_never_checked_in_is_not_alive(conn, wanted):
    found = liveness.state(conn)
    assert found["alive"] is False
    assert found["by_design"] is False
    assert "never checked in" in found["detail"]


def test_a_pulse_from_a_moment_ago_is_alive(conn, wanted):
    liveness.beat(conn, jobs=4, tick_s=30.0)
    found = liveness.state(conn)
    assert found["alive"] is True
    assert found["jobs"] == 4


def test_a_pulse_that_stopped_is_not_alive(conn, wanted):
    """The case a pid check gets wrong: the process exists, the loop is not going round."""
    liveness.beat(conn, jobs=4, tick_s=30.0)
    found = liveness.state(conn, now=now_ms() + 10 * 60 * 1000)
    assert found["alive"] is False
    assert "last checked in" in found["detail"]


def test_the_staleness_threshold_follows_the_daemons_own_cadence(conn, wanted):
    """Not a constant in the liveness module."""
    liveness.beat(conn, jobs=1, tick_s=600.0)
    assert liveness.state(conn)["stale_after_ms"] == 600 * 3 * 1000
    # Nine minutes in, three ticks have not yet elapsed, so it is still alive.
    assert liveness.state(conn, now=now_ms() + 9 * 60 * 1000)["alive"] is True


def test_a_fast_tick_still_gets_a_floor(conn, wanted):
    """One slow disk write must not read as a dead daemon."""
    liveness.beat(conn, jobs=1, tick_s=1.0)
    assert liveness.state(conn)["stale_after_ms"] == liveness.MIN_STALE_MS


def test_off_by_profile_is_a_different_answer_from_broken(conn, monkeypatch):
    """Dev runs with the scheduler off on purpose."""
    monkeypatch.setattr(liveness, "_wanted", lambda: False)
    found = liveness.state(conn)
    assert found["alive"] is False and found["by_design"] is True
    assert "off on this instance" in found["detail"]


def test_a_database_older_than_the_pulse_table_is_unknown_not_dead(tmp_path, wanted):
    """Three states, and the third one matters: a missing table is a fact about the database, not about the daemon."""
    raw = sqlite3.connect(tmp_path / "old.db")
    raw.row_factory = sqlite3.Row
    try:
        found = liveness.state(raw)
    finally:
        raw.close()
    assert found["alive"] is None
    assert "pulse table" in found["detail"]


def test_the_schedule_payload_carries_the_verdict(conn, wanted):
    liveness.beat(conn, jobs=4, tick_s=30.0)
    payload = reads.schedule_dict(conn)
    assert payload["scheduler"]["alive"] is True


def test_every_job_row_says_whether_it_will_actually_fire(conn, monkeypatch):
    """The per-row half."""
    monkeypatch.setattr(liveness, "_wanted", lambda: True)
    payload = reads.schedule_dict(conn)  # no pulse at all
    assert payload["jobs"], "no jobs loaded — this pin would be vacuous"
    assert all(j["will_fire"] is False for j in payload["jobs"])
    assert any(j["enabled"] for j in payload["jobs"]), 'every job is disabled'


def test_a_restart_brings_its_own_start_time(conn, wanted, monkeypatch):
    """`started_ms` describes the PROCESS; the row is a singleton that outlives every process that writes it."""
    first_start = now_ms() - 9 * 24 * 60 * 60 * 1000
    monkeypatch.setattr(liveness.os, "getpid", lambda: 4001)
    liveness.beat(conn, jobs=4, tick_s=30.0, started_ms=first_start)
    assert liveness.state(conn)["started_ms"] == first_start

    # The beat writes what it is handed, so the same start handed twice reads the same.
    liveness.beat(conn, jobs=4, tick_s=30.0, started_ms=first_start)
    assert liveness.state(conn)["started_ms"] == first_start

    # A restart: new pid, new start. The daemon passes its own, and it must win.
    fresh_start = now_ms()
    monkeypatch.setattr(liveness.os, "getpid", lambda: 4002)
    liveness.beat(conn, jobs=4, tick_s=30.0, started_ms=fresh_start)
    found = liveness.state(conn)
    assert found["pid"] == 4002
    assert found["started_ms"] == fresh_start, "the pulse kept a previous process's start time"


def test_the_same_pid_with_a_new_start_reports_the_new_start(conn, wanted, monkeypatch):
    """IN A CONTAINER THE CLOCK IS ALWAYS PID 1, so "same pid means same process" — which was true enough on a Mac."""
    monkeypatch.setattr(liveness.os, "getpid", lambda: 1)
    first_start = now_ms() - 9 * 24 * 60 * 60 * 1000
    liveness.beat(conn, jobs=4, tick_s=30.0, started_ms=first_start)
    assert liveness.state(conn)["started_ms"] == first_start

    restarted = now_ms()
    liveness.beat(conn, jobs=4, tick_s=30.0, started_ms=restarted)
    found = liveness.state(conn)
    assert found["pid"] == 1
    assert found["started_ms"] == restarted, "the restarted clock kept its predecessor's start because both were pid 1"


def test_uptime_is_derived_where_the_verdict_is(conn, wanted, monkeypatch):
    """Not in the screen."""
    monkeypatch.setattr(liveness.os, "getpid", lambda: 4003)
    liveness.beat(conn, jobs=4, tick_s=30.0, started_ms=now_ms() - 3_600_000)
    found = liveness.state(conn)
    assert found["uptime_ms"] is not None
    assert 3_500_000 < found["uptime_ms"] < 3_700_000


def test_a_start_later_than_the_beat_reads_as_no_uptime_not_negative(conn, wanted):
    """Clock changes happen."""
    liveness.beat(conn, jobs=4, tick_s=30.0, started_ms=now_ms() + 60_000)
    assert liveness.state(conn)["uptime_ms"] == 0


def test_a_scheduler_that_never_beat_has_no_uptime_to_report(conn, wanted):
    """Absent, not zero. Zero uptime says "it just started"; this instance has no daemon."""
    found = liveness.state(conn)
    assert found["started_ms"] is None and found["uptime_ms"] is None


def test_the_daemon_pulses_before_it_works_not_after(conn, wanted):
    """Written at the TOP of the loop."""
    import asyncio

    from core.jobs.scheduler.daemon import Daemon

    class Hang(Exception):
        pass

    async def explode(*_a, **_k):
        raise Hang()

    import core.jobs.scheduler.daemon as daemon_mod

    original = daemon_mod.tick
    daemon_mod.tick = explode
    try:
        asyncio.run(Daemon(conn, tick_s=0.01, log=lambda _m: None, loop=SCHEDULER_LOOP).serve(max_ticks=1))
    finally:
        daemon_mod.tick = original

    # Every tick raised, so nothing after the work could have written this.
    assert liveness.state(conn)["alive"] is True
    assert liveness.state(conn)["pid"], "the pulse carries no pid to diagnose with"
