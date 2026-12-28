"""The clock, the queue, and the two things that actually go wrong with a personal scheduler."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from core.jobs.scheduler import queue as queue_mod
from core.jobs.scheduler.daemon import run_job
from core.jobs.scheduler.schedule import (
    InvalidJob,
    Job,
    load_jobs,
    next_after,
    occurrences_due,
    previous_due,
)
from core.agent.loop.bootstrap import SCHEDULER_LOOP

LA = "America/Los_Angeles"


@pytest.fixture(autouse=True)
def _a_clock_is_watching(monkeypatch):
    """A press is refused where nothing would sweep the row, which is right and is its own test."""
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")


def at(iso: str, tz: str = LA) -> int:
    """A wall-clock moment in a named zone, as epoch ms."""
    return int(datetime.fromisoformat(iso).replace(tzinfo=ZoneInfo(tz)).timestamp() * 1000)


def daily(**kwargs) -> Job:
    base = dict(name="briefing", task="brief me", every="day", at="07:00", tz=LA)
    return Job(box="console", **{**base, **kwargs})


@pytest.mark.parametrize("fire,when,now,expected", [
    (next_after, "07:00", "2026-08-06T09:00", "2026-08-07 07:00"),
    (previous_due, "07:00", "2026-08-06T09:00", "2026-08-06 07:00"),
    (previous_due, "07:00", "2026-08-06T06:59", "2026-08-05 07:00"),
    (next_after, "07:00", "2026-03-07T09:00", "2026-03-08 07:00"),     # US DST begins: still 07:00, in PDT
    (previous_due, "01:30", "2026-11-01T12:00", "2026-11-01 01:30"),   # US DST ends: the first (PDT) 01:30, once
])
def test_an_occurrence_is_the_jobs_wall_clock_time_across_days_and_dst(fire, when, now, expected):
    fired = datetime.fromtimestamp(fire(daily(at=when), at(now)) / 1000, tz=ZoneInfo(LA))
    assert fired.strftime("%Y-%m-%d %H:%M") == expected
    if expected.startswith(("2026-03-08", "2026-11-01")):
        assert fired.utcoffset().total_seconds() == -7 * 3600


def test_weekly_lands_on_its_weekday():
    job = Job(box="console", name="weekly", task="x", every="week", on="sun", at="03:00", tz=LA)
    nxt = next_after(job, at("2026-08-06T09:00"))  # a Thursday
    fired = datetime.fromtimestamp(nxt / 1000, tz=ZoneInfo(LA))
    assert fired.strftime("%a %Y-%m-%d %H:%M") == "Sun 2026-08-09 03:00"


@pytest.mark.parametrize("tz,expect_hour", [(LA, 7), ("Asia/Tokyo", 7), ("UTC", 7)])
def test_the_job_fires_at_its_own_local_time_not_the_hosts(tz, expect_hour):
    """The reason `tz` is required rather than inherited."""
    job = daily(tz=tz)
    nxt = next_after(job, at("2026-08-06T23:30", tz))
    assert datetime.fromtimestamp(nxt / 1000, tz=ZoneInfo(tz)).hour == expect_hour


def test_inside_the_grace_period_it_catches_up():
    job = daily(catch_up_grace_min=180)
    due = occurrences_due([job], at("2026-08-06T08:30"))[0]
    assert due.within_grace
    assert 89 < due.late_min < 91


def test_past_the_grace_period_it_is_a_recorded_skip_not_a_burst():
    """One skip with a reason, never four briefings when the lid opens."""
    job = daily(catch_up_grace_min=120)
    due = occurrences_due([job], at("2026-08-06T17:00"))[0]
    assert not due.within_grace
    assert "the scheduler was awake through it" in due.skip_reason
    assert "asleep" not in due.skip_reason
    # And only ONE occurrence is offered, however long the machine was off.
    assert len(occurrences_due([job], at("2026-08-20T17:00"))) == 1


def test_disabled_jobs_are_never_due():
    assert occurrences_due([daily(enabled=False)], at("2026-08-06T09:00")) == []


def test_a_catch_up_morning_runs_the_jobs_in_the_order_they_were_due(tmp_path):
    """The daemon runs this list in sequence, so its order IS the run order."""
    jobs = load_jobs()
    moment = at("2026-08-18T08:30")
    due = occurrences_due(jobs, moment)
    order = [d.job.name for d in due]

    # More than one job is genuinely due, or this test is asserting nothing.
    assert len(order) >= 2, f"only {order} were due — the fixture stopped exercising it"

    times = [d.scheduled_for for d in due]
    assert times == sorted(times), "occurrences came back out of due order"

    # The curation pass (03:00) fires before the topics (03:40) and ideas (03:50) passes on the same morning, though the file
    # lists them in no such order.
    assert order.index("curate") < order.index("topics") < order.index("ideas")


@pytest.mark.parametrize("job,refusal", [
    ({"at": "07:00"}, "tz"),
    ({"tz": LA}, r"x: `box` is required"),                      # refused, never defaulted
    ({"tz": LA, "box": "vault"}, "x: unknown box 'vault'"),
])
def test_a_job_missing_its_timezone_or_box_is_refused_at_load(tmp_path, job, refusal):
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps({"jobs": [{"name": "x", "task": "y", **job}]}))
    with pytest.raises(InvalidJob, match=refusal):
        load_jobs(path)


def test_bad_definitions_fail_at_load_not_at_fire_time(tmp_path):
    cases = [
        ({"name": "x", "task": "y", "tz": LA, "box": "console", "at": "25:00"}, "at"),
        ({"name": "x", "task": "y", "tz": LA, "box": "console", "every": "fortnight"}, "every"),
        ({"name": "x", "task": "y", "tz": "Mars/Olympus", "box": "console"}, "timezone"),
        ({"name": "x", "task": "y", "tz": LA, "box": "console", "every": "week", "on": "xxx"}, "on"),
        ({"name": "x", "task": "y", "tz": LA, "box": "console", "handler": "nope"}, "handler"),
        # The attempt budget is spent by the daemon, so garbage in it is no longer inert:
        # `0` reads as "never run this" and would silently be run once anyway.
        ({"name": "x", "task": "y", "tz": LA, "box": "console", "max_attempts": 0}, "max_attempts"),
        ({"name": "x", "task": "y", "tz": LA, "box": "console", "max_attempts": "lots"}, "max_attempts"),
    ]
    for entry, expected in cases:
        path = tmp_path / "schedule.json"
        path.write_text(json.dumps({"jobs": [entry]}))
        with pytest.raises(InvalidJob, match=expected):
            load_jobs(path)


def test_duplicate_job_names_are_refused(tmp_path):
    """The queue is keyed on (job, occurrence)."""
    path = tmp_path / "schedule.json"
    entry = {"name": "same", "task": "y", "tz": LA, "box": "console"}
    path.write_text(json.dumps({"jobs": [entry, entry]}))
    with pytest.raises(InvalidJob, match="duplicate"):
        load_jobs(path)


def test_the_shipped_schedule_is_valid():
    """The file in config/ has to load — a broken default schedule is a scheduler that does nothing and says nothing."""
    jobs = load_jobs("config/schedule.json")
    assert any(job.name == "curate" for job in jobs)
    for job in jobs:
        assert job.tz and job.zone is not None


def test_a_skip_is_a_row_with_a_reason(db):
    queue_mod.record_skip(db, "briefing", 1_700_000_000_000, "the machine was asleep")
    state = queue_mod.state_of(db, "briefing", 1_700_000_000_000)
    assert state["status"] == "skipped"
    assert "asleep" in state["reason"]
    # And it blocks a later claim, so a wake-up does not re-fire what was already skipped.
    assert queue_mod.claim(db, "briefing", 1_700_000_000_000) is None


def test_finish_records_the_trace_it_became(db):
    job_run = queue_mod.claim(db, "briefing", 5)
    queue_mod.finish(db, job_run, "ok", trace_id="trace-xyz")
    assert queue_mod.last_outcome(db, "briefing")["trace_id"] == "trace-xyz"


@pytest.mark.parametrize("limit", [0, -1, -5])
def test_recent_with_a_non_positive_limit_returns_one_row_not_the_whole_queue(db, limit):
    """`--limit` is a hand-typed CLI argument (`openassist schedule status`)."""
    for at_ms in (1, 2, 3, 4, 5):
        queue_mod.claim(db, "briefing", at_ms)
    rows = queue_mod.recent(db, limit=limit)
    assert len(rows) == 1
    assert rows[0]["scheduled_for"] == 5
    assert len(queue_mod.recent(db, limit=2)) == 2


def test_retry_respects_max_attempts(db):
    """The queue's half of the attempt budget, called directly."""
    job_run = queue_mod.claim(db, "flaky", 7)
    queue_mod.finish(db, job_run, "failed", reason="boom")
    assert queue_mod.retry(db, job_run, max_attempts=2) is True
    queue_mod.finish(db, job_run, "failed", reason="boom again")
    assert queue_mod.retry(db, job_run, max_attempts=2) is False


