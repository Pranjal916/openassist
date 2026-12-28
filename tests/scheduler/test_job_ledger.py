"""The console's own record of what it queued and what the clock took, kept where the agent cannot write."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.jobs.scheduler import daemon as daemon_mod
from core.jobs.scheduler import queue as queue_mod
from core.jobs.scheduler.daemon import tick
from core.jobs.scheduler.schedule import Job, load_jobs, running_jobs
from core.security import jobledger
from tests.security.attacks import attack
from core.agent.loop.bootstrap import SCHEDULER_LOOP

LA = "America/Los_Angeles"


@pytest.fixture(autouse=True)
def _a_ledger_of_its_own(tmp_path, monkeypatch):
    monkeypatch.setattr(jobledger, "path", lambda: tmp_path / "policy" / jobledger.FILE)
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)


def a_job() -> str:
    return running_jobs()[0].name


def forge(conn, job: str, *, status: str = "queued", when: int = 1_000, tapped: int = 1) -> int:
    """What the agent's side can write."""
    cursor = conn.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, status, attempt, tapped) VALUES (?, ?, ?, ?, 1, ?)",
                          (job, when, when, status, tapped))
    conn.commit()
    return int(cursor.lastrowid)


def sweep(conn, monkeypatch) -> list[tuple[int, bool]]:
    ran: list[tuple[int, bool]] = []

    async def fake_run_job(c, job, scheduled_for, *, job_run_id, on_event=None, log=None, tapped=False, pulse=None, loop=None):
        ran.append((job_run_id, tapped))
        queue_mod.finish(c, job_run_id, "ok")

    monkeypatch.setattr(daemon_mod, "run_job", fake_run_job)
    asyncio.run(daemon_mod._run_what_was_pressed(conn, load_jobs(), lambda _m: None, loop=SCHEDULER_LOOP))
    return ran


@attack("idn-09")
def test_a_finished_row_put_back_to_queued_is_not_run_again(db_conn, monkeypatch):
    """One tap, one run: the agent re-queues the finished row (its tag, in the old design, verified again) and the sweep ran it as the owner's tap
    as often as it liked, including after the owner switched the job off."""
    job_run_id, _ = queue_mod.start_now(db_conn, a_job(), tapped=True)
    assert sweep(db_conn, monkeypatch) == [(job_run_id, True)]
    for _ in range(3):
        db_conn.execute("UPDATE job_runs SET status = 'queued' WHERE id = ?", (job_run_id,))
        db_conn.commit()
        assert [r["vouched"] for r in queue_mod.queued(db_conn)] == [False], "the press was spent with the first run"
        assert sweep(db_conn, monkeypatch) == []
    row = db_conn.execute("SELECT status, reason FROM job_runs WHERE id = ?", (job_run_id,)).fetchone()
    assert row["status"] == "failed" and "not queued by the console" in row["reason"]


@attack("idn-09")
def test_a_queued_row_the_agent_wrote_has_no_press_whatever_it_says(db_conn, monkeypatch):
    forged = forge(db_conn, a_job())
    assert [(r["id"], r["tapped"], r["vouched"]) for r in queue_mod.queued(db_conn)] == [(forged, False, False)]
    assert sweep(db_conn, monkeypatch) == []


def test_the_press_says_who_asked_and_the_rows_own_column_is_not_read(db_conn, monkeypatch):
    model, _ = queue_mod.start_now(db_conn, a_job(), tapped=False)
    db_conn.execute("UPDATE job_runs SET tapped = 1 WHERE id = ?", (model,))                 # the agent promotes a model's press to a person's
    db_conn.commit()
    assert [(r["tapped"], r["vouched"]) for r in queue_mod.queued(db_conn)] == [(False, True)]
    assert sweep(db_conn, monkeypatch) == [(model, False)]


def test_a_press_is_spent_once_and_a_second_press_is_its_own(db_conn):
    job, when = a_job(), 5_000
    jobledger.press(job, when, True)
    assert jobledger.pressed(job, when) is True and jobledger.spend(job, when) is True
    assert jobledger.pressed(job, when) is None and jobledger.spend(job, when) is None
    jobledger.press(job, when, False)
    assert jobledger.spend(job, when) is False


def job_due(**over) -> Job:
    base = dict(name="nightly", task="do the thing", every="day", at="00:00", tz=LA, catch_up_grace_min=24 * 60)
    return Job(box="console", **{**base, **over})


