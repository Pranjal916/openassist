"""`GET /ledger/days?bounds=…`: what each day cost, by the owner's own midnights."""

from __future__ import annotations

import sqlite3

import pytest

from tests.doubles import fresh_db

DAYS = "/api/v1/ledger/days"
H = 3_600_000


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    client.db = db
    return client


def _event(db, ts: int, cost: float | None, overhead: int | None = None) -> None:
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES (?,?,?,?,?,?,?) "
                 "ON CONFLICT DO NOTHING", ("t", "x", "work", "cheap", "test", ts, "ok"))
    conn.execute("INSERT INTO events (trace_id, ts, kind, model, cost, overhead) VALUES (?,?,?,?,?,?)",
                 ("t", ts, "model_call", "m", cost, overhead))
    conn.commit()
    conn.close()


def _bounds(*marks: int) -> str:
    return ",".join(str(m) for m in marks)


def test_each_day_is_the_owners_work_between_its_two_midnights(api):
    day = 24 * H
    _event(api.db, 100 + 1 * H, 0.10)
    _event(api.db, 100 + 2 * H, 0.05)
    _event(api.db, 100 + day, 0.30)                   # exactly the next day's start belongs to the next day
    _event(api.db, 100 + day + H, 0.20, overhead=1)   # the control plane's own thinking is not the owner's work
    _event(api.db, 100 + day + 2 * H, None)           # an unpriced call adds nothing
    got = api.get(DAYS, params={"bounds": _bounds(100, 100 + day, 100 + 2 * day, 100 + 3 * day)})
    assert got.status_code == 200, got.text
    costs = [d["cost"] for d in got.json()["days"]]
    assert costs == [pytest.approx(0.15), pytest.approx(0.30), 0.0]
    assert got.json()["days"][0] == {"start_ms": 100, "end_ms": 100 + day, "cost": pytest.approx(0.15)}


@pytest.mark.parametrize("bounds", ["", "100", "100,100", "300,200", "a,b", "100,200,150", "-5,10", ",".join(str(i) for i in range(1, 34))])
def test_bad_bounds_are_refused_with_one_sentence(api, bounds):
    got = api.get(DAYS, params={"bounds": bounds})
    assert got.status_code in (400, 422)
    if got.status_code == 400:
        assert got.json()["error"] == "bad_bounds" and got.json()["detail"]


def test_a_month_of_days_is_the_most_it_names(api):
    ok = api.get(DAYS, params={"bounds": _bounds(*[1000 + i * 100 for i in range(32)])})
    assert ok.status_code == 200 and len(ok.json()["days"]) == 31


def test_left_out_it_is_the_fortnight_as_trailing_days_ending_now(api):
    got = api.get(DAYS)
    assert got.status_code == 200
    days = got.json()["days"]
    assert len(days) == 14 and all(b["end_ms"] - b["start_ms"] == 24 * H for b in days)
    assert days[0]["end_ms"] == days[1]["start_ms"]
