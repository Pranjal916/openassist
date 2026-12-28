"""A parked run's `job_runs` occurrence closes with its run, in the same transaction."""

from __future__ import annotations

import pytest

from core.db import migrate as migrate_mod
from core.runs import cancel as cancel_mod
from core.security import approvals as approvals_mod
from core.types import now_ms
from tests.doubles import fresh_db

DAY = 24 * 3600 * 1000


@pytest.fixture()
def conn(tmp_path):
    c = fresh_db(tmp_path / "t.db")
    return c


def _parked(conn, trace_id: str, *, requested_at: int | None = None) -> int:
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace_id, "a task", "work", "cheap", "claude_code", now_ms(), "needs_approval"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, f"span-{trace_id}", "work", "Bash", "irreversible-needs-approval",
         "irreversible", requested_at if requested_at is not None else now_ms(),
         "rm -rf ~/scratch"))
    conn.commit()
    return int(cur.lastrowid)


def _occurrence(conn, trace_id: str) -> None:
    conn.execute(
        "INSERT INTO job_runs (job, scheduled_for, started_ts, status, trace_id) "
        "VALUES (?,?,?,?,?)",
        ("nightly", now_ms(), now_ms(), "needs_approval", trace_id))
    conn.commit()


def _occurrence_row(conn, trace_id: str):
    return conn.execute(
        "SELECT status, finished_ts, reason FROM job_runs WHERE trace_id = ?",
        (trace_id,)).fetchone()


def test_denying_a_parked_run_fails_its_job_occurrence(conn):
    """The deny: the run reads `refused`, the occurrence must not read `waiting`."""
    approval_id = _parked(conn, "trace-deny")
    _occurrence(conn, "trace-deny")

    assert approvals_mod.close_denied_run(conn, approval_id) == "trace-deny"

    row = _occurrence_row(conn, "trace-deny")
    assert row["status"] == "failed"
    assert row["finished_ts"] is not None, "a closed occurrence says when it closed"
    assert row["reason"], "a closed occurrence says why it closed"


def test_expiring_a_parked_run_fails_its_job_occurrence(conn):
    """The expiry: a card nobody decided within a day closes its still-parked run, and the occurrence with it."""
    approval_id = _parked(conn, "trace-expiry", requested_at=now_ms() - 2 * DAY)
    _occurrence(conn, "trace-expiry")

    assert approvals_mod.expire_stale(conn) == [approval_id]

    row = _occurrence_row(conn, "trace-expiry")
    assert row["status"] == "failed"
    assert row["finished_ts"] is not None


def test_stopping_a_parked_run_cancels_its_job_occurrence(conn):
    """The stop: `cancel.request` on a parked run ends the occurrence too, as `cancelled`."""
    _parked(conn, "trace-stop")
    _occurrence(conn, "trace-stop")

    cancel_mod.request(conn, "trace-stop", by="owner", reason="test")

    row = _occurrence_row(conn, "trace-stop")
    assert row["status"] == "cancelled"
    assert row["finished_ts"] is not None


class _Broke(RuntimeError):
    pass


@pytest.mark.parametrize("breaks", [None, "then", "settle_turn"])
def test_a_close_that_fails_part_way_leaves_the_run_and_its_occurrence_unchanged(
        conn, tmp_path, monkeypatch, breaks):
    """ONE TRANSACTION: the run's status, what `then()` writes."""
    from core.sessions import store as sessions_mod

    trace = "trace-atomic"
    _parked(conn, trace)
    _occurrence(conn, trace)

    def then(c):
        c.execute("UPDATE runs SET cancel_requested_by = 'the-then' WHERE trace_id = ?",
                  (trace,))
        if breaks == "then":
            raise _Broke("then")

    def settle_turn(*_a, **_k):
        raise _Broke("settle_turn")

    if breaks == "settle_turn":
        monkeypatch.setattr(sessions_mod, "settle_turn", settle_turn)
    if breaks is None:
        assert approvals_mod.close_paused_run(conn, trace, "stopped", "cancelled",
                                              then=then) == trace
    else:
        with pytest.raises(_Broke):
            approvals_mod.close_paused_run(conn, trace, "stopped", "cancelled", then=then)

    committed = migrate_mod.connect(tmp_path / "t.db")
    run = committed.execute("SELECT status, cancel_requested_by FROM runs WHERE trace_id = ?",
                            (trace,)).fetchone()
    occurrence = committed.execute("SELECT status FROM job_runs WHERE trace_id = ?",
                                   (trace,)).fetchone()
    got = (run["status"], run["cancel_requested_by"], occurrence["status"])
    committed.close()
    want = (("cancelled", "the-then", "cancelled") if breaks is None
            else ("needs_approval", None, "needs_approval"))
    assert got == want, f"with {breaks or 'nothing'} failing, committed (run, then, occurrence) = {got}"


def test_no_occurrence_means_no_write(conn):
    """The settlement is a no-op, not an error, when no occurrence is parked on the trace."""
    approval_id = _parked(conn, "trace-interactive")

    assert approvals_mod.close_denied_run(conn, approval_id) == "trace-interactive"
    assert conn.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0] == 0
