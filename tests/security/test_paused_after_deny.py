"""A Deny whose run could not be carried on leaves the run paused on the call the deny skipped. That
card is decided, so it is no pending row, and the badge and the Approvals page read 0 for a run
that waits on the owner's second Deny. `paused_after_deny_ids` finds exactly the runs
`_deny_again` would carry on, the badge counts them and `GET /approvals?state=paused` lists them.
"""

from __future__ import annotations

import pytest

from core.agent.loop import replay as replay_mod
from core.security import approvals as approvals_mod
from core.views.surfaces import activity
from core.types import now_ms
from tests.doubles import fresh_db
from tests.security.test_edit_before_approve import _paused_run


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def _denied(conn, trace="trace-edit", *, skipped=True, done=False, span="toolu_edit", status="needs_approval", decision="denied") -> int:
    """The state a failed Deny leaves: the card decided, the run still paused, the checkpoint saying the held call was skipped and not yet carried on."""
    approval_id = _paused_run(conn, trace)
    conn.execute("UPDATE approvals SET decided_at = ?, decision = ?, decided_by = 'owner' WHERE id = ?", (now_ms(), decision, approval_id))
    conn.execute("UPDATE runs SET status = ? WHERE trace_id = ?", (status, trace))
    replay_mod.checkpoint(conn, trace, "pending_approval", {"approval_id": approval_id, "span_id": span, "skipped": skipped, "done": done})
    conn.commit()
    return approval_id


def test_a_run_left_paused_by_a_failed_deny_is_found_counted_and_listed(conn):
    before = activity.counts(conn)["needs_you"]
    approval_id = _denied(conn)
    assert approvals_mod.paused_after_deny_ids(conn) == [approval_id]
    assert approvals_mod.pending_approvals(conn) == [], "it is decided, so the queue does not hold it"
    assert activity.counts(conn)["approvals"] == 1 and activity.counts(conn)["needs_you"] == before + 1
    [row] = approvals_mod.paused_after_deny(conn)
    assert row["id"] == approval_id and row["decision"] == "denied" and row["trace_id"] == "trace-edit"


@pytest.mark.parametrize("fix", [
    dict(done=True), dict(skipped=False), dict(span="toolu_other"), dict(status="ok"), dict(status="running"), dict(decision="approved"), dict(decision="expired"),
], ids=["carried-on", "not-skipped", "another-span", "run-finished", "run-going", "approved", "expired"])
def test_a_deny_a_second_tap_would_refuse_is_not_counted(conn, fix):
    _denied(conn, **fix)
    assert approvals_mod.paused_after_deny_ids(conn) == []
    assert activity.counts(conn)["approvals"] == 0


def test_the_badge_adds_it_to_the_cards_waiting_and_the_page_keeps_the_two_apart(conn):
    waiting = _paused_run(conn, "trace-live")
    stuck = _denied(conn, "trace-stuck")
    assert [r["id"] for r in approvals_mod.pending_approvals(conn)] == [waiting]
    assert approvals_mod.paused_after_deny_ids(conn) == [stuck]
    assert activity.counts(conn)["approvals"] == 2


def test_the_route_lists_them_under_state_paused(conn, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "paused-test-token")
    auth = {"Authorization": "Bearer paused-test-token"}
    approval_id = _denied(conn)
    conn.commit()
    client = TestClient(create_app(tmp_path / "openassist.db"))
    got = client.get("/api/v1/approvals?state=paused", headers=auth)
    assert got.status_code == 200, got.text
    assert [r["id"] for r in got.json()] == [approval_id]
    assert client.get("/api/v1/approvals", headers=auth).json() == [], "the queue itself is still empty"
