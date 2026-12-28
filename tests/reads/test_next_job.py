"""The Overview's "next 22:00": the soonest run the clock will make (`core/views/reads/schedule.next_job`)."""

from __future__ import annotations

import pytest

from core.views.reads import schedule
from core.jobs.scheduler.job import Job

NOW = 1_800_000_000_000      # 2027-01-15 08:00 UTC


def job(name: str, at: str, *, enabled: bool = True, **more) -> Job:
    return Job(name=name, task="t", handler="curate", every="day", at=at, tz="UTC", enabled=enabled, box="console", **more)


@pytest.fixture()
def clock(monkeypatch):
    def given(jobs, alive=True):
        monkeypatch.setattr(schedule, "running_jobs", lambda *a, **k: jobs)
        monkeypatch.setattr(schedule.liveness_mod, "state", lambda conn, **k: {"alive": alive})
    return given


def test_the_soonest_enabled_run_is_named_as_words_and_a_time(clock):
    clock([job("morning_brief", "07:00"), job("nightly_curate", "22:00"), job("write_the_file_2", "12:30"), job("off", "09:00", enabled=False)])
    assert schedule.next_job(None, NOW) == {"title": "Write the file (2)", "at": 1_800_000_000_000 + 4 * 3_600_000 + 30 * 60_000}
    clock([job("morning_brief", "07:00"), job("nightly_curate", "22:00")])
    assert schedule.next_job(None, NOW) == {"title": "Nightly curate", "at": NOW + 14 * 3_600_000}


def test_nothing_is_promised_when_no_job_is_enabled_or_the_scheduler_is_known_not_to_run(clock):
    clock([job("a", "09:00", enabled=False)])
    assert schedule.next_job(None, NOW) is None
    clock([job("a", "09:00")], alive=False)
    assert schedule.next_job(None, NOW) is None
    clock([job("a", "09:00")], alive=None)
    assert schedule.next_job(None, NOW)["title"] == "A", "a scheduler whose pulse cannot be read is unknown, not stopped"
