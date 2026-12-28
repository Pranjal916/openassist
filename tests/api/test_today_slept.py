"""`GET /api/v1/today/slept` — the night "While you slept" covers, and the task runs the clock made in it."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.views.reads import slept as slept_mod
from core.jobs.scheduler import queue as queue_mod
from core.security import jobledger
from tests.doubles import fresh_db

TOKEN = "the-owners-bearer-not-a-real-secret"
PST = ZoneInfo("America/Los_Angeles")


def at(day: int, hour: int, minute: int = 0, zone: ZoneInfo = PST) -> int:
    return int(datetime(2026, 11, day, hour, minute, tzinfo=zone).timestamp() * 1000)


@pytest.fixture
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    yield client, conn
    conn.close()


def now_is(monkeypatch, ms: int) -> None:
    monkeypatch.setattr("core.api.v1.today.now_ms", lambda: ms)


def by_clock(conn, job: str, when: int, trace: str, status: str = "ok") -> None:
    """An occurrence the clock took and ran: claimed in the ledger, finished with its run."""
    taken = queue_mod.claim(conn, job, when)
    assert taken is not None
    queue_mod.finish(conn, taken, status, trace_id=trace)


def by_hand(conn, job: str, when: int, trace: str) -> None:
    """An occurrence somebody pressed Run now for: queued on a press, then run, never claimed by the clock."""
    taken = queue_mod.claim(conn, job, when, queued=True, tapped=True)
    assert taken is not None
    assert jobledger.spend(job, when) is True
    queue_mod.finish(conn, taken, "ok", trace_id=trace)


def test_the_night_is_the_local_22_to_07_that_has_begun(monkeypatch):
    # the afternoon after a night: that night, over
    assert slept_mod.night(PST, at(14, 15)) == (at(13, 22), at(14, 7))
    # the small hours: the night in progress, begun the evening before
    assert slept_mod.night(PST, at(14, 3)) == (at(13, 22), at(14, 7))
    # the evening: the night that has just begun
    assert slept_mod.night(PST, at(14, 23, 30)) == (at(14, 22), at(15, 7))
    assert slept_mod.night(PST, at(14, 22)) == (at(14, 22), at(15, 7))
    assert slept_mod.night(PST, at(14, 21, 59)) == (at(13, 22), at(14, 7))


def test_the_night_follows_the_owners_clock_across_a_change_of_time(monkeypatch):
    # 2026-11-01: the US clocks went back at 02:00, so that night was an hour longer; 22:00 and 07:00 are still the wall's
    begin, end = slept_mod.night(PST, int(datetime(2026, 11, 1, 12, tzinfo=PST).timestamp() * 1000))
    assert datetime.fromtimestamp(begin / 1000, PST).hour == 22 and datetime.fromtimestamp(end / 1000, PST).hour == 7
    assert end - begin == 10 * 3_600_000


def _changes_at_midnight(zone: str, day: tuple[int, int, int]) -> bool:
    """Does the zone data on this machine have the change of time at the midnight of `day` (a release of the zone rules older than the rule the test is about does not)?"""
    tz = ZoneInfo(zone)
    return datetime(*day, 12, tzinfo=tz).utcoffset() != datetime(*day, 12, tzinfo=tz).replace(day=day[2] + 1).utcoffset()


@pytest.mark.parametrize(("zone", "day", "hours"), [
    ("Africa/Cairo", (2026, 4, 23), 8),          # summer time begins at midnight, 00:00 becoming 01:00: that night is an hour shorter
    ("Africa/Cairo", (2026, 10, 29), 10),        # and ends at midnight, 24:00 becoming 23:00: an hour longer
])
def test_the_night_is_the_wall_clocks_22_to_07_where_the_change_of_time_falls_at_midnight(zone, day, hours):
    """The change falls in the middle of the window: the night still begins at 22:00 and ends at 07:00 on the wall, and is the hours between them."""
    if not _changes_at_midnight(zone, day):
        pytest.skip(f"this machine's zone rules for {zone} have no change of time at the midnight of {day}")
    tz = ZoneInfo(zone)
    evening = datetime(*day, 22, tzinfo=tz)
    for moment in (evening, datetime(*day, 23, 59, tzinfo=tz), evening + timedelta(hours=hours - 1)):
        begin, end = slept_mod.night(tz, int(moment.timestamp() * 1000))
        assert (datetime.fromtimestamp(begin / 1000, tz).hour, datetime.fromtimestamp(end / 1000, tz).hour) == (22, 7)
        assert datetime.fromtimestamp(begin / 1000, tz).date() == datetime(*day).date()
        assert end - begin == hours * 3_600_000
    after = datetime.fromtimestamp(end / 1000, tz) + timedelta(hours=1)
    assert slept_mod.night(tz, int(after.timestamp() * 1000)) == (begin, end), "the morning after reads the night that ended at 07:00"


def test_the_route_names_the_window_in_the_zone_asked(wired, monkeypatch):
    client, _ = wired
    now_is(monkeypatch, at(14, 15))
    got = client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles"}).json()
    assert (got["from_ms"], got["to_ms"]) == (at(13, 22), at(14, 7)) and got["runs"] == []
    utc = client.get("/api/v1/today/slept", params={"tz": "UTC"}).json()
    assert utc["from_ms"] != got["from_ms"], "the same instant is another night in another zone"
    assert client.get("/api/v1/today/slept", params={"tz": "Not/AZone"}).status_code == 400


def test_a_run_the_clock_made_in_the_night_is_listed_with_its_trace_and_the_newest_of_each_task_wins(wired, monkeypatch):
    client, conn = wired
    now_is(monkeypatch, at(14, 8))
    by_clock(conn, "morning_brief", at(13, 23), "t-early")
    by_clock(conn, "morning_brief", at(14, 6), "t-late")
    by_clock(conn, "nightly_digest", at(14, 2), "t-digest", status="failed")
    got = client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles"}).json()["runs"]
    assert {r["job"]: r["trace_id"] for r in got} == {"morning_brief": "t-late", "nightly_digest": "t-digest"}


def test_a_task_set_for_seven_sharp_is_the_nights_and_one_set_for_a_minute_after_is_not(wired, monkeypatch):
    """The window is judged by the time the clock set for the run, which is exact, and not by when it ended: a 07:00 brief ends after 07:00 and is still the night's."""
    client, conn = wired
    now_is(monkeypatch, at(14, 9))
    by_clock(conn, "morning_brief", at(14, 7), "t-seven")
    by_clock(conn, "later_one", at(14, 7, 1), "t-after")
    by_clock(conn, "earlier_one", at(13, 21, 59), "t-before")
    got = client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles"}).json()["runs"]
    assert [r["trace_id"] for r in got] == ["t-seven"]


