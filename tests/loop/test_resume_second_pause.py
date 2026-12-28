"""A checkpointed loop resumed after a tap can stop for a human AGAIN, and says so."""

from __future__ import annotations

import asyncio

import pytest

from tests.doubles import fresh_db
from core.agent.loop import nudge as nudge_mod
from core.agent.loop import replay as replay_mod
from core.agent.loop import resume as resume_mod
from core.types import now_ms

TRACE = "t-second-pause"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def _file_card(conn, span: str, *, decided: bool) -> int:
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest, decided_at, decision) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (TRACE, span, "work", "Bash", "irreversible-needs-approval", "leaves the box",
         now_ms(), f"git push {span}", now_ms() if decided else None,
         "approved" if decided else None))
    conn.commit()
    return int(cur.lastrowid)


@pytest.fixture
def paused(conn):
    """A checkpointed loop parked on call one, whose tap has been approved."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (TRACE, "push twice", "work", "hard", "ollama", now_ms(), "needs_approval"))
    replay_mod.checkpoint(conn, TRACE, "messages", [{"role": "user", "content": "push twice"}])
    first = _file_card(conn, "toolu_one", decided=True)
    replay_mod.checkpoint(conn, TRACE, "pending_approval", {
        "span_id": "toolu_one", "tool": "Bash", "ns": "work", "cwd": "",
        "input_digest": "git push toolu_one", "input_sha256": "", "approval_id": first})
    conn.commit()
    assert replay_mod.plan_resume(conn, TRACE).kind == "local"
    return first


def _resume(conn, monkeypatch, leg):
    told: list[str] = []
    monkeypatch.setattr("core.agent.loop.run.execute_provider", leg)
    monkeypatch.setattr(nudge_mod, "about_pause",
                        lambda c, trace_id: told.append(trace_id) or "sent")
    outcome = asyncio.run(resume_mod.resume_run(conn, TRACE))
    return outcome, told


def test_a_dropped_challenged_call_is_withdrawn_not_parked(conn, paused, monkeypatch):
    """NEGATIVE CONTROL: an `ok` leg with an undecided card is not a second pause."""
    before = replay_mod.last_checkpoint(conn, TRACE, "pending_approval")

    async def leg(task, route, ctx, sink, **kwargs):
        _file_card(conn, "toolu_two", decided=False)
        return "ok", "dropped it", 2

    outcome, told = _resume(conn, monkeypatch, leg)

    assert outcome.status == "ok" and told == []
    assert replay_mod.last_checkpoint(conn, TRACE, "pending_approval") == before


def test_a_loop_that_pauses_itself_on_the_second_call_is_nudged(conn, paused, monkeypatch):
    async def leg(task, route, ctx, sink, **kwargs):
        _file_card(conn, "toolu_two", decided=False)
        return "needs_approval", "waiting on you", 2

    outcome, told = _resume(conn, monkeypatch, leg)

    assert outcome.status == "needs_approval" and told == [TRACE]


def test_a_failing_nudge_does_not_fail_the_resume(conn, paused, monkeypatch):
    """A nudge is never the record, so its failure must not fail the resume."""

    def boom(c, trace_id):
        raise RuntimeError("notification channel down")

    async def leg(task, route, ctx, sink, **kwargs):
        _file_card(conn, "toolu_two", decided=False)
        return "needs_approval", "waiting on you", 2

    monkeypatch.setattr("core.agent.loop.run.execute_provider", leg)
    monkeypatch.setattr(nudge_mod, "about_pause", boom)
    outcome = asyncio.run(resume_mod.resume_run(conn, TRACE))

    assert outcome.status == "needs_approval"


def test_a_resume_with_no_second_pause_writes_no_checkpoint_and_no_nudge(
        conn, paused, monkeypatch):
    """THE CONTROL: the fold is a pause's consequence, not something every resume does."""
    before = replay_mod.last_checkpoint(conn, TRACE, "pending_approval")

    async def leg(task, route, ctx, sink, **kwargs):
        return "ok", "all done", 2

    outcome, told = _resume(conn, monkeypatch, leg)

    assert outcome.status == "ok" and told == []
    assert replay_mod.last_checkpoint(conn, TRACE, "pending_approval") == before
    assert conn.execute("SELECT COUNT(*) FROM checkpoints WHERE trace_id = ? "
                        "AND kind = 'pending_approval'", (TRACE,)).fetchone()[0] == 1


@pytest.mark.parametrize("from_crash", [False, True])
def test_only_the_clocks_crash_recovery_resumes_unattended(conn, paused, monkeypatch,
                                                           from_crash):
    seen = {}

    async def leg(task, route, ctx, sink, **kwargs):
        seen.update(kwargs)
        return "ok", "done", 2

    monkeypatch.setattr("core.agent.loop.run.execute_provider", leg)
    asyncio.run(resume_mod.resume_run(conn, TRACE, from_crash=from_crash))

    assert seen.get("unattended", False) is from_crash
