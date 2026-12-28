"""A pause bubble is written from the run's row AT THE WRITE."""

from __future__ import annotations

from concurrent.futures import Future

import pytest

from core.db.events import SqliteEventSink
from core.agent.loop.outcome import RunOutcome
from core.runs import cancel as cancel_mod
from core.sessions import store as sessions_mod
from core.db import migrate as migrations
from core.types import Caps, now_ms
from tests.doubles import fresh_db


@pytest.fixture()
def conn(tmp_path):
    return fresh_db(tmp_path / "t.db")


def _parked_run(conn, trace, conversation):
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "a task", "work", "cheap", "claude_code", Caps(), now_ms())
    sink.finish_run(trace, "needs_approval", now_ms(), "paused")
    sessions_mod.link_run(conn, trace, conversation, "chat")


def _bubbles(conn, trace):
    return [dict(r) for r in conn.execute(
        "SELECT content, status FROM messages WHERE trace_id = ? AND role = 'assistant'", (trace,))]


def test_a_stop_between_a_foreground_pause_and_its_bubble_leaves_a_closed_bubble(conn, monkeypatch):
    """`chat.turn`'s bookkeeping writes the pause bubble after the run parked."""
    from core import chat as chat_mod

    path = conn.execute("PRAGMA database_list").fetchone()["file"]
    launched = {}

    def launch(db_path, request, **kwargs):
        launched.update(request=request, finish=kwargs["finish"])
        return Future()

    monkeypatch.setattr(chat_mod.cell_client, "configured", lambda: False)
    monkeypatch.setattr(chat_mod.runbus_mod, "launch", launch)
    session = sessions_mod.create(conn, title="c")
    stops = []

    def text_then_stop(work_conn, outcome):
        other = migrations.connect(path)
        try:
            stops.append(cancel_mod.request(other, outcome.trace_id))
        finally:
            other.close()
        return "Paused: this needs your tap."

    chat_mod.turn(conn, None, session, "do it", picked={}, source="chat",
                  kind="chat", label="chat", answer_text=text_then_stop)
    trace = launched["request"].trace_id
    _parked_run(conn, trace, session.id)

    work = migrations.connect(path)
    try:
        launched["finish"](work, RunOutcome(trace, "needs_approval", "paused"))
    finally:
        work.close()

    assert stops, "the stop never landed in the gap, so nothing was tested"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?", (trace,)).fetchone()["status"] == "cancelled"
    bubbles = _bubbles(conn, trace)
    assert [b["status"] for b in bubbles] == ["cancelled"], bubbles
    assert "needs your tap" not in bubbles[0]["content"], bubbles


def test_a_stop_between_a_resumed_legs_read_of_its_bubble_and_the_fallback_append(conn, monkeypatch):
    """`record_outcome` writes a leg that parks again into its pause bubble and, when it finds none, appends one."""
    session = sessions_mod.create(conn, title="c")
    _parked_run(conn, "leg", session.id)
    path = conn.execute("PRAGMA database_list").fetchone()["file"]
    real, stops = sessions_mod.answer_in_place, []

    def search_then_stop(c, trace_id, content, status):
        found = real(c, trace_id, content, status)
        other = migrations.connect(path)
        try:
            stops.append(cancel_mod.request(other, trace_id))
        finally:
            other.close()
        return found

    monkeypatch.setattr(sessions_mod, "answer_in_place", search_then_stop)
    sessions_mod.record_outcome(conn, "leg", RunOutcome("leg", "needs_approval", "Paused again."))

    assert stops, "the stop never landed in the gap, so nothing was tested"
    bubbles = _bubbles(conn, "leg")
    assert [b["status"] for b in bubbles] == ["cancelled"], bubbles
    assert "Paused again" not in bubbles[0]["content"], bubbles


def test_a_pause_that_is_still_open_at_the_write_stays_an_open_bubble(conn):
    """The control: nothing closed the run, so the bubble is the pause the outcome says."""
    session = sessions_mod.create(conn, title="c")
    _parked_run(conn, "leg", session.id)
    sessions_mod.record_outcome(conn, "leg", RunOutcome("leg", "needs_approval", "Paused again."))
    assert _bubbles(conn, "leg") == [{"content": "Paused again.", "status": "needs_approval"}]


def test_a_plan_rejected_on_a_task_card_closes_the_card(conn):
    """A task's card is always written `needs_approval`, so closing a run held on its plan."""
    from core.security import approval_decide

    session = sessions_mod.create(conn, title="c")
    sink = SqliteEventSink(conn)
    sink.start_run("t", "a task", "work", "cheap", "claude_code", Caps(), now_ms())
    sink.finish_run("t", "needs_spec", now_ms(), "plan")
    sessions_mod.link_run(conn, "t", session.id, "chat")
    sessions_mod.append(conn, session.id, "assistant", "Background · a task · waiting for you",
                        trace_id="t", status="needs_approval", kind="subagent", leg=0)

    approval_decide.close_paused_run(conn, "t", "The plan was turned down.", "refused",
                                     parked=("needs_spec",))

    assert _bubbles(conn, "t") == [{"content": "The plan was turned down.", "status": "refused"}]
