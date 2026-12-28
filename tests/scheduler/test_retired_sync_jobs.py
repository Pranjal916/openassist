"""The built-in `mail` and `calendar` jobs are gone."""

from __future__ import annotations

import asyncio

import pytest

from core.jobs.scheduler import daemon as daemon_mod
from core.jobs.scheduler import queue as queue_mod
from core.jobs.scheduler import schedule as schedule_mod
from core.types import now_ms
from tests.doubles import fresh_db
from core.agent.loop.bootstrap import SCHEDULER_LOOP

RETIRED = ("mail", "calendar", "mail_backfill")


@pytest.fixture
def stale(tmp_path, monkeypatch):
    """A database whose `job_runs` still holds every state a retired job's rows can be in."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "m.db")
    base = now_ms() - 3_600_000
    with conn:
        for n, job in enumerate(RETIRED):
            for offset, (status, trace) in enumerate([("queued", None), ("running", f"dead-{job}"), ("ok", f"ok-{job}"),
                                                      ("failed", None), ("skipped", None)]):
                conn.execute("INSERT INTO job_runs (job, scheduled_for, status, trace_id, started_ts, reason) VALUES (?, ?, ?, ?, ?, ?)",
                             (job, base + n * 1000 + offset, status, trace, base if trace else None,
                              "no consent" if status == "skipped" else None))
    yield conn
    conn.close()


def test_the_shipped_schedule_names_none_of_the_retired_jobs():
    assert not set(RETIRED) & {job.name for job in schedule_mod.load_jobs()}
    assert not set(RETIRED) & set(__import__("core.jobs.builtin", fromlist=["HANDLERS"]).HANDLERS)


def test_the_clock_starts_and_ticks_over_stale_rows_of_the_retired_jobs(stale, monkeypatch):
    """The whole start-up path: the boot sweep (`recover`), the sweep of presses, the pulse and a tick."""
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])
    monkeypatch.setattr(daemon_mod, "running_jobs", lambda *a, **k: [])
    lines: list[str] = []

    ticks = asyncio.run(daemon_mod.Daemon(stale, tick_s=0.01, log=lines.append, loop=SCHEDULER_LOOP).serve(max_ticks=1))

    assert ticks == 1, lines
    assert not [line for line in lines if "error" in line], lines
    left = {row["status"] for row in stale.execute("SELECT status FROM job_runs WHERE job IN (?, ?, ?)", RETIRED)}
    assert "running" not in left and "queued" not in left, f"a stale row was left in flight: {left}"


def test_a_press_nobody_vouched_for_on_a_retired_job_is_dropped_not_run(stale, monkeypatch):
    monkeypatch.setattr(daemon_mod, "running_jobs", lambda *a, **k: [])
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])

    asyncio.run(daemon_mod._run_what_was_pressed(stale, [], lambda *_a: None, loop=SCHEDULER_LOOP))

    rows = stale.execute("SELECT job, status, reason FROM job_runs WHERE job = 'mail' AND status = 'failed' "
                         "AND reason LIKE '%not queued by the console%'").fetchall()
    assert len(rows) == 1, "the stale queued press was neither dropped nor accounted for"
    assert queue_mod.queued(stale) == []


def test_the_reads_that_draw_the_history_survive_stale_rows(stale, monkeypatch):
    from core.views.reads import schedule as schedule_reads
    from core.views.surfaces import activity

    body = schedule_reads.schedule_dict(stale)
    assert body["error"] is None, body["error"]
    assert not set(RETIRED) & {job["name"] for job in body["jobs"]}, "a card was drawn for a job the schedule no longer has"
    assert any(row["job"] == "mail" for row in body["history"]), "the history is the record of what ran; it is read as it stands"

    snapshot = activity.snapshot(stale)
    assert snapshot["counts"]["needs_you"] == 0