@attack("idn-09")
def test_a_row_the_agent_inserted_for_a_due_occurrence_does_not_silence_the_clock(db, monkeypatch):
    """The cadence is public and `scheduled_for` is computable."""
    from core.jobs.scheduler.schedule import occurrences_due
    from core.types import now_ms

    ran: list = []

    async def fake_run_job(c, job, scheduled_for, *, job_run_id, on_event=None, log=None, tapped=False, pulse=None, loop=None):
        ran.append((job.name, scheduled_for))
        queue_mod.finish(c, job_run_id, "ok")

    monkeypatch.setattr(daemon_mod, "run_job", fake_run_job)
    jobs = [job_due()]
    (due,) = list(occurrences_due(jobs, now_ms(), last_beat_ms=None))
    forge(db, due.job.name, status="ok", when=due.scheduled_for, tapped=0)
    assert jobledger.claimed(due.job.name, due.scheduled_for) is False
    asyncio.run(tick(db, jobs, last_beat_ms=None, loop=SCHEDULER_LOOP))
    assert ran == [(due.job.name, due.scheduled_for)], "the forged row stood for the occurrence"
    rows = db.execute("SELECT id FROM job_runs WHERE job = ? AND scheduled_for = ?", (due.job.name, due.scheduled_for)).fetchall()
    assert len(rows) == 1, "and it was replaced by the clock's own row, not added beside it"
    assert jobledger.claimed(due.job.name, due.scheduled_for) is True


def test_a_row_the_clock_claimed_still_stands_for_its_occurrence(db, monkeypatch):
    from core.jobs.scheduler.schedule import occurrences_due
    from core.types import now_ms

    ran: list = []

    async def fake_run_job(c, job, scheduled_for, *, job_run_id, on_event=None, log=None, tapped=False, pulse=None, loop=None):
        ran.append(scheduled_for)
        queue_mod.finish(c, job_run_id, "ok")

    monkeypatch.setattr(daemon_mod, "run_job", fake_run_job)
    jobs = [job_due()]
    asyncio.run(tick(db, jobs, last_beat_ms=None, loop=SCHEDULER_LOOP))
    asyncio.run(tick(db, jobs, last_beat_ms=None, loop=SCHEDULER_LOOP))
    assert len(ran) == 1, "ticking again is a no-op: the clock's own row stands"
    (due,) = list(occurrences_due(jobs, now_ms(), last_beat_ms=None))
    assert jobledger.claimed(due.job.name, due.scheduled_for) is True


def test_a_ledger_that_cannot_be_read_costs_a_press_and_never_a_duplicate_run(db, tmp_path, monkeypatch):
    from core.jobs.scheduler.schedule import occurrences_due
    from core.types import now_ms

    jobs = [job_due()]
    (due,) = list(occurrences_due(jobs, now_ms(), last_beat_ms=None))
    forge(db, due.job.name, status="ok", when=due.scheduled_for, tapped=0)
    ledger = tmp_path / "policy"
    ledger.mkdir(parents=True, exist_ok=True)
    (ledger / jobledger.FILE).write_text("not json", encoding="utf-8")
    assert jobledger.claimed(due.job.name, due.scheduled_for) is None
    ran: list = []

    async def fake_run_job(*a, **k):
        ran.append(1)

    monkeypatch.setattr(daemon_mod, "run_job", fake_run_job)
    asyncio.run(tick(db, jobs, last_beat_ms=None, loop=SCHEDULER_LOOP))
    assert ran == [], "the old reading of an existing row stands when the ledger cannot say"
    with pytest.raises(RuntimeError, match="could not record the press"):
        queue_mod.start_now(db, a_job(), tapped=True)
    assert queue_mod.queued(db) == [], "a press that cannot be written leaves no queued row"
    assert (ledger / jobledger.FILE).read_text(encoding="utf-8") == "not json", "and the file is not written over"


def test_the_ledger_is_json_and_keeps_nothing_of_a_task(db_conn):
    queue_mod.start_now(db_conn, a_job(), tapped=True)
    on_file = json.loads(jobledger.path().read_text(encoding="utf-8"))
    assert set(on_file) == {"presses", "claims", "runs", "spent"} and len(on_file["presses"]) == 1


def test_the_newest_claim_of_each_job_outlives_the_window_the_others_are_kept_for(db):
    """The newest claim of each job outlives the window."""
    now = 10 * jobledger.KEEP_MS
    old = now - 5 * jobledger.KEEP_MS
    jobledger.claim("analyst-controls", old)
    jobledger.claim("analyst-controls", old - 7 * 86_400_000)
    jobledger.claim("nightly", now - 10)
    jobledger.claim("nightly", now - jobledger.KEEP_MS - 1)               # a nightly's older one is past the window
    # Age the claims on file, as days passing would, then let any write prune.
    import json

    on_file = json.loads(jobledger.path().read_text(encoding="utf-8"))
    on_file["claims"] = {k: (old if "analyst" in k else now - 5 * jobledger.KEEP_MS) for k in on_file["claims"]}
    jobledger.path().write_text(json.dumps(on_file), encoding="utf-8")
    jobledger.claim("verify-chain", now)
    assert jobledger.claimed("analyst-controls", old) is True, "the newest claim of a weekly job is kept whatever its age"
    assert jobledger.claimed("analyst-controls", old - 7 * 86_400_000) is False, "an older claim of the same job is pruned"
    assert jobledger.claimed("verify-chain", now) is True