def test_a_run_the_owner_started_by_hand_is_not_the_nights_and_the_clocks_run_before_it_still_is(wired, monkeypatch):
    client, conn = wired
    now_is(monkeypatch, at(14, 8))
    by_clock(conn, "morning_brief", at(14, 3), "t-clock")
    by_hand(conn, "morning_brief", at(14, 5), "t-hand")
    by_hand(conn, "only_by_hand", at(14, 4), "t-only")
    got = client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles"}).json()["runs"]
    assert {r["job"]: r["trace_id"] for r in got} == {"morning_brief": "t-clock"}


def test_a_row_the_agent_wrote_is_not_the_clocks_whatever_it_says_of_itself(wired, monkeypatch):
    """`job_runs` is on a volume the agent writes: a row with `tapped = 0` and no claim in the console's ledger is not an occurrence the clock took."""
    client, conn = wired
    now_is(monkeypatch, at(14, 8))
    with conn:
        conn.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, finished_ts, status, attempt, tapped, trace_id) VALUES (?,?,?,?,?,?,?,?)",
                     ("morning_brief", at(14, 3), at(14, 3), at(14, 3), "ok", 1, 0, "t-forged"))
    assert client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles"}).json()["runs"] == []


def test_a_row_that_replaces_the_one_the_clock_made_is_not_the_clocks_run(wired, monkeypatch):
    """`job_runs` holds one row per job and time, and the agent can write it: `INSERT OR REPLACE` puts its own row."""
    client, conn = wired
    now_is(monkeypatch, at(14, 8))
    by_clock(conn, "morning_brief", at(14, 3), "t-clock")
    by_clock(conn, "nightly_digest", at(14, 2), "t-digest")
    with conn:
        conn.execute("INSERT OR REPLACE INTO job_runs (job, scheduled_for, started_ts, finished_ts, status, attempt, tapped, trace_id) VALUES (?,?,?,?,?,?,?,?)",
                     ("morning_brief", at(14, 3), at(14, 3), at(14, 3), "ok", 1, 0, "t-forged"))
    got = client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles"}).json()["runs"]
    assert [(r["job"], r["trace_id"]) for r in got] == [("nightly_digest", "t-digest")]


