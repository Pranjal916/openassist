"""The clock exits when its loop has not come round for longer than the longest occurrence may take, and not for a job that is running."""

from __future__ import annotations

import asyncio

import pytest

from core.cli import childprocs
from core.jobs.scheduler import daemon, liveness, queue, selfwatch
from core.jobs.scheduler.job import HANDLER_JOB_CAPABILITY_TTL_S, Job
from core.jobs.scheduler.selfwatch import ClockWedgedError, check_beat, wedged_after_s
from core.types import Caps
from core.agent.loop.bootstrap import SCHEDULER_LOOP

START = 1_000_000_000_000


def beaten_at(db, ms: int) -> None:
    db.execute("UPDATE scheduler_pulse SET beat_ms = ? WHERE id = 1", (ms,))
    db.commit()


def job(*, attempts: int = 1, wall_clock_s: float | None = None, handler: str = "") -> Job:
    caps = Caps() if wall_clock_s is None else Caps(max_wall_clock_s=wall_clock_s)
    return Job(name="nightly", task="do the thing", every="day", at="07:00", tz="UTC", box="console", max_attempts=attempts, caps=caps, handler=handler)


def test_the_threshold_is_the_budget_of_the_longest_occurrence_any_job_may_take():
    assert wedged_after_s([job(attempts=3, wall_clock_s=1800)]) == 3 * 1800 + queue.BUDGET_SLACK_S
    assert wedged_after_s([job(attempts=2, wall_clock_s=1800), job(attempts=3, wall_clock_s=1800)]) == 3 * 1800 + queue.BUDGET_SLACK_S
    assert wedged_after_s([job(attempts=3, wall_clock_s=1800), job(attempts=2, wall_clock_s=1800)]) == 3 * 1800 + queue.BUDGET_SLACK_S


def test_a_schedule_of_short_jobs_does_not_shorten_it_below_one_handler_run():
    assert wedged_after_s([]) == wedged_after_s([job(wall_clock_s=60)]) == queue.budget_s(HANDLER_JOB_CAPABILITY_TTL_S, 1)


def test_a_handler_run_is_assumed_to_take_up_to_the_ceiling_and_the_threshold_is_above_that():
    """A handler has no wall clock its caps enforce and its work is called with no timeout of its own."""
    ttl = HANDLER_JOB_CAPABILITY_TTL_S
    assert wedged_after_s([]) >= ttl + queue.BUDGET_SLACK_S
    assert wedged_after_s([job(handler="curate", wall_clock_s=60)]) >= ttl + queue.BUDGET_SLACK_S
    assert wedged_after_s([job(handler="curate", wall_clock_s=60, attempts=3)]) == 3 * ttl + queue.BUDGET_SLACK_S
    assert wedged_after_s([job(handler="curate", wall_clock_s=ttl * 2)]) == ttl * 2 + queue.BUDGET_SLACK_S, "a cap above the capability still counts"


def test_it_is_the_budget_the_queue_already_calls_stale_by_construction():
    longest = job(attempts=3, wall_clock_s=900)
    assert wedged_after_s([longest]) == queue.budget_s(longest.to_caps().max_wall_clock_s, longest.max_attempts)


def test_a_clock_the_watchdog_ends_has_been_up_long_enough_to_start_the_supervisors_count_again():
    """The supervisor gives a child five respawns and counts them again once one has stayed up `HEALTHY_AFTER_S`."""
    assert wedged_after_s([]) > childprocs.HEALTHY_AFTER_S


def test_a_loop_that_beat_a_minute_ago_is_well_and_so_is_one_in_the_middle_of_a_job_attempted_three_times(db):
    liveness.beat(db, jobs=1, tick_s=20, started_ms=START)
    beaten_at(db, START)
    allowed = wedged_after_s([job(attempts=3, wall_clock_s=1800)])
    check_beat(db, now=START + 60_000, since_ms=START, after_s=allowed)
    check_beat(db, now=START + int((allowed - 1) * 1000), since_ms=START, after_s=allowed)


def test_the_same_silence_is_wedged_for_a_schedule_whose_longest_job_takes_one_attempt(db):
    liveness.beat(db, jobs=1, tick_s=20, started_ms=START)
    beaten_at(db, START)
    now = START + int(wedged_after_s([job(attempts=3, wall_clock_s=1800)]) * 1000) - 1000
    check_beat(db, now=now, since_ms=START, after_s=wedged_after_s([job(attempts=3, wall_clock_s=1800)]))
    with pytest.raises(ClockWedgedError):
        check_beat(db, now=now, since_ms=START, after_s=wedged_after_s([job(attempts=1)]))


def test_a_loop_that_has_not_come_round_for_longer_than_that_is_wedged(db):
    liveness.beat(db, jobs=1, tick_s=20, started_ms=START)
    beaten_at(db, START)
    with pytest.raises(ClockWedgedError):
        check_beat(db, now=START + 2_000_000, since_ms=START, after_s=1_000.0)


