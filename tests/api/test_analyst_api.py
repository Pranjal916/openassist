"""`GET /analyst/findings` serves what the job wrote."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.db import migrate as migrate_mod
from tests.jobs import analyst_kit
from tests.jobs.analyst_kit import drive, model, row

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")
AUTH = {"Authorization": "Bearer test-token-abc"}


@pytest.fixture(autouse=True)
def _a_clock_is_watching(monkeypatch):
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_VAULT_AUDIT_DIR", str(tmp_path / "vault"))
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return path


@pytest.fixture
def client(db):
    return TestClient(create_app(db), headers=AUTH)


@pytest.fixture
def conn(db):
    c = migrate_mod.connect(db)
    yield c
    c.close()


def test_before_any_run_the_state_is_none_and_nothing_is_invented(client):
    got = client.get("/api/v1/analyst/findings").json()
    assert got == {"state": "none", "run": None, "findings": [], "failure": None, "heartbeat_ms": None,
                   "counts": {"critical": 0, "warning": 0, "note": 0, "model_only": 0}}


def test_after_a_run_the_findings_come_back_in_tier_order_with_their_evidence_and_the_rule_source(client, conn):
    drive(conn, breaks=["x:1: broken"], decisions=[row(1), row(2, tool="bash", decision="deny", trace_id="L"),
                                                   row(3, tool="bash", decision="deny", trace_id="L")])
    got = client.get("/api/v1/analyst/findings").json()
    assert got["state"] == "done" and got["heartbeat_ms"] == analyst_kit.NOW
    tiers = [f["tier"] for f in got["findings"]]
    assert tiers == sorted(tiers, key=["critical", "warning", "note"].index)
    assert {"critical", "warning", "note"} <= set(tiers)
    critical = got["findings"][0]
    assert set(critical) == {"id", "rule", "what", "evidence", "tier", "suggested_action", "source", "page"}
    assert critical["source"] == "A" and critical["evidence"] and critical["rule"] == "chain-break"
    assert got["counts"]["critical"] == 1 and got["run"]["pages_sent"] == 1
    assert list(got["run"]["rows_read"]) == ["decisions", "vault_audit", "events", "job_runs", "approvals"]


def test_a_model_finding_is_served_with_source_b_and_counted_under_model_only_not_its_tier(client, conn):
    asker, _ = model({"what": "A read the rules let through.", "evidence": ["decisions:20261016:1"],
                      "tier": "warning", "suggested_action": "Check it."})
    drive(conn, decisions=[row(1)], asker=asker)
    got = client.get("/api/v1/analyst/findings").json()
    (b,) = [f for f in got["findings"] if f["source"] == "B"]
    assert (b["tier"], b["rule"], b["evidence"]) == ("warning", "model", ["decisions:20261016:1"])
    assert got["counts"] == {"critical": 0, "warning": 0, "note": 2, "model_only": 1}
    run = got["run"]
    assert (run["model"], run["box_kind"], run["phase_b"], run["b_kept"], run["b_lowered"]) == (
        "qwen2.5:14b", None, "ok", 1, 0)


def test_a_run_with_no_model_serves_why_phase_a_only_ran(client, conn):
    drive(conn)
    run = client.get("/api/v1/analyst/findings").json()["run"]
    assert run["phase_b"].startswith("unavailable: no model to ask") and (run["b_kept"], run["b_lowered"]) == (0, 0)


def test_a_finished_run_with_nothing_wrong_serves_the_all_clear_note_only(client, conn):
    drive(conn)
    got = client.get("/api/v1/analyst/findings").json()
    assert got["state"] == "done" and [f["rule"] for f in got["findings"]] == ["all-clear"]


def test_a_press_queues_the_job_and_answers_running_and_a_second_press_is_refused(client, conn):
    first = client.post("/api/v1/analyst/run")
    assert first.status_code == 200 and first.json()["state"] == "running" and first.json()["job"] == "analyst"
    queued = conn.execute("SELECT job, status, tapped FROM job_runs").fetchall()
    assert [tuple(r) for r in queued] == [("analyst", "queued", 1)]
    assert client.get("/api/v1/analyst/findings").json()["state"] == "running"
    second = client.post("/api/v1/analyst/run")
    assert second.status_code == 409 and conn.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0] == 1


def test_a_press_with_no_clock_to_run_it_is_refused(client, monkeypatch):
    monkeypatch.delenv("OPENASSIST_SCHEDULER")
    assert client.post("/api/v1/analyst/run").status_code == 409


def test_a_run_that_died_unfinished_reads_failed_and_keeps_the_last_good_findings(client, conn):
    drive(conn, breaks=["x:1: broken"])
    conn.execute("INSERT INTO analyst_runs (started_ms, state) VALUES (?, 'running')", (analyst_kit.NOW + 1,))
    conn.commit()
    got = client.get("/api/v1/analyst/findings").json()
    assert got["state"] == "failed" and got["failure"] == "the run did not finish"
    assert got["findings"] and got["run"]["finished_ms"] is not None


@pytest.mark.anonymous
def test_the_routes_need_the_bearer_and_take_no_other_verb(db):
    bare = TestClient(create_app(db))
    assert bare.get("/api/v1/analyst/findings").status_code == 401
    assert bare.post("/api/v1/analyst/run").status_code == 401
    authed = TestClient(create_app(db), headers=AUTH)
    for verb in ("post", "put", "patch", "delete"):
        assert getattr(authed, verb)("/api/v1/analyst/findings").status_code == 405
    for verb in ("get", "put", "patch", "delete"):
        assert getattr(authed, verb)("/api/v1/analyst/run").status_code == 405


def test_status_says_none_yet_before_any_run_and_invents_nothing(client):
    assert client.get("/api/v1/analyst/status").json() == {
        "run": None, "rows_read": {}, "findings": {"critical": 0, "warning": 0, "note": 0, "model_only": 0},
        "controls": {"state": "none", "when": None, "seeded": 0, "caught": 0, "of": 0, "missed": [],
                     "duration_ms": None},
        "contradicts_a": None}


def test_status_serves_the_last_run_its_rows_per_log_its_tiers_and_the_stored_controls_row(client, conn):
    drive(conn, breaks=["x:1: broken"], decisions=[row(1), row(2)])
    conn.execute("INSERT INTO analyst_controls (trace_id, run_ms, seeded, caught, total, missed, duration_ms) "
                 "VALUES ('c', ?, 3, 2, 3, '[\"chain-break\"]', 4200)", (analyst_kit.NOW,))
    conn.commit()
    got = client.get("/api/v1/analyst/status").json()
    assert got["controls"] == {"state": "failing", "when": analyst_kit.NOW, "seeded": 3, "caught": 2, "of": 3,
                               "missed": ["chain-break"], "duration_ms": 4200}
    assert got["run"]["started_ms"] == analyst_kit.NOW and got["run"]["duration_ms"] == 0
    assert got["rows_read"]["decisions"] == 2 and got["findings"]["critical"] == 1
    conn.execute("UPDATE analyst_controls SET caught = 3, missed = '[]'")
    conn.commit()
    assert client.get("/api/v1/analyst/status").json()["controls"]["state"] == "passing"


def test_the_contradicts_a_rate_is_the_lowered_share_of_the_models_findings(client, conn):
    drive(conn, decisions=[row(1)])
    conn.execute("UPDATE analyst_runs SET phase_b = 'ok', b_kept = 3, b_lowered = 1")
    conn.commit()
    assert client.get("/api/v1/analyst/status").json()["contradicts_a"] == 0.25
