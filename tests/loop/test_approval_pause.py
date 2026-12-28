"""Hold when someone can answer."""

from __future__ import annotations

import pytest

from core.agent.loop import replay as replay_mod
from core.agent.loop import run as run_mod
from tests.doubles import fresh_db
from core.types import now_ms


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def _run_row(conn, trace_id: str, status: str = "running") -> None:
    """A run and the messages it had checkpointed when it stopped."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace_id, "tidy the note", "work", "hard", "ollama", now_ms(), status))
    replay_mod.checkpoint(conn, trace_id, "messages",
                          [{"role": "user", "content": "tidy the note"}])
    conn.commit()


def _gateway_held_a_call(conn, trace_id: str, *, tool="Bash", digest="git push origin main") -> int:
    """The row `audit.ingest` writes when the gateway answers need_approval."""
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, "toolu_01", "work", tool, "irreversible-needs-approval",
         f"tool {tool!r} is irreversible, and this machine pauses irreversible actions "
         "for a person",
         now_ms(), digest))
    conn.commit()
    return int(cur.lastrowid)


def test_an_interactive_cloud_turn_that_held_a_call_parks_instead_of_finishing_ok(conn):
    """THE DEFECT. The turn came back `ok` with an approval row nobody could act on."""
    trace = "trace-interactive"
    _run_row(conn, trace)
    # Another run's pending approval, to prove the lookup is scoped to THIS trace: a
    # conversation must not park because something else is waiting elsewhere.
    _gateway_held_a_call(conn, "trace-someone-else", tool="Write", digest="other")
    approval_id = _gateway_held_a_call(conn, trace)

    status, output = run_mod.park_if_paused(conn, trace, "ok", "I was about to push.")

    assert status == "needs_approval", 'an interactive run that stopped on an irreversible call must park'
    assert "approval" in output.lower()
    # The model's own words survive: they are the context for the tap.
    assert "I was about to push." in output

    pending = replay_mod.last_checkpoint(conn, trace, "pending_approval")
    assert pending is not None, "without a checkpoint plan_resume has nothing to resume"
    assert pending["approval_id"] == approval_id
    assert pending["tool"] == "Bash"
    assert pending["input_digest"] == "git push origin main", (
        "the digest shown to the human is the digest the resumed call must match")


def test_the_parked_run_is_resumable_only_after_a_human_decides(conn):
    """The checkpoint is a record of what was ASKED. It is not permission to do it."""
    trace = "trace-undecided"
    _run_row(conn, trace)
    approval_id = _gateway_held_a_call(conn, trace)
    run_mod.park_if_paused(conn, trace, "ok", "")
    conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (trace,))
    conn.commit()

    undecided = replay_mod.plan_resume(conn, trace)
    assert not undecided.resumable
    assert "not decided" in undecided.reason

    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved' WHERE id = ?",
                 (now_ms(), approval_id))
    conn.commit()

    decided = replay_mod.plan_resume(conn, trace)
    assert decided.resumable and decided.kind == "local"
    assert decided.pending_approval["approval_id"] == approval_id
    assert decided.messages, "the resume has no conversation to continue from"


def test_a_denied_call_does_not_resume(conn):
    """Continuing as though a denied action had happened is worse than stopping."""
    trace = "trace-denied"
    _run_row(conn, trace)
    approval_id = _gateway_held_a_call(conn, trace)
    run_mod.park_if_paused(conn, trace, "ok", "")
    conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (trace,))
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'denied' WHERE id = ?",
                 (now_ms(), approval_id))
    conn.commit()

    plan = replay_mod.plan_resume(conn, trace)
    assert not plan.resumable
    assert "denied" in plan.reason


def test_a_run_with_no_held_call_is_left_exactly_as_it_was(conn):
    """The common path must not learn a new way to fail."""
    trace = "trace-clean"
    _run_row(conn, trace)

    assert run_mod.park_if_paused(conn, trace, "ok", "done") == ("ok", "done")
    assert replay_mod.last_checkpoint(conn, trace, "pending_approval") is None


def test_a_run_that_failed_on_its_own_is_not_dressed_up_as_a_pause(conn):
    """A pause offers a tap that resumes."""
    trace = "trace-error"
    _run_row(conn, trace)
    _gateway_held_a_call(conn, trace)

    assert run_mod.park_if_paused(conn, trace, "error", "boom") == ("error", "boom")


def test_an_already_decided_approval_does_not_park_the_next_turn(conn):
    """A conversation whose earlier turn was approved must not pause forever on that same row."""
    trace = "trace-spent"
    _run_row(conn, trace)
    approval_id = _gateway_held_a_call(conn, trace)
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved' WHERE id = ?",
                 (now_ms(), approval_id))
    conn.commit()

    assert run_mod.park_if_paused(conn, trace, "ok", "carried on") == ("ok", "carried on")


