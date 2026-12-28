"""`assistant.tz`: the owner's zone is a setting, validated against zoneinfo."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from core.memory.adapters import clock as clock_mod
from core.memory.app import retrieval
from core.jobs.scheduler import schedule as schedule_mod
from core.jobs.scheduler.job import Job
from core.settings import store as settings_mod
from core.settings import tz as tz_mod
from tests.doubles import fresh_db

#: Monday 16 Nov 2026 05:00 UTC: still Sunday evening in Los Angeles, already Monday evening in Tokyo.
MOMENT = datetime(2026, 11, 16, 5, 0, tzinfo=UTC)


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing.json"))
    monkeypatch.setenv("OPENASSIST_SCHEDULE_OVERLAY", str(tmp_path / "schedule.json"))
    monkeypatch.delenv("OPENASSIST_TZ", raising=False)
    tz_mod._TZ_CACHE.clear()
    return fresh_db(tmp_path / "t.db")


def test_the_default_is_the_env_zone_then_the_nightly_jobs_and_it_is_what_the_lever_shows(conn, monkeypatch):
    assert settings_mod.get(conn, tz_mod.KEY) == "UTC"       # the shipped curate job's zone
    monkeypatch.setenv("OPENASSIST_TZ", "Europe/Berlin")
    assert settings_mod.get(conn, tz_mod.KEY) == "Europe/Berlin"
    assert str(tz_mod.owner_zone()) == "Europe/Berlin"
    monkeypatch.setenv("OPENASSIST_TZ", "Not/AZone")
    assert str(tz_mod.owner_zone()) == "UTC"


def test_the_setting_wins_over_the_env_and_survives_a_fresh_read(conn, monkeypatch):
    monkeypatch.setenv("OPENASSIST_TZ", "Europe/Berlin")
    settings_mod.set_values(conn, {tz_mod.KEY: "Asia/Tokyo"})
    assert settings_mod.describe(conn)["settings"][[s["key"] for s in settings_mod.describe(conn)["settings"]].index(tz_mod.KEY)]["value"] == "Asia/Tokyo"
    assert settings_mod.get(None, tz_mod.KEY) == "Asia/Tokyo"
    assert str(clock_mod.owner_tz()) == "Asia/Tokyo"


def test_a_zone_zoneinfo_does_not_know_is_refused_in_words(conn):
    with pytest.raises(settings_mod.BadValue, match="assistant.tz must be one of"):
        settings_mod.set_values(conn, {tz_mod.KEY: "Mars/Olympus"})
    assert "Asia/Tokyo" in tz_mod.zones() and "UTC" in tz_mod.zones()
    assert all(ZoneInfo(name) for name in tz_mod.zones()[:20])


def test_the_route_saves_it_and_says_what_was_wrong(conn, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "tz-test-token")
    api = TestClient(create_app(tmp_path / "t.db"))
    auth = {"Authorization": "Bearer tz-test-token"}
    refused = api.put("/api/v1/settings", headers=auth, json={"values": {tz_mod.KEY: "Mars/Olympus"}})
    assert refused.status_code == 400 and "Mars/Olympus" in refused.text
    assert api.put("/api/v1/settings", headers=auth, json={"values": {tz_mod.KEY: "Asia/Tokyo"}}).status_code == 200
    row = next(s for s in api.get("/api/v1/settings", headers=auth).json()["settings"] if s["key"] == tz_mod.KEY)
    assert (row["value"], row["source"], row["kind"]) == ("Asia/Tokyo", "set", "enum") and "Asia/Tokyo" in row["choices"]


def _frozen(moment: datetime):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)
    return Frozen


def test_last_week_is_read_on_the_owners_calendar(conn, monkeypatch):
    monkeypatch.setattr(clock_mod, "datetime", _frozen(MOMENT))
    settings_mod.set_values(conn, {tz_mod.KEY: "America/Los_Angeles"})
    in_la = retrieval.asked("what did we decide last week").window
    settings_mod.set_values(conn, {tz_mod.KEY: "Asia/Tokyo"})
    in_tokyo = retrieval.asked("what did we decide last week").window
    assert (in_la.since, in_la.until) == ("2026-11-02", "2026-11-08")      # Sunday the 15th: last week is the one before
    assert (in_tokyo.since, in_tokyo.until) == ("2026-11-09", "2026-11-15")  # Monday the 16th: last week ended yesterday


def test_a_daily_task_on_the_owners_zone_follows_the_setting(conn):
    job = Job.from_dict({"name": "brief", "task": "the morning brief", "every": "day", "at": "07:00",
                         "tz": tz_mod.OWNER, "box": "console"})
    now_ms = int(MOMENT.timestamp() * 1000)
    settings_mod.set_values(conn, {tz_mod.KEY: "Asia/Tokyo"})
    tokyo = datetime.fromtimestamp(schedule_mod.next_after(job, now_ms) / 1000, ZoneInfo("Asia/Tokyo"))
    assert (tokyo.day, tokyo.hour, tokyo.minute) == (17, 7, 0)
    assert job.when_text == "every day at 07:00 Asia/Tokyo"
    settings_mod.set_values(conn, {tz_mod.KEY: "Europe/London"})
    london = datetime.fromtimestamp(schedule_mod.next_after(job, now_ms) / 1000, ZoneInfo("Europe/London"))
    assert (london.day, london.hour, london.minute) == (16, 7, 0)


def test_a_job_naming_an_unknown_zone_is_still_refused(conn):
    from core.jobs.scheduler.job import InvalidJob
    with pytest.raises(InvalidJob, match="unknown timezone"):
        Job.from_dict({"name": "x", "task": "y", "tz": "Mars/Olympus", "box": "console"})


def test_quiet_hours_and_yesterdays_cost_read_the_owners_clock(conn, monkeypatch):
    from core.agent.loop import nudge
    from core.views.reads import taskcost

    settings_mod.set_values(conn, {tz_mod.KEY: "Asia/Tokyo"})
    monkeypatch.setattr(tz_mod, "datetime", _frozen(MOMENT))
    assert nudge.in_quiet_hours() is False                                   # 14:00 in Tokyo
    settings_mod.set_values(conn, {tz_mod.KEY: "Europe/London"})
    assert nudge.in_quiet_hours() is True                                    # 05:00 in London
    settings_mod.set_values(conn, {tz_mod.KEY: "America/Los_Angeles"})
    window = taskcost.yesterday(conn, now=MOMENT)
    start = datetime.fromtimestamp(window["since_ms"] / 1000, ZoneInfo("America/Los_Angeles"))
    assert (start.day, start.hour) == (14, 0)

