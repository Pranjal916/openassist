"""`GET /api/v1/today/asks` — the ask report."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.security.standing_grants import record_revoke
from tests.doubles import fresh_db

TOKEN = "today-asks-test-token"

#: The route's "now" in every test here: a Wednesday midday, so a seed minutes off it
#: never crosses a day or week edge, whatever the wall clock reads when the suite runs.
NOON = int(datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)


@pytest.fixture
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setattr("core.api.v1.today.now_ms", lambda: NOON)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    yield client, conn
    conn.close()


def _ask(conn, trace: str, requested_at: int, *, run: bool = True,
         session: str | None = None, task: str | None = None, title: str = "") -> None:
    """One raised card."""
    if session is not None:
        conn.execute(
            "INSERT OR IGNORE INTO sessions (id, created_ms, updated_ms, title, attribution)"
            " VALUES (?,?,?,?,?)",
            (session, requested_at, requested_at, title, "unverified"))
    if run:
        conn.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status,"
            " conversation_id) VALUES (?,?,?,?,?,?,?,?)",
            (trace, task or "", "work", "cheap", "claude_code", requested_at, "ok", session))
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (trace, f"span-{trace}", "work", "Bash", "irreversible-needs-approval",
         "irreversible", requested_at))
    conn.commit()


def _report(client, tz: str) -> dict:
    resp = client.get("/api/v1/today/asks", params={"tz": tz})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"today", "week", "errands"}
    return body


#: The boundaries the route must use for NOON in America/New_York, written out and not recomputed: Wednesday 2026-10-21 08:00 EDT, so the day began at
#: 00:00 EDT that day (04:00Z) and the week at 00:00 EDT the Monday before (2026-10-19, 04:00Z).
NEW_YORK_DAY, NEW_YORK_WEEK = 1792555200000, 1792382400000


def test_zero_asks(wired):
    client, _conn = wired
    assert _report(client, "UTC") == {"today": 0, "week": 0, "errands": []}


def test_counts_follow_the_owners_day_and_week_not_utc(wired):
    client, conn = wired
    tz = "America/New_York"
    day_start, week_start = NEW_YORK_DAY, NEW_YORK_WEEK
    half_hour = 30 * 60 * 1000
    seeds = [
        day_start + half_hour,    # this morning, local
        day_start - half_hour,    # last night, local — yesterday there, today in UTC for part of the year
        week_start + half_hour,   # Monday, local
        week_start - half_hour,   # last week, local
    ]
    for i, at in enumerate(seeds):
        _ask(conn, f"trace-boundary-{i}", at, session=f"s-boundary-{i}", title=f"chat {i}")
    body = _report(client, tz)
    assert body["today"] == sum(1 for at in seeds if at >= day_start)
    assert body["week"] == sum(1 for at in seeds if at >= week_start)


def test_errands_group_by_session_and_task_newest_first(wired):
    client, conn = wired
    minute = 60 * 1000
    _ask(conn, "trace-trip-1", NOON - 50 * minute, session="s-trip", title="Plan the Spring trip")
    _ask(conn, "trace-trip-2", NOON - 40 * minute, session="s-trip", title="Plan the Spring trip")
    _ask(conn, "trace-curate-1", NOON - 20 * minute, task="nightly curate")
    _ask(conn, "task-run:nightly curate", NOON - 10 * minute, run=False)
    body = _report(client, "UTC")
    assert body["today"] == 4
    assert body["week"] == 4
    assert body["errands"] == [
        {"id": "nightly curate", "title": "nightly curate", "kind": "task", "asks": 2},
        {"id": "s-trip", "title": "Plan the Spring trip", "kind": "session", "asks": 2},
    ]


def test_a_revoke_is_not_an_ask(wired):
    """Revoking a standing grant files a row in the approvals store, but no card was raised."""
    client, conn = wired
    _ask(conn, "trace-real", NOON - 10 * 60 * 1000, session="s-real", title="real chat")
    record_revoke(conn, grant_id="g1", grant={"tool": "Bash", "what": "nightly curate"},
                  by="owner")
    body = _report(client, "UTC")
    assert body["today"] == 1
    assert body["week"] == 1


def test_a_bad_zone_is_refused(wired):
    client, _conn = wired
    resp = client.get("/api/v1/today/asks", params={"tz": "Not/AZone"})
    assert resp.status_code == 400