def test_a_claim_made_before_the_row_was_named_is_read_as_the_newest_row_for_it(wired, monkeypatch):
    """A ledger written by the release before this one has the claim and no row: the night it covers still reads, as it did."""
    client, conn = wired
    now_is(monkeypatch, at(14, 8))
    with conn:
        conn.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, finished_ts, status, attempt, tapped, trace_id) VALUES (?,?,?,?,?,?,?,?)",
                     ("morning_brief", at(14, 3), at(14, 3), at(14, 4), "ok", 1, 0, "t-old"))
    assert jobledger.claim("morning_brief", at(14, 3))
    assert [r["trace_id"] for r in client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles"}).json()["runs"]] == ["t-old"]


def test_the_ledger_is_read_once_for_the_whole_night(wired, monkeypatch):
    client, conn = wired
    now_is(monkeypatch, at(14, 8))
    for hour, job in enumerate(("a", "b", "c", "d"), start=1):
        by_clock(conn, job, at(14, hour), f"t-{job}")
    reads: list[int] = []
    real = jobledger._read
    monkeypatch.setattr(jobledger, "_read", lambda: reads.append(1) or real())
    got = client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles"}).json()["runs"]
    assert len(got) == 4 and len(reads) == 1


def test_a_ledger_that_cannot_be_read_does_not_hide_the_night(wired, monkeypatch):
    """Not knowing who started a run is not a reason to hide what the night did: the page shows it."""
    client, conn = wired
    now_is(monkeypatch, at(14, 8))
    by_clock(conn, "morning_brief", at(14, 3), "t-clock")
    jobledger.path().write_text("{ not json", encoding="utf-8")
    got = client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles"}).json()["runs"]
    assert [r["trace_id"] for r in got] == ["t-clock"]


def test_the_route_is_the_owners(wired):
    client, _ = wired
    answer = client.get("/api/v1/today/slept", headers={"Authorization": ""})
    assert answer.status_code == 401


def by_press(conn, job: str, when: int, trace: str, status: str = "ok") -> None:
    """A Run now as the sweep runs it: a press, queued, spent naming the row it runs, then finished."""
    jobledger.press(job, when, tapped=True)
    taken = queue_mod.claim(conn, job, when, queued=True, tapped=True)
    assert taken is not None
    assert jobledger.spend(job, when, run=taken) is True
    queue_mod.finish(conn, taken, status, trace_id=trace)


def unseen(client, since: int) -> dict:
    return client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles", "since": since}).json()


def test_since_lists_every_tasks_newest_run_that_ended_since_whoever_started_it_and_says_which_were_overnight(wired, monkeypatch):
    client, conn = wired
    monkeypatch.setattr("core.jobs.scheduler.queue.now_ms", lambda: at(14, 3, 2))
    by_clock(conn, "morning_brief", at(14, 3), "t-night")
    monkeypatch.setattr("core.jobs.scheduler.queue.now_ms", lambda: at(14, 15))
    by_clock(conn, "afternoon_check", at(14, 15), "t-day")
    monkeypatch.setattr("core.jobs.scheduler.queue.now_ms", lambda: at(14, 15, 5))
    by_press(conn, "fun_fact", at(14, 15, 4), "t-pressed")
    now_is(monkeypatch, at(14, 16))
    got = unseen(client, at(14, 0))
    assert (got["from_ms"], got["to_ms"]) == (at(13, 22), at(14, 7)), "the night is still named, for the analyst's card"
    assert [(r["trace_id"], r["overnight"]) for r in got["runs"]] == [("t-pressed", False), ("t-day", False), ("t-night", True)]
    assert [r["trace_id"] for r in unseen(client, at(14, 15, 1))["runs"]] == ["t-pressed"], "what ended before the owner last looked is seen"


def test_a_row_no_ledger_record_vouches_for_is_not_shown_and_a_running_one_is_not_a_result(wired, monkeypatch):
    """The forged row sits in the night and beside a row the clock did claim, so only the ledger's own record keeps it off: master's night read would list the claimed one."""
    client, conn = wired
    monkeypatch.setattr("core.jobs.scheduler.queue.now_ms", lambda: at(14, 3, 1))
    by_clock(conn, "forged", at(14, 3), "t-claimed")
    now_is(monkeypatch, at(14, 16))
    with conn:
        conn.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, finished_ts, status, attempt, tapped, trace_id) VALUES (?,?,?,?,?,?,?,?)",
                     ("forged", at(14, 4), at(14, 4), at(14, 4), "ok", 1, 1, "t-forged"))
    got = unseen(client, at(14, 0))
    assert "since_ms" in got and [(r["trace_id"], r["more"]) for r in got["runs"]] == [("t-claimed", 0)], "the newer unclaimed row is neither shown nor counted"
    with conn:
        conn.execute("DELETE FROM job_runs WHERE job = 'forged'")
    jobledger.press("half_done", at(14, 15), tapped=True)
    taken = queue_mod.claim(conn, "half_done", at(14, 15), queued=True, tapped=True)
    jobledger.spend("half_done", at(14, 15), run=taken)
    with conn:
        conn.execute("UPDATE job_runs SET status = 'running', trace_id = 't-running', finished_ts = ? WHERE id = ?", (at(14, 15), taken))
    assert unseen(client, at(14, 0))["runs"] == []