# Driven through `daemon.run_job`, never through `queue.retry`.


class _Outcome:
    """What `execute_task` hands back, in as much of its shape as the scheduler reads."""

    def __init__(self, status="ok", trace_id="trace-1", events=1, output="done"):
        self.status, self.trace_id, self.events, self.output = status, trace_id, events, output

    @property
    def ok(self):
        return self.status == "ok"


def _pipeline(monkeypatch, *steps):
    """Install a run pipeline that walks `steps`, and count the attempts it was entered for."""
    attempts: list = []

    async def fake(conn, request, **kwargs):
        attempts.append(request)
        step = steps[min(len(attempts) - 1, len(steps) - 1)]
        if isinstance(step, BaseException):
            raise step
        return step

    monkeypatch.setattr("core.agent.loop.run.execute_task", fake)
    return attempts


def test_a_failing_job_is_attempted_max_attempts_times_then_finishes_failed(db, monkeypatch):
    """The defect: the budget was parsed, validated, stored — and never spent."""
    attempts = _pipeline(monkeypatch, RuntimeError("ollama refused the connection"))
    job_run = queue_mod.claim(db, "flaky", 1)
    result = asyncio.run(run_job(db, daily(name="flaky", max_attempts=3), 1,
                                 job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert len(attempts) == 3, f'max_attempts=3 but the run pipeline was entered {len(attempts)} time(s)'
    state = queue_mod.state_of(db, "flaky", 1)
    assert result.status == "failed"
    assert state["status"] == "failed", "an occurrence out of attempts must end terminal"
    assert state["attempt"] == 3, f"the durable counter in job_runs.attempt reads {state['attempt']} after three tries"
    assert "ollama refused the connection" in state["reason"]


def test_a_job_with_one_attempt_is_tried_exactly_once(db, monkeypatch):
    """The default, and what every job in the shipped schedule asks for."""
    attempts = _pipeline(monkeypatch, RuntimeError("boom"))
    job_run = queue_mod.claim(db, "once", 1)
    result = asyncio.run(run_job(db, daily(name="once", max_attempts=1), 1,
                                 job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert len(attempts) == 1, f'max_attempts=1 but the job was attempted {len(attempts)} time(s)'
    assert result.status == "failed"
    assert queue_mod.state_of(db, "once", 1)["attempt"] == 1


def test_the_retry_stops_as_soon_as_an_attempt_succeeds(db, monkeypatch):
    """The budget is a ceiling, not a quota to be used up."""
    attempts = _pipeline(monkeypatch,
                         RuntimeError("the local model server was still coming up"),
                         _Outcome(status="ok", trace_id="trace-second"))
    job_run = queue_mod.claim(db, "flaky", 1)
    result = asyncio.run(run_job(db, daily(name="flaky", max_attempts=3), 1,
                                 job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert len(attempts) == 2, f"a job that succeeded on its second try ran {len(attempts)}"
    assert result.status == "ok"
    state = queue_mod.state_of(db, "flaky", 1)
    assert state["status"] == "ok"
    assert state["attempt"] == 2          # and the row says what it cost to get there
    assert state["trace_id"] == "trace-second"


def test_a_stopped_occurrence_ends_cancelled_and_is_not_run_again(db, monkeypatch):
    """The owner stopped it: that is a decision, not a fault, so it is neither `failed` nor offered a second attempt."""
    attempts = _pipeline(monkeypatch, _Outcome(status="cancelled", output="The"))
    job_run = queue_mod.claim(db, "stopped", 1)
    result = asyncio.run(run_job(db, daily(name="stopped", max_attempts=3), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))
    assert len(attempts) == 1 and result.status == "cancelled"
    state = queue_mod.state_of(db, "stopped", 1)
    assert state["status"] == "cancelled"
    # A STOP AFTER THE FIRST STREAMED WORD LEAVES THAT WORD AS THE RUN'S OUTPUT, and it was stored as the reason ("The"): a stop says a sentence.
    assert state["reason"] == "Stopped before it finished." and result.reason == state["reason"]


def test_an_occurrence_whose_room_died_is_failed_with_the_rooms_sentence_and_not_run_again(db, monkeypatch):
    """`abandoned` is the room's process gone under a job that was part-way through: run from the top."""
    attempts = _pipeline(monkeypatch, _Outcome(status="abandoned", output="The process running this turn is gone."), _Outcome(status="ok"))
    job_run = queue_mod.claim(db, "died", 1)
    result = asyncio.run(run_job(db, daily(name="died", max_attempts=3), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))
    assert len(attempts) == 1 and result.status == "failed"
    state = queue_mod.state_of(db, "died", 1)
    assert state["status"] == "failed" and state["reason"] == "The process running this turn is gone."


@pytest.mark.parametrize("status", ["needs_approval", "refused"])
def test_a_paused_or_refused_occurrence_is_never_retried(db, monkeypatch, status):
    """The bound on the retry, and why it is a status allowlist rather than "anything not ok"."""
    attempts = _pipeline(monkeypatch, _Outcome(status=status, output=f"{status} here"))
    job_run = queue_mod.claim(db, status, 1)
    asyncio.run(run_job(db, daily(name=status, max_attempts=3), 1, job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert len(attempts) == 1, f'a {status!r} occurrence was attempted {len(attempts)} times'
    assert queue_mod.state_of(db, status, 1)["attempt"] == 1


def test_a_builtin_that_reports_failure_is_retried_too(db, monkeypatch):
    """Where the transient faults actually land."""
    from core.jobs.builtin import BuiltinOutcome

    calls: list = []

    def flaky_handler(conn, job, *, job_run_id=None, tapped=False):
        calls.append(job_run_id)
        if len(calls) < 2:
            return BuiltinOutcome("failed", "trace-h1", "the vulnerability feed timed out")
        return BuiltinOutcome("ok", "trace-h2", "12 dependencies checked")

    monkeypatch.setattr("core.jobs.builtin.handler_for", lambda name: flaky_handler)
    job_run = queue_mod.claim(db, "sweep", 1)
    result = asyncio.run(run_job(db, daily(name="sweep", handler="security", max_attempts=2),
                                 1, job_run_id=job_run, loop=SCHEDULER_LOOP))

    assert len(calls) == 2, f'the handler ran {len(calls)} time(s) — a builtin reports its fault as a returned status'
    assert result.status == "ok"
    assert queue_mod.state_of(db, "sweep", 1)["attempt"] == 2


def test_a_job_that_came_due_while_the_scheduler_slept_runs_on_the_first_wake():
    """THE PIN FOR A MISSED RUN."""
    job = Job(box="console", name="curator", task="t", every="day", at="06:30", tz="UTC",
              catch_up_grace_min=720)
    now = at("2030-01-14T23:00", "UTC")                 # 990 min past a 06:30 run
    slept_through = at("2030-01-14T02:00", "UTC")       # last beat, before the occurrence

    due = occurrences_due([job], now, last_beat_ms=slept_through)[0]
    # WELL PAST THE GRACE, and asserted rather than assumed.
    assert due.late_min > job.catch_up_grace_min
    assert due.first_since_wake is True
    assert due.within_grace is True, 'a job that came due while nothing was running was skipped for being late'


def test_a_beat_one_tick_before_the_occurrence_is_not_a_wake():
    """The daemon beats every 20 s, so on an ordinary morning the beat before a 06:05 occurrence is 06:04:50."""
    job = Job(box="console", name="mail", task="t", every="day", at="06:05", tz="UTC",
              catch_up_grace_min=30)
    now = at("2026-09-05T06:05", "UTC") + 12_000            # twelve seconds past due
    one_tick_ago = at("2026-09-05T06:05", "UTC") - 8_000    # the beat before, 20 s earlier
    due = occurrences_due([job], now, last_beat_ms=one_tick_ago)[0]
    assert due.first_since_wake is False, "an ordinary tick boundary was read as a sleep"
    assert due.within_grace is True, "and the job still runs, on the grace"


def test_a_job_missed_while_the_scheduler_was_awake_is_still_skipped():
    """THE BOUNDARY, and the reason this is not simply a wider grace."""
    job = Job(box="console", name="curator", task="t", every="day", at="06:30", tz="UTC",
              catch_up_grace_min=120)
    now = at("2030-01-14T18:00", "UTC")
    beating_all_along = at("2030-01-14T17:59", "UTC")   # alive well after the occurrence

    due = occurrences_due([job], now, last_beat_ms=beating_all_along)[0]
    assert due.first_since_wake is False
    assert due.within_grace is False
    assert "the scheduler was awake through it" in due.skip_reason, (
        "the skip reason still blames sleep for a run missed while the loop was alive")


def test_no_heartbeat_at_all_leaves_the_old_rule_alone():
    """The first tick a database ever sees has no anchor, and absence is not evidence."""
    job = Job(box="console", name="curator", task="t", every="day", at="06:30", tz="UTC",
              catch_up_grace_min=120)
    now = at("2030-01-14T18:00", "UTC")

    due = occurrences_due([job], now, last_beat_ms=None)[0]
    assert due.first_since_wake is False
    assert due.within_grace is False


def test_a_beat_at_the_occurrence_is_not_counted_as_sleep():
    """`<` and not `<=`, and the off-by-one is the whole test."""
    job = Job(box="console", name="curator", task="t", every="day", at="06:30", tz="UTC",
              catch_up_grace_min=120)
    now = at("2030-01-14T18:00", "UTC")
    exactly = at("2030-01-14T06:30", "UTC")

    assert occurrences_due([job], now, last_beat_ms=exactly)[0].first_since_wake is False
    assert occurrences_due([job], now, last_beat_ms=exactly - 1)[0].first_since_wake is True


def test_tick_reads_the_stored_pulse_when_the_caller_names_no_anchor(db, monkeypatch):
    """The default path, and it had no pin until a mutation went looking."""
    from core.jobs.scheduler import daemon as daemon_mod
    from core.jobs.scheduler import liveness as liveness_mod

    job = daily(name="curator", at="06:30", tz="UTC", catch_up_grace_min=120)
    slept_through = at("2030-01-14T02:00", "UTC")
    woke_at = at("2030-01-14T23:00", "UTC")

    liveness_mod.beat(db)
    db.execute("UPDATE scheduler_pulse SET beat_ms = ? WHERE id = 1", (slept_through,))
    db.commit()

    seen: list = []
    monkeypatch.setattr(daemon_mod, "occurrences_due",
                        lambda jobs, moment, **kw: seen.append(kw) or [])
    asyncio.run(daemon_mod.tick(db, [job], now=woke_at, loop=SCHEDULER_LOOP))
    assert seen == [{"last_beat_ms": slept_through}], 'tick did not consult the stored pulse'

    seen.clear()
    asyncio.run(daemon_mod.tick(db, [job], now=woke_at, last_beat_ms=None, loop=SCHEDULER_LOOP))
    assert seen == [{"last_beat_ms": None}], 'an explicit None was not honoured'


def test_run_now_refuses_a_second_start_while_the_first_is_running(db, monkeypatch, tmp_path):
    """The scheduler's half of the one-start rule."""
    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    # Run-now keys its occurrence on the clock; three calls inside one millisecond would
    # collide on that key for a reason that is not the one under test.
    clock = iter(range(1_800_000_000_000, 1_800_000_000_000 + 60_000, 1_000))
    tick = lambda: next(clock)  # noqa: E731 — one clock for the press AND the claim
    monkeypatch.setattr("core.types.now_ms", tick)
    monkeypatch.setattr("core.jobs.scheduler.queue.now_ms", tick)
    first, _ = queue_mod.start_now(db, "curate", tapped=True)
    with pytest.raises(RuntimeError, match="queued now|running now"):
        queue_mod.start_now(db, "curate", tapped=True)
    assert db.execute("SELECT COUNT(*) FROM job_runs WHERE job = 'curate'"
                      ).fetchone()[0] == 1, "the second press claimed a second occurrence"
    queue_mod.finish(db, first, "ok", trace_id="t-1")
    # Finished means startable again — this is a refusal to race, not a lock on the job.
    queue_mod.start_now(db, "curate", tapped=True)
    assert db.execute("SELECT COUNT(*) FROM job_runs WHERE job = 'curate'"
                      ).fetchone()[0] == 2, "a finished job could not be pressed again"


def _cli_run(monkeypatch, job, run_job_fake):
    """Drive `openassist schedule run <job>` with the scheduler's own job list and a
    stubbed runner, returning (code, kwargs the runner saw)."""
    import argparse
    from types import SimpleNamespace

    from core.cli import owner as owner_mod
    from core.jobs.scheduler import daemon as daemon_mod
    from core.jobs.scheduler import schedule as schedule_mod

    # `_cmd_schedule` reads the schedule through `load_jobs()`; the connector gate then
    # runs the real `running_jobs` over that list, which passes a connector-less job.
    monkeypatch.setattr(schedule_mod, "load_jobs", lambda: [job])
    seen: dict = {}

    async def fake_run_job(conn, job_arg, scheduled_for, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(job=job_arg.name, status="ok", reason="")

    # `_cmd_schedule` imports it inside the function body, so the patch lands on the
    # module it is imported from, not on `owner`.
    monkeypatch.setattr(daemon_mod, "run_job", fake_run_job)
    code = owner_mod._cmd_schedule(
        argparse.Namespace(action="run", job=job.name, limit=10))
    return code, seen


def test_an_empty_schedule_list_names_the_file_the_code_read(db_conn, monkeypatch, capsys):
    """With no override the schedule is the shipped one, resolved against the code; the sentence must name that path."""
    import argparse

    from core import datadir
    from core.cli import owner as owner_mod
    from core.jobs.scheduler import schedule as schedule_mod

    monkeypatch.setattr(schedule_mod, "load_jobs", lambda: [])
    monkeypatch.delenv("OPENASSIST_SCHEDULE_PATH", raising=False)
    owner_mod._cmd_schedule(argparse.Namespace(action="list", job=None, limit=10))
    shipped = datadir.shipped_root() / "config" / "schedule.json"
    assert capsys.readouterr().out == f"no jobs defined in {shipped}\n"

    monkeypatch.setenv("OPENASSIST_SCHEDULE_PATH", "/elsewhere/jobs.json")
    owner_mod._cmd_schedule(argparse.Namespace(action="list", job=None, limit=10))
    assert capsys.readouterr().out == "no jobs defined in /elsewhere/jobs.json\n"


def test_the_cli_run_is_a_tap_not_a_card(db_conn, monkeypatch, capsys):
    """`openassist schedule run` is a human pressing Run now: the occurrence runs with `tapped=True`."""
    code, seen = _cli_run(monkeypatch, daily(manual_approve=True), None)
    assert code == 0
    assert seen.get("tapped") is True, 'the CLI ran a manual_approve job untapped'


@pytest.mark.parametrize("typed_by_run", ["trace-room", ""])
def test_a_cli_run_typed_by_a_runs_own_shell_is_not_a_tap(db_conn, monkeypatch, capsys,
                                                          typed_by_run):
    """The room's `bash` sets `RUN_SHELL_ENV` on every command it runs."""
    from core.runtime import RUN_SHELL_ENV

    if typed_by_run:
        monkeypatch.setenv(RUN_SHELL_ENV, typed_by_run)
    else:
        monkeypatch.delenv(RUN_SHELL_ENV, raising=False)
    _, seen = _cli_run(monkeypatch, daily(manual_approve=True), None)
    err = capsys.readouterr().err
    assert seen.get("tapped") is (not typed_by_run), f'typed_by_run={typed_by_run!r}'
    assert (typed_by_run in err) if typed_by_run else ("not a tap" not in err), err


def test_the_cli_run_refuses_a_second_start_while_the_first_is_live(db_conn, monkeypatch, capsys):
    """The CLI gets the same one-at-a-time the Run-now button gets."""
    code, _ = _cli_run(monkeypatch, daily(), None)
    assert code == 0
    # The stubbed runner never finished the occurrence, so the row is still live.
    code, _ = _cli_run(monkeypatch, daily(), None)
    assert code == 2, "the second CLI start raced the live occurrence instead of refusing it"
    assert "refused" in capsys.readouterr().err
    assert db_conn.execute("SELECT COUNT(*) FROM job_runs WHERE job = 'briefing'"
                           ).fetchone()[0] == 1, "the refused press claimed a second occurrence"


def test_a_resumed_run_closes_the_occurrence_it_paused(db):
    """A job that pauses at 03:00 on an irreversible action has its occurrence finished `needs_approval` by the
    daemon, correctly."""
    job_run = queue_mod.claim(db, "briefing", 5)
    queue_mod.attach_trace(db, job_run, "trace-paused")
    queue_mod.finish(db, job_run, "needs_approval", reason="approve the send")
    # Paused again: the row is still true and stays.
    assert queue_mod.finish_resumed(db, "trace-paused", "needs_approval", False, "again") is False
    assert queue_mod.last_outcome(db, "briefing")["status"] == "needs_approval"
    # Resumed to completion: the occurrence is done, with the run's own words.
    assert queue_mod.finish_resumed(db, "trace-paused", "ok", True, "sent it") is True
    last = queue_mod.last_outcome(db, "briefing")
    assert last["status"] == "ok" and last["reason"] == "sent it"
    # Only a paused row is touched — a finished one is not rewritten by a late resume.
    assert queue_mod.finish_resumed(db, "trace-paused", "ok", True, "twice") is False
    # A refusal on resume is a failed occurrence, never a silent ok.
    other = queue_mod.claim(db, "briefing", 6)
    queue_mod.attach_trace(db, other, "trace-refused")
    queue_mod.finish(db, other, "needs_approval")
    assert queue_mod.finish_resumed(db, "trace-refused", "refused", False, None) is True
    assert queue_mod.state_of(db, "briefing", 6)["status"] == "failed"


def test_an_occurrence_learns_what_its_run_cost(db):
    """Joined from the ledger at read time — `job_runs` carries no cost column on purpose."""
    from core.views.reads import occurrence_cost

    a = queue_mod.claim(db, "briefing", 7)
    queue_mod.attach_trace(db, a, "trace-cost")
    queue_mod.finish(db, a, "ok")
    skipped = queue_mod.record_skip(db, "briefing", 8, "asleep")
    for cost in (0.25, 0.5):
        db.execute("INSERT INTO events (trace_id, span_id, ts, kind, cost) "
                   "VALUES (?, ?, 1, 'model_call', ?)",
                   ("trace-cost", f"s{cost}", cost))
    db.commit()
    rows = occurrence_cost.attach(db, queue_mod.recent(db, limit=5))
    by_id = {r["id"]: r for r in rows}
    assert by_id[a]["cost_usd"] == 0.75
    # A SKIP IS None, NOT ZERO, and that distinction outlived the column rename: a skipped
    # occurrence was recorded and did not run, so "nothing is known" is the honest answer
    # and 0.00 would be a claim that it ran for free.
    assert by_id[skipped]["cost_usd"] is None


def test_a_running_row_nobody_holds_stops_blocking_run_now_after_its_budget(db, monkeypatch, tmp_path):
    """An occurrence process that dies uncleanly leaves `running`."""
    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    stale = queue_mod.claim(db, "curate", 1_700_000_000_000)
    db.execute("UPDATE job_runs SET started_ts = ? WHERE id = ?", (1_700_000_000_000, stale))
    db.commit()
    clock = iter(range(1_800_000_000_000, 1_800_000_000_000 + 60_000, 1_000))
    monkeypatch.setattr("core.types.now_ms", lambda: next(clock))
    fresh, _ = queue_mod.start_now(db, "curate", tapped=True)
    assert fresh != stale
    old = queue_mod.state_of(db, "curate", 1_700_000_000_000)
    assert old["status"] == "failed" and "stale" in old["reason"]


def _local_str(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=ZoneInfo(LA)).strftime("%Y-%m-%d %H:%M %Z")


def test_a_0230_job_fires_once_on_the_spring_forward_day_at_the_first_real_time():
    """2026-03-08 has no 02:30 in Los Angeles."""
    job = daily(at="02:30")
    before = at("2026-03-08T01:59")                      # 01:59 PST, last minute before
    assert _local_str(previous_due(job, before)) == "2026-03-07 02:30 PST"
    assert _local_str(next_after(job, before)) == "2026-03-08 03:00 PDT"
    after = int((datetime(2026, 3, 8, 10, 0, 30, tzinfo=ZoneInfo("UTC"))).timestamp() * 1000)
    due = occurrences_due([job], after)
    assert len(due) == 1 and _local_str(due[0].scheduled_for) == "2026-03-08 03:00 PDT"
    assert _local_str(previous_due(job, at("2026-03-08T12:00"))) == "2026-03-08 03:00 PDT"
    assert _local_str(next_after(job, at("2026-03-08T12:00"))) == "2026-03-09 02:30 PDT"


def test_a_0230_job_fires_once_on_the_fall_back_day_at_02_30():
    """2026-11-01: 01:00-02:00 repeats; 02:30 exists once, in PST. One occurrence."""
    job = daily(at="02:30")
    assert _local_str(next_after(job, at("2026-10-31T12:00"))) == "2026-11-01 02:30 PST"
    assert _local_str(previous_due(job, at("2026-11-01T12:00"))) == "2026-11-01 02:30 PST"
    assert _local_str(next_after(job, at("2026-11-01T12:00"))) == "2026-11-02 02:30 PST"
    both_ones = int(datetime(2026, 11, 1, 9, 45, tzinfo=ZoneInfo("UTC")).timestamp() * 1000)
    stamps = [_local_str(d.scheduled_for) for d in occurrences_due([job], both_ones)]
    assert stamps == ["2026-10-31 02:30 PDT"], f"fired in the repeated 01:xx hour: {stamps}"
    after = int(datetime(2026, 11, 1, 10, 30, 30, tzinfo=ZoneInfo("UTC")).timestamp() * 1000)
    assert [_local_str(d.scheduled_for) for d in occurrences_due([job], after)] == [
        "2026-11-01 02:30 PST"]


def test_every_shipped_job_declares_a_box_kind_from_the_closed_set():
    from core.sandbox.contract import BoxKind
    from core.jobs.scheduler.schedule import schedule_path
    rows = json.loads(schedule_path().read_text())["jobs"]
    assert rows
    assert {r["name"]: r.get("box") for r in rows}.keys() == {j.name for j in load_jobs()}
    for row in rows:
        assert row.get("box") in {k.value for k in BoxKind} | {"console"}, row["name"]


def test_every_shipped_job_runs_in_the_console():
    assert {j.box for j in load_jobs()} == {"console"}


def test_retry_reopens_only_a_failed_row(db):
    job_run = queue_mod.claim(db, "done", 9)
    queue_mod.finish(db, job_run, "ok")
    before = tuple(db.execute("SELECT status, attempt, finished_ts FROM job_runs WHERE id = ?",
                              (job_run,)).fetchone())
    assert queue_mod.retry(db, job_run, max_attempts=3) is False
    assert tuple(db.execute("SELECT status, attempt, finished_ts FROM job_runs WHERE id = ?",
                            (job_run,)).fetchone()) == before


@pytest.mark.parametrize("word", ["t", "y", "1", "true", "yes", "on"])
def test_the_clock_check_reads_the_profile_vocabulary(monkeypatch, word):
    monkeypatch.setenv("OPENASSIST_SCHEDULER", word)
    assert queue_mod._a_clock_is_watching() is True


def _running_for(db, name: str, seconds: int) -> int:
    from core.types import now_ms

    run_id = queue_mod.claim(db, name, 1)
    db.execute("UPDATE job_runs SET status = 'running', started_ts = ? WHERE id = ?", (now_ms() - seconds * 1000, run_id))
    db.commit()
    return run_id


def test_a_handler_still_running_past_its_cap_is_not_failed_as_stale_by_a_press(db):
    """A handler's work has no timeout of its own and its capability lasts `HANDLER_JOB_CAPABILITY_TTL_S`."""
    handler = daily(name="curate", handler="curate")
    run_id = _running_for(db, "curate", 1500)

    with pytest.raises(RuntimeError):
        queue_mod.refuse_if_live(db, handler)

    assert db.execute("SELECT status FROM job_runs WHERE id = ?", (run_id,)).fetchone()["status"] == "running"


def test_a_handler_past_its_capability_and_slack_is_stale(db):
    from core.jobs.scheduler.job import HANDLER_JOB_CAPABILITY_TTL_S

    handler = daily(name="curate", handler="curate")
    run_id = _running_for(db, "curate", int(HANDLER_JOB_CAPABILITY_TTL_S + queue_mod.BUDGET_SLACK_S) + 60)

    queue_mod.refuse_if_live(db, handler)

    row = db.execute("SELECT status, reason FROM job_runs WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "failed" and row["reason"].startswith("stale")


def test_an_agent_job_past_its_cap_and_slack_is_still_stale(db):
    agent = daily(name="nightly")
    run_id = _running_for(db, "nightly", 1500)

    queue_mod.refuse_if_live(db, agent)

    assert db.execute("SELECT status FROM job_runs WHERE id = ?", (run_id,)).fetchone()["status"] == "failed"
