"""`core.agent.loop.resume_retry`: what ends the retry of an approved run's resume."""

from __future__ import annotations

import sqlite3
import threading

import pytest

from core.clients.cell import CellRefused
from core.agent.loop import resume_retry
from core.sessions import store as sessions_mod
from tests.loop.test_approval_chain import _approve, _held, wired  # noqa: F401
from tests.loop.test_decide_leg import TRACE, _answered, _the_sentinel, _until

SPAN = "s1"


def _the_loop_with(monkeypatch, refusal: Exception) -> dict:
    """`resume_retry._loop` over a run that stays paused on its call, with every ask of the room answered by `refusal`. Returns what it did."""
    seen = {"asked": 0, "gave_up": 0}

    async def asked(*args, **kwargs):
        seen["asked"] += 1
        raise refusal

    monkeypatch.setattr(resume_retry.relay_mod, "resume_taken", asked)
    monkeypatch.setattr(resume_retry, "the_run_is_waiting", lambda conn, trace_id, span_id: True)
    monkeypatch.setattr(resume_retry, "_gave_up", lambda *a, **k: seen.__setitem__("gave_up", seen["gave_up"] + 1))
    monkeypatch.setattr(resume_retry.migrations, "connect", lambda path: sqlite3.connect(":memory:"))
    return seen


@pytest.mark.parametrize("status", [500, 502, 503, 504, 0])
def test_a_room_that_failed_to_answer_is_asked_again_until_the_waits_run_out(monkeypatch, status):
    """`post_resume` raises CellRefused for any HTTP error status and for a body that broke off (status 0)."""
    seen = _the_loop_with(monkeypatch, CellRefused("the room answered an error to a resume", status=status))

    resume_retry._loop("db", TRACE, SPAN, (0.0, 0.0, 0.0, 0.0))

    assert seen == {"asked": 4, "gave_up": 1}, f"a room's {status} ended the retry early or never ended it: {seen}"


def test_a_room_that_says_409_is_not_asked_again(monkeypatch):
    """A 409 is the agent's answer that it has nothing to continue: asked again it says the same, so the retry stops and the bubble stops promising one."""
    seen = _the_loop_with(monkeypatch, CellRefused("the room answered 409 to a resume", status=409))

    resume_retry._loop("db", TRACE, SPAN, (0.0, 0.0, 0.0, 0.0))

    assert seen == {"asked": 1, "gave_up": 1}, seen


def test_the_sentinel_refusing_to_mint_is_not_asked_again(monkeypatch):
    from core.security.turn import MintRefused

    seen = _the_loop_with(monkeypatch, MintRefused("the sentinel would not mint a capability"))

    resume_retry._loop("db", TRACE, SPAN, (0.0, 0.0, 0.0))

    assert seen == {"asked": 1, "gave_up": 1}, seen


def test_a_transient_room_error_is_carried_on_when_the_room_is_back(wired, monkeypatch):
    """The whole retry, not the loop alone: the sentinel was down for the tap."""
    from tests.loop.test_approval_chain import _leg_answers

    client, conn = wired
    session_id = sessions_mod.create(conn, title="room 503").id
    _, bubble, (card,) = _held(conn, session_id)
    up = threading.Event()
    _the_sentinel(monkeypatch, up=up, tried=[])
    monkeypatch.setattr(resume_retry, "WAITS_S", (0.05,) * 400)
    _leg_answers(monkeypatch, "carried on after the room's 503")
    assert _approve(client, card).json()["resumed"] is False

    real, answered = resume_retry.relay_mod.resume_taken, []

    async def flaky(*args, **kwargs):
        answered.append(1)
        if len(answered) <= 2:
            raise CellRefused("the room answered 503 to a resume: busy", status=503)
        return await real(*args, **kwargs)

    monkeypatch.setattr(resume_retry.relay_mod, "resume_taken", flaky)
    _until(lambda: len(answered) >= 3)                                        # two 503s, and the retry went on to a third ask
    up.set()
    _until(lambda: _answered(conn, bubble.id)["status"] == "ok")
    assert _answered(conn, bubble.id)["content"] == "carried on after the room's 503"


def _approved_and_paused(wired, monkeypatch):
    """A run paused on a card the owner approved, with no leg started for it: the sentinel was down for the tap."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="forged count").id
    _, bubble, (card,) = _held(conn, session_id)
    _the_sentinel(monkeypatch, up=threading.Event(), tried=[])
    monkeypatch.setattr(resume_retry, "WAITS_S", (30.0,))
    assert _approve(client, card).json()["resumed"] is False
    resume_retry.stop()                                                     # the tap's own retry thread: the boot is what is measured
    return conn, bubble


def test_a_resumed_count_the_room_wrote_as_text_is_a_run_nothing_resumes_and_raises_nothing(wired, monkeypatch):
    """The room mounts the database read-write, and SQLite keeps 'abc' in an INTEGER column as text."""
    from core.db import migrate as migrations

    conn, bubble = _approved_and_paused(wired, monkeypatch)
    span = conn.execute("SELECT span_id FROM approvals WHERE trace_id = ?", (TRACE,)).fetchone()["span_id"]
    assert resume_retry.the_run_is_waiting(conn, TRACE, span) is True, "the control is void: the approved, paused run is not waiting"

    conn.execute("UPDATE runs SET resumed_count = 'abc' WHERE trace_id = ?", (TRACE,))
    conn.commit()
    assert conn.execute("SELECT typeof(resumed_count) FROM runs WHERE trace_id = ?", (TRACE,)).fetchone()[0] == "text", "the control is void: the column kept a number"

    assert resume_retry.the_run_is_waiting(conn, TRACE, span) is False
    assert resume_retry.on_boot(conn, migrations.db_path(), waits=(0.0,)) == []
    assert _answered(conn, bubble.id)["status"] == "needs_approval"


@pytest.mark.parametrize("forged", ["abc", "", "1.5e", "9" * 5000, b"\xff"], ids=["text", "empty", "almost-a-float", "5000-digits", "bytes"])
def test_a_plan_for_a_run_with_a_resume_count_that_is_not_a_number_is_no_plan(wired, monkeypatch, forged):
    """The plan refuses it, as it refuses any row it cannot read, and says so; it never raises, whatever the room wrote."""
    from core.agent.loop import replay as replay_mod

    conn, _bubble = _approved_and_paused(wired, monkeypatch)
    conn.execute("UPDATE runs SET resumed_count = ? WHERE trace_id = ?", (forged, TRACE))
    conn.commit()

    plan = replay_mod.plan_resume(conn, TRACE)

    assert not plan.resumable and plan.kind == "none" and "resume count" in plan.reason, plan


def test_a_run_whose_plan_cannot_be_made_is_not_waiting_whatever_goes_wrong(monkeypatch):
    """Anything that stops `plan_resume` from answering is no decision: the retry's thread and the boot sweep both stand on this answer, and neither may die of it."""
    monkeypatch.setattr(resume_retry.approvals_mod, "approved_unresumed", lambda conn, trace_id: [{"span_id": SPAN}])

    def boom(conn, trace_id):
        raise ValueError("a row the room wrote")

    monkeypatch.setattr(resume_retry.replay_mod, "plan_resume", boom)

    assert resume_retry.the_run_is_waiting(sqlite3.connect(":memory:"), TRACE, SPAN) is False
