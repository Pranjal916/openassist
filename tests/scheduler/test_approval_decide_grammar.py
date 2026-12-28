"""`POST /api/v1/approvals/{id}/decide` gains the stated-decision spelling (item 9)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.types import now_ms
from tests.doubles import shown
from tests.doubles import fresh_db

TOKEN = "decide-grammar-test-token"


@pytest.fixture
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    yield client, conn
    conn.close()


def _auth():
    return {"Authorization": f"Bearer {TOKEN}"}


def _parked(conn, trace_id: str = "trace-grammar") -> int:
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace_id, "a task", "work", "cheap", "claude_code", now_ms(), "needs_approval"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, f"span-{trace_id}", "work", "Bash", "irreversible-needs-approval",
         "irreversible", now_ms(), "rm -rf ~/scratch"))
    conn.commit()
    return int(cur.lastrowid)


def test_bare_body_still_refuses_to_guess(wired):
    """THE PIN for item 9's third clause."""
    client, conn = wired
    approval_id = _parked(conn)

    resp = client.post(f"/api/v1/approvals/{approval_id}/decide", json={}, headers=_auth())
    assert resp.status_code == 400
    body = resp.json()
    assert body["error"] == "no_decision"
    assert "hint" in body

    row = conn.execute("SELECT decided_at FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decided_at"] is None, "a refused request must not have decided anything"


def test_a_nonsense_decision_string_is_refused(wired):
    client, conn = wired
    approval_id = _parked(conn)
    resp = client.post(f"/api/v1/approvals/{approval_id}/decide",
                       json={"decision": "sure whatever"}, headers=_auth())
    assert resp.status_code == 400


def test_the_new_decision_spelling_is_accepted(wired):
    client, conn = wired
    approval_id = _parked(conn)
    resp = client.post(f"/api/v1/approvals/{approval_id}/decide",
                       json={"decision": "deny", "reason": "not today"}, headers=_auth())
    assert resp.status_code == 200
    assert resp.json()["decision"] == "denied"
    row = conn.execute("SELECT decision, decided_via FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decision"] == "denied"
    assert row["decided_via"] == "single"
    run = conn.execute("SELECT output FROM runs WHERE trace_id = 'trace-grammar'").fetchone()
    assert "not today" in run["output"]


def test_the_legacy_boolean_still_works(wired):
    """The CLI (`core/cli/runs.py`) still sends `{"approve": bool}` — this must keep deciding correctly, unchanged."""
    client, conn = wired
    approval_id = _parked(conn)
    resp = client.post(f"/api/v1/approvals/{approval_id}/decide",
                       json={"content_sha256": shown(client, approval_id), "approve": True}, headers=_auth())
    assert resp.status_code == 200
    assert resp.json()["decision"] == "approved"


def test_the_legacy_boolean_is_type_checked_not_truthy(wired):
    """`{"approve": "no"}` is a TRUTHY string, and the old bug treated it as approval."""
    client, conn = wired
    approval_id = _parked(conn)
    resp = client.post(f"/api/v1/approvals/{approval_id}/decide",
                       json={"approve": "no"}, headers=_auth())
    assert resp.status_code == 400
    row = conn.execute("SELECT decided_at FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decided_at"] is None


def test_decided_reason_lands_on_the_row_via_the_singular_route(wired):
    """Fix-pass item 5: migration 055's `decided_reason`."""
    client, conn = wired
    approval_id = _parked(conn)

    resp = client.post(f"/api/v1/approvals/{approval_id}/decide",
                       json={"decision": "deny", "reason": "not today"}, headers=_auth())
    assert resp.status_code == 200

    row = conn.execute("SELECT decided_reason FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decided_reason"] == "not today"
    # Both readers agree: the run's own output still carries it too.
    run = conn.execute("SELECT output FROM runs WHERE trace_id = 'trace-grammar'").fetchone()
    assert "not today" in run["output"]


def test_decided_reason_lands_even_with_no_run_to_close(wired):
    """The shape `close_denied_run` cannot help: an approval whose trace never got a run row."""
    client, conn = wired
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        ("trace-no-run", "span-no-run", "work", "Bash", "irreversible-needs-approval",
         "irreversible", now_ms(), "d"))
    conn.commit()
    approval_id = int(conn.execute(
        "SELECT id FROM approvals WHERE trace_id = 'trace-no-run'").fetchone()[0])

    resp = client.post(f"/api/v1/approvals/{approval_id}/decide",
                       json={"decision": "deny", "reason": "no run behind this one"},
                       headers=_auth())
    assert resp.status_code == 200

    row = conn.execute("SELECT decided_reason FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decided_reason"] == "no run behind this one"


def test_reason_must_be_a_bounded_string(wired):
    client, conn = wired
    approval_id = _parked(conn)

    non_string = client.post(f"/api/v1/approvals/{approval_id}/decide",
                             json={"decision": "deny", "reason": 12345}, headers=_auth())
    assert non_string.status_code == 400

    too_long = client.post(f"/api/v1/approvals/{approval_id}/decide",
                           json={"decision": "deny", "reason": "x" * 501}, headers=_auth())
    assert too_long.status_code == 400

    row = conn.execute("SELECT decided_at FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decided_at"] is None


def test_an_approved_task_run_card_starts_the_task(wired, monkeypatch):
    """Approving a TASK:run card IS the run — there is no run to resume, the run is what approving creates."""
    client, conn = wired
    from core.security import audit as audit_mod
    from core.jobs.scheduler.job import Job

    job = Job(box="console", name="weekly_roundup", task="Say what changed.", every="day", at="07:00",
              tz="America/Los_Angeles", ns="work", manual_approve=True)
    approval_id = audit_mod.file_task_run(conn, job=job)
    assert approval_id

    started = []
    monkeypatch.setattr("core.jobs.scheduler.queue.start_now",
                        lambda c, name, **kw: (started.append(name) or (41, 1)))
    out = client.post(f"/api/v1/approvals/{approval_id}/decide", headers=_auth(),
                      json={"content_sha256": shown(client, approval_id), "decision": "approve"}).json()
    assert started == ["weekly_roundup"]
    # QUEUED, not running: the press leaves a row and the clock runs it.
    assert out["status"] == "queued"
    assert "occurrence 41" in out["output"]
    assert "queued" in out["output"], out["output"]


def test_a_denied_task_run_card_starts_nothing(wired, monkeypatch):
    client, conn = wired
    from core.security import audit as audit_mod
    from core.jobs.scheduler.job import Job

    job = Job(box="console", name="weekly_roundup", task="Say what changed.", every="day", at="07:00",
              tz="America/Los_Angeles", ns="work", manual_approve=True)
    approval_id = audit_mod.file_task_run(conn, job=job)

    monkeypatch.setattr(
        "core.jobs.scheduler.queue.start_now",
        lambda c, name, **kw: (_ for _ in ()).throw(AssertionError("denial ran the task")))
    out = client.post(f"/api/v1/approvals/{approval_id}/decide", headers=_auth(),
                      json={"decision": "deny"}).json()
    assert out["decision"] == "denied"