def test_the_last_process_pulse_does_not_condemn_a_process_that_has_only_just_started(db):
    liveness.beat(db, jobs=1, tick_s=20, started_ms=START)
    beaten_at(db, START)                                                    # the console was down for a day
    now = START + 86_400_000
    check_beat(db, now=now, since_ms=now - 5_000, after_s=wedged_after_s([]))


def test_a_clock_that_never_beat_is_wedged_once_the_threshold_has_passed_since_it_started(db):
    allowed = wedged_after_s([])
    check_beat(db, now=START + 60_000, since_ms=START, after_s=allowed)
    with pytest.raises(ClockWedgedError):
        check_beat(db, now=START + int(allowed * 1000) + 1000, since_ms=START, after_s=allowed)


def test_recovery_beats_before_each_row_and_not_inside_one_so_a_row_that_hangs_leaves_the_beat_to_go_stale(db, monkeypatch):
    """What it proves: recovery writes its beat before a row and none from inside it."""
    inside: list[int | None] = []

    async def hangs(conn, row, say, *, loop=None):
        inside.append(liveness.last_beat(conn))
        return daemon.JobResult(row["job"], row["scheduled_for"], "failed")

    monkeypatch.setattr(daemon, "_recover_row", hangs)
    db.execute("UPDATE job_runs SET status = 'running' WHERE id = ?", (queue.claim(db, "slow", 1),))
    db.commit()

    asyncio.run(daemon.recover(db, pulse=lambda: liveness.beat(db, jobs=1, tick_s=20, started_ms=START), loop=SCHEDULER_LOOP))

    (beat,) = inside
    assert beat is not None and liveness.last_beat(db) == beat, "a beat came from inside the row"
    allowed = wedged_after_s([])
    check_beat(db, now=beat + int((allowed - 1) * 1000), since_ms=0, after_s=allowed)
    with pytest.raises(ClockWedgedError):
        check_beat(db, now=beat + int((allowed + 1) * 1000), since_ms=0, after_s=allowed)


def test_start_hands_the_check_to_the_shared_watchdog_under_the_clocks_name(monkeypatch):
    started = []
    monkeypatch.setattr(selfwatch.watchdog, "start", lambda name, check: started.append((name, check)))
    selfwatch.start()
    assert [name for name, _ in started] == ["scheduler"] and callable(started[0][1])


def test_the_check_it_hands_over_reads_the_clocks_own_database(db_conn, monkeypatch):
    seen = []
    monkeypatch.setattr(selfwatch.watchdog, "start", lambda name, check: seen.append(check))
    selfwatch.start()
    liveness.beat(db_conn, jobs=1, tick_s=20, started_ms=1)
    seen[0]()                                                               # beaten just now: no raise
    beaten_at(db_conn, 1)
    seen[0]()                                                               # a pulse from before this process is the last one's


def _started_clock(db_conn, monkeypatch, loads):
    """`selfwatch.start()` with the shared watchdog replaced by a list, a clock the test sets, and `loads[0]` as the schedule read; returns (check, clock)."""
    seen, clock = [], [START]
    monkeypatch.setattr(selfwatch.watchdog, "start", lambda name, check: seen.append(check))
    monkeypatch.setattr(selfwatch, "load_jobs", lambda: loads[0]())
    monkeypatch.setattr(selfwatch, "now_ms", lambda: clock[0])
    selfwatch.start()
    liveness.beat(db_conn, jobs=1, tick_s=20, started_ms=START)
    beaten_at(db_conn, START)
    return seen[0], clock


def test_the_check_reads_the_schedule_each_time_so_a_task_added_since_start_counts(db_conn, monkeypatch):
    """The owner can write a task with three attempts while the clock runs; the threshold it sets is read at the check, not at boot."""
    loads = [lambda: [job(attempts=1)]]
    check, clock = _started_clock(db_conn, monkeypatch, loads)
    clock[0] = START + int((wedged_after_s([job(attempts=1)]) + 60) * 1000)

    with pytest.raises(ClockWedgedError):
        check()
    loads[0] = lambda: [job(attempts=3, wall_clock_s=1800)]
    check()


def test_a_schedule_that_cannot_be_read_keeps_the_last_threshold_and_does_not_end_the_clock(db_conn, monkeypatch):
    loads = [lambda: [job(attempts=3, wall_clock_s=1800)]]
    check, clock = _started_clock(db_conn, monkeypatch, loads)
    clock[0] = START + int((wedged_after_s([job(attempts=3, wall_clock_s=1800)]) - 60) * 1000)
    check()                                                                 # read once: the three-attempt threshold stands

    def unreadable():
        raise ValueError("the schedule is not valid JSON")

    loads[0] = unreadable
    check()                                                                 # a bad file is the tick's to say, and the last threshold still holds