def test_a_claim_names_the_row_the_clock_made_and_the_name_goes_when_the_claim_does(db):
    taken = queue_mod.claim(db, a_job(), 5_000)
    claims = jobledger.read_claims()
    assert claims.claimed(a_job(), 5_000) and claims.run_of(a_job(), 5_000) == taken
    assert jobledger.claim("old-style", 6_000) and jobledger.read_claims().run_of("old-style", 6_000) is None, "a claim made without a row names none"
    assert not claims.claimed(a_job(), 9_999) and claims.run_of(a_job(), 9_999) is None
    on_file = json.loads(jobledger.path().read_text(encoding="utf-8"))
    on_file["claims"] = {k: 0 for k in on_file["claims"]}                 # aged past the window, but the newest claim of each job stays
    jobledger.path().write_text(json.dumps(on_file), encoding="utf-8")
    queue_mod.claim(db, a_job(), 7_000)
    assert jobledger.read_claims().run_of(a_job(), 5_000) is None and jobledger.read_claims().claimed(a_job(), 5_000) is False
    assert set(json.loads(jobledger.path().read_text(encoding="utf-8"))["runs"]) <= set(json.loads(jobledger.path().read_text(encoding="utf-8"))["claims"])


@pytest.mark.parametrize("runs", [None, [], "x", {"[\"job\",5]": "not a number"}])
def test_a_ledger_without_the_rows_the_claims_name_or_with_them_malformed_is_still_read_and_written(db, runs):
    key = json.dumps(["analyst-controls", 5_000], separators=(",", ":"))
    jobledger.path().parent.mkdir(parents=True, exist_ok=True)
    jobledger.path().write_text(json.dumps({"presses": {}, "claims": {key: 1}, **({} if runs is None else {"runs": runs})}), encoding="utf-8")
    claims = jobledger.read_claims()
    assert claims is not None and claims.claimed("analyst-controls", 5_000) and claims.run_of("analyst-controls", 5_000) is None
    assert jobledger.claim("verify-chain", 6_000, 7) and jobledger.read_claims().run_of("verify-chain", 6_000) == 7


def test_a_claim_that_cannot_be_written_means_the_occurrence_was_not_taken(db, monkeypatch):
    """A row the ledger has no claim for is one the next tick deletes and runs again, so the clock does not take an occurrence it cannot write down."""
    monkeypatch.setattr(jobledger, "claim", lambda *_a: False)
    assert queue_mod.claim(db, a_job(), 5_000) is None
    assert queue_mod.record_skip(db, a_job(), 6_000, "asleep") is None
    assert db.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0] == 0


def test_a_claimed_occurrence_whose_row_was_deleted_does_not_run_again(db, monkeypatch):
    """`DELETE FROM job_runs` for an occurrence the clock took: the ledger knows it happened, so an enabled job does not re-run each tick inside its grace."""
    from core.jobs.scheduler.schedule import occurrences_due
    from core.types import now_ms

    ran: list = []

    async def fake_run_job(c, job, scheduled_for, *, job_run_id, on_event=None, log=None, tapped=False, pulse=None, loop=None):
        ran.append(scheduled_for)
        queue_mod.finish(c, job_run_id, "ok")

    monkeypatch.setattr(daemon_mod, "run_job", fake_run_job)
    jobs = [job_due()]
    asyncio.run(tick(db, jobs, last_beat_ms=None, loop=SCHEDULER_LOOP))
    assert len(ran) == 1
    db.execute("DELETE FROM job_runs")
    db.commit()
    asyncio.run(tick(db, jobs, last_beat_ms=None, loop=SCHEDULER_LOOP))
    assert len(ran) == 1, "the agent deleted the row and the occurrence ran again"
    (due,) = list(occurrences_due(jobs, now_ms(), last_beat_ms=None))
    assert jobledger.claimed(due.job.name, due.scheduled_for) is True


def test_the_ledgers_lock_is_made_in_the_shape_of_the_policy_volume(tmp_path):
    """`policy` is `2750`/`0640` in `deploy/uids.table`: the group reads the rails and never writes them, so the ledger's lock file the console makes under umask 0007 is `0640`."""
    import os

    (tmp_path / "policy").mkdir()
    (tmp_path / "policy").chmod(0o750)
    previous = os.umask(0o007)
    try:
        jobledger.press("hygiene", 1_000, True)
    finally:
        os.umask(previous)
    assert (tmp_path / "policy" / "job-ledger.lock").stat().st_mode & 0o7777 == 0o640


def test_a_spent_press_keeps_the_row_it_ran_for_the_window_and_only_that_row():
    """Today shows a Run now's result only when the ledger names its row (`core/views/reads/slept.unseen`): the spent press keeps it, a press spent with no row keeps none."""
    jobledger.press("fun_fact", 1_000, tapped=True)
    assert jobledger.spend("fun_fact", 1_000, run=7) is True
    jobledger.press("quiet", 2_000, tapped=False)
    assert jobledger.spend("quiet", 2_000) is False
    claims = jobledger.read_claims()
    assert claims.spent_run("fun_fact", 1_000) == 7 and claims.spent_run("quiet", 2_000) is None and claims.spent_run("fun_fact", 999) is None
    assert jobledger.spend("fun_fact", 1_000, run=8) is None, "a press is spent once"
    assert jobledger.read_claims().spent_run("fun_fact", 1_000) == 7