def test_since_reaches_back_no_further_than_the_ledger_keeps(wired, monkeypatch):
    client, conn = wired
    now_is(monkeypatch, at(10, 3))
    monkeypatch.setattr("core.jobs.scheduler.queue.now_ms", lambda: at(10, 3))
    by_clock(conn, "old_one", at(10, 3), "t-old")
    now_is(monkeypatch, at(14, 16))
    got = unseen(client, 0)
    assert got["since_ms"] == at(14, 16) - slept_mod.UNSEEN_FLOOR_MS and got["runs"] == []


def test_without_since_the_route_is_the_night_as_before(wired, monkeypatch):
    client, conn = wired
    now_is(monkeypatch, at(14, 16))
    monkeypatch.setattr("core.jobs.scheduler.queue.now_ms", lambda: at(14, 15))
    by_press(conn, "fun_fact", at(14, 15), "t-pressed")
    got = client.get("/api/v1/today/slept", params={"tz": "America/Los_Angeles"}).json()
    assert got["runs"] == [] and "since_ms" not in got


@pytest.mark.parametrize("status", sorted({*queue_mod.TERMINAL, "unfinished"}))
def test_every_status_a_run_ends_in_is_a_result(wired, monkeypatch, status):
    """THE WALL: a run whose every tool failed ends `unfinished`."""
    client, conn = wired
    monkeypatch.setattr("core.jobs.scheduler.queue.now_ms", lambda: at(14, 15, 1))
    by_clock(conn, "every_tool_failed", at(14, 15), "t-ended", status=status)
    now_is(monkeypatch, at(14, 16))
    assert [(r["trace_id"], r["status"]) for r in unseen(client, at(14, 0))["runs"]] == [("t-ended", status)]


def test_a_tasks_other_runs_in_the_window_are_counted_not_dropped(wired, monkeypatch):
    client, conn = wired
    for hour, (trace, status) in enumerate((("t-1", "failed"), ("t-2", "ok"), ("t-3", "ok")), start=12):
        monkeypatch.setattr("core.jobs.scheduler.queue.now_ms", lambda hour=hour: at(14, hour, 1))
        by_clock(conn, "hourly", at(14, hour), trace, status=status)
    now_is(monkeypatch, at(14, 16))
    (row,) = unseen(client, at(14, 0))["runs"]
    assert (row["trace_id"], row["more"]) == ("t-3", 2)
