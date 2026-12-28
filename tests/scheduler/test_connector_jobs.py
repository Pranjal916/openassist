"""A job that declares a connector is neither scheduled nor listed while it is not connected."""
from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

import pytest

from core.jobs.scheduler import daemon as daemon_mod
from core.jobs.scheduler import schedule as schedule_mod
from core.agent.loop.bootstrap import SCHEDULER_LOOP

GATED = schedule_mod.Job(box="console", name="vendor-fetch", task="fetch what is new", handler="curate",
                         every="day", at="06:05", tz="UTC", connector="vendor-x")


@pytest.fixture(autouse=True)
def a_schedule_with_one_gated_job(monkeypatch):
    """The shipped schedule, plus one job that declares a connector."""
    real = schedule_mod.load_jobs

    def with_gated(path=None):
        return [*real(path), GATED] if path is None else real(path)

    monkeypatch.setattr(schedule_mod, "load_jobs", with_gated)
    monkeypatch.setattr(daemon_mod, "load_jobs", with_gated)


def _gated() -> list:
    gated = [j for j in schedule_mod.load_jobs() if j.connector]
    assert gated == [GATED], "the shipped schedule declares a connector job again, or the fixture did not apply"
    return gated


def test_a_connector_job_joins_the_schedule_only_while_its_connector_is_connected():
    names = {j.name for j in schedule_mod.load_jobs()}
    gated = _gated()
    none = {j.name for j in schedule_mod.running_jobs(connected=frozenset())}
    assert none == names - {j.name for j in gated}, "a connector job ran with nothing connected"
    first = gated[0]
    one = {j.name for j in schedule_mod.running_jobs(connected=frozenset({first.connector}))}
    assert first.name in one, "connecting the connector did not bring its job back"


def test_the_schedule_the_screen_reads_omits_it(db_conn, tmp_path, monkeypatch):
    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "jobs-token")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    monkeypatch.setattr(schedule_mod, "connected_slugs", lambda: frozenset())
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers["Authorization"] = "Bearer jobs-token"
    listed = {j["name"] for j in client.get("/api/v1/schedule").json()["jobs"]}
    assert not listed & {j.name for j in _gated()}, listed
    assert client.post(f"/api/v1/schedule/jobs/{_gated()[0].name}/run").status_code == 404


def test_the_clock_writes_no_run_for_it_at_its_own_due_minute(db_conn, monkeypatch):
    from core.jobs.scheduler import daemon as daemon_mod
    from core.types import now_ms

    monkeypatch.setattr(schedule_mod, "connected_slugs", lambda: frozenset())
    conn = db_conn
    for job in _gated():
        moment = schedule_mod.previous_due(job, now_ms()) + 60_000
        asyncio.run(daemon_mod.tick(conn, schedule_mod.running_jobs([job]), now=moment,
                                    last_beat_ms=None, loop=SCHEDULER_LOOP))
        assert conn.execute("SELECT COUNT(*) FROM job_runs WHERE job = ?",
                            (job.name,)).fetchone()[0] == 0, f"{job.name} ran unconnected"


def test_the_command_line_refuses_it_too(db_conn, monkeypatch, capsys):
    """`openassist schedule run <job>` reads the same running schedule the clock does."""
    import argparse

    from core.cli.owner import _cmd_schedule

    monkeypatch.setattr(schedule_mod, "connected_slugs", lambda: frozenset())
    job = _gated()[0]
    code = _cmd_schedule(argparse.Namespace(action="run", job=job.name, limit=10))
    assert code == 2
    assert "not connected" in capsys.readouterr().err
    assert db_conn.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0] == 0


def test_an_unreachable_credentials_process_is_said_cached_and_recovered(monkeypatch, caplog):
    """Unknown is not connected, and it is said: one line when credentials stops answering."""
    from core.clients import hostd as hostd_client

    asked: list[str] = []

    def down(path, **kw):
        asked.append(path)
        raise hostd_client.HostdUnavailable("connection refused")

    schedule_mod._forget_connections()
    monkeypatch.setattr(hostd_client, "fetch_json", down)
    with caplog.at_level("WARNING"):
        assert schedule_mod.connected_slugs() == frozenset()
        assert schedule_mod.connected_slugs() == frozenset()
    assert len(asked) == 1, "credentials was asked again inside the TTL"
    state = schedule_mod.connections()
    assert state["connections"] == "unreachable" and state["connections_read_ms"]
    assert any("cannot say" in r.getMessage() for r in caplog.records)

    schedule_mod._forget_connections()
    monkeypatch.setattr(hostd_client, "fetch_json",
                        lambda path, **kw: {"connectors": {"google": {"connected": True}}})
    schedule_mod._CONNECTIONS["state"] = "unreachable"
    with caplog.at_level("WARNING"):
        assert schedule_mod.connected_slugs() == frozenset({"google"})
    assert schedule_mod.connections()["connections"] == "ok"
    assert any("answers again" in r.getMessage() for r in caplog.records)
    schedule_mod._forget_connections()


def test_the_schedule_read_says_why_a_connector_job_is_absent(db_conn, tmp_path, monkeypatch):
    from core.api import create_app
    from core.clients import hostd as hostd_client

    def down(path, **kw):
        raise hostd_client.HostdUnavailable("connection refused")

    schedule_mod._forget_connections()
    monkeypatch.setattr(hostd_client, "fetch_json", down)
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "jobs-token")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers["Authorization"] = "Bearer jobs-token"
    body = client.get("/api/v1/schedule").json()
    assert body["connections"] == "unreachable" and body["connections_read_ms"]
    schedule_mod._forget_connections()


def _press_then_sweep(db_conn, monkeypatch, job, *, listed):
    from core.jobs.scheduler import daemon as daemon_mod, queue as queue_mod

    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)
    monkeypatch.setattr(schedule_mod, "connected_slugs", lambda: frozenset({job.connector}))
    run_id, _when = queue_mod.start_now(db_conn, job.name, tapped=True)
    # the connector drops, or the job is removed, between the press and the sweep
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: listed)
    asyncio.run(daemon_mod._run_what_was_pressed(db_conn, [], lambda *_a: None, loop=SCHEDULER_LOOP))
    return db_conn.execute("SELECT status, reason FROM job_runs WHERE id = ?",
                           (run_id,)).fetchone()


def test_a_pressed_job_whose_connector_dropped_is_skipped_with_the_honest_reason(
        db_conn, monkeypatch):
    job = _gated()[0]
    row = _press_then_sweep(db_conn, monkeypatch, job, listed=schedule_mod.load_jobs())
    assert row["status"] == "skipped"
    assert job.connector in row["reason"] and "not connected" in row["reason"]
    assert "no longer in the schedule" not in row["reason"]


def test_a_pressed_job_that_really_left_the_schedule_keeps_its_sentence(db_conn, monkeypatch):
    job = _gated()[0]
    row = _press_then_sweep(db_conn, monkeypatch, job,
                            listed=[j for j in schedule_mod.load_jobs() if j.name != job.name])
    assert row["status"] == "failed"
    assert row["reason"] == "this job is no longer in the schedule"
