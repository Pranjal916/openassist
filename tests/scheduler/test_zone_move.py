"""A task on the owner's zone when the zone moves."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from core.jobs.scheduler import schedule as schedule_mod
from core.jobs.scheduler.job import Job
from core.settings import tz as tz_mod

JOB = {"name": "brief", "task": "the morning brief", "every": "day", "at": "07:00", "tz": tz_mod.OWNER, "box": "console"}


def ms(*parts: int) -> int:
    return int(datetime(*parts, tzinfo=UTC).timestamp() * 1000)


@pytest.fixture()
def zone(monkeypatch):
    def move(name: str) -> None:
        monkeypatch.setattr(tz_mod, "owner_zone", lambda: tz_mod.ZoneInfo(name))
        monkeypatch.setattr(tz_mod.job_mod, "owner_zone", lambda: tz_mod.ZoneInfo(name))
    return move


def walk(job: Job, ran: int, now: int) -> tuple[bool, int]:
    """Whether the slot due now is taken already, and the next slot that is not, after a run at `ran`."""
    due = schedule_mod.previous_due(job, now)
    assert due is not None
    after = now
    while True:
        nxt = schedule_mod.next_after(job, after)
        assert nxt is not None
        if not schedule_mod.ran_already(job, nxt, ran):
            return schedule_mod.ran_already(job, due, ran), nxt
        after = nxt


def test_moving_east_does_not_run_the_morning_twice(zone):
    job = Job.from_dict(JOB)
    zone("America/Los_Angeles")
    ran = ms(2026, 11, 16, 15, 0)                     # 07:00 in Los Angeles
    zone("America/Denver")                            # at 07:30 Los Angeles, 08:30 Denver
    taken, nxt = walk(job, ran, ms(2026, 11, 16, 15, 30))
    assert taken, "07:00 Denver is this morning's run again"
    assert nxt == ms(2026, 11, 17, 14, 0)             # tomorrow 07:00 Denver


def test_moving_west_does_not_run_it_again_later_the_same_day(zone):
    job = Job.from_dict(JOB)
    zone("America/Denver")
    ran = ms(2026, 11, 16, 14, 0)                     # 07:00 in Denver
    zone("America/Los_Angeles")                       # at 06:30 Los Angeles: 07:00 LA is still ahead today
    now = ms(2026, 11, 16, 15, 5)                     # 07:05 Los Angeles, the slot the move made is due
    assert schedule_mod.previous_due(job, now) == ms(2026, 11, 16, 15, 0)
    assert schedule_mod.ran_already(job, ms(2026, 11, 16, 15, 0), ran)
    taken, nxt = walk(job, ran, now)
    assert taken and nxt == ms(2026, 11, 17, 15, 0)   # tomorrow 07:00 Los Angeles


def test_a_move_across_midnight_delays_the_next_run_by_at_most_a_day(zone):
    job = Job.from_dict(JOB)
    zone("America/Los_Angeles")
    ran = ms(2026, 11, 16, 15, 0)                     # 07:00 Nov 16 Los Angeles = 00:00 Nov 17 Tokyo
    zone("Asia/Tokyo")
    taken, nxt = walk(job, ran, ms(2026, 11, 16, 16, 0))
    assert taken
    assert nxt == ms(2026, 11, 17, 22, 0)             # 07:00 Nov 18 Tokyo: Nov 17 on Tokyo's calendar already had its run
    assert nxt - ran <= 2 * 86_400_000
    zone("Asia/Tokyo")
    ran = ms(2026, 11, 15, 22, 0)                     # and back: 07:00 Nov 16 Tokyo
    zone("America/Los_Angeles")
    taken, nxt = walk(job, ran, ms(2026, 11, 15, 23, 0))
    assert taken and nxt == ms(2026, 11, 16, 15, 0)  # 07:00 Nov 16 Los Angeles, the same day


def test_an_ordinary_day_and_a_one_off_are_untouched(zone):
    zone("America/Los_Angeles")
    job = Job.from_dict(JOB)
    assert not schedule_mod.ran_already(job, ms(2026, 11, 17, 15, 0), ms(2026, 11, 16, 15, 0))
    assert not schedule_mod.ran_already(job, ms(2026, 11, 16, 15, 0), None)
    once = Job.from_dict({**JOB, "every": "once", "on": "2026-11-20"})
    assert not schedule_mod.ran_already(once, ms(2026, 11, 20, 15, 0), ms(2026, 11, 20, 14, 0))


def test_the_tick_skips_the_slot_a_zone_move_made(zone, tmp_path, monkeypatch):
    """End to end through the clock: run at 07:00 Los Angeles, move to Denver, tick at 07:30 Los Angeles: nothing runs."""
    import asyncio

    from core.jobs.scheduler import daemon
    from core.security import jobledger
    from tests.doubles import fresh_db

    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path))
    monkeypatch.setattr(jobledger.datadir, "policy_dir", lambda: tmp_path)
    conn = fresh_db(tmp_path / "t.db")
    zone("America/Los_Angeles")
    job = Job.from_dict(JOB)
    ran: list[int] = []

    async def fake_run(conn, job, scheduled_for, **_kw):
        ran.append(scheduled_for)
        return daemon.JobResult(job.name, scheduled_for, "ok")

    monkeypatch.setattr(daemon, "run_job", fake_run)
    asyncio.run(daemon.tick(conn, [job], now=ms(2026, 11, 16, 15, 1), last_beat_ms=ms(2026, 11, 16, 15, 0), loop=None))
    assert ran == [ms(2026, 11, 16, 15, 0)]
    zone("America/Denver")
    asyncio.run(daemon.tick(conn, [job], now=ms(2026, 11, 16, 15, 30), last_beat_ms=ms(2026, 11, 16, 15, 29), loop=None))
    assert ran == [ms(2026, 11, 16, 15, 0)], "the move must not run this morning again"
    asyncio.run(daemon.tick(conn, [job], now=ms(2026, 11, 17, 14, 1), last_beat_ms=ms(2026, 11, 17, 14, 0), loop=None))
    assert ran[-1] == ms(2026, 11, 17, 14, 0)
