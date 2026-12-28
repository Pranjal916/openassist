"""A message the owner sent a running turn is never left saying "Sent" after the run that held it has ended."""

from __future__ import annotations

import pytest

from core.db.events import SqliteEventSink
from core.agent.loop import reap as reap_mod
from core.agent.loop import relay as relay_mod
from core.agent.loop import runbus as runbus_mod
from core.agent.loop.outcome import RunOutcome, RunRequest
from core.runs import inbox as inbox_mod
from core.sessions import store as sessions_mod
from core.types import Caps, now_ms
from tests.doubles import fresh_db

RUN = "t-held"


@pytest.fixture
def held(tmp_path, monkeypatch):
    """A conversation with a run going and a message sent to it that the run has not read."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    runbus_mod._reset_for_tests()
    conn = fresh_db(tmp_path / "m.db")
    session = sessions_mod.create(conn, title="t")
    asked = sessions_mod.append(conn, session.id, "user", "list the notes")
    SqliteEventSink(conn).start_run(RUN, "a task", "work", "cheap", "provider:ollama-local", Caps(), now_ms())
    conn.execute("UPDATE runs SET conversation_id = ?, anchor_message_id = ?, status = 'running' WHERE trace_id = ?", (session.id, asked.id, RUN))
    steer = sessions_mod.append(conn, session.id, "user", "only 2026", trace_id=RUN, kind="steer")
    assert inbox_mod.post(conn, RUN, session.id, "only 2026", message_id=steer.id).status == inbox_mod.POSTED
    conn.commit()
    yield conn, session, steer
    conn.close()


def _state(conn, session, steer) -> str | None:
    return next(m for m in sessions_mod.messages_of(conn, session.id) if m.id == steer.id).steer


def test_a_message_the_run_has_not_read_says_sent_and_one_it_has_says_read(held):
    conn, session, steer = held
    assert _state(conn, session, steer) == "sent"

    inbox_mod.take(conn, RUN)

    assert _state(conn, session, steer) == "read"


def test_a_resumed_leg_that_ends_with_a_message_unread_marks_it_not_delivered(held):
    conn, session, steer = held
    conn.execute("UPDATE runs SET status = 'cancelled' WHERE trace_id = ?", (RUN,))

    sessions_mod.record_outcome(conn, RUN, RunOutcome(RUN, "cancelled", "stopped by you"))

    assert _state(conn, session, steer) == "not_delivered"
    row = conn.execute("SELECT kind, trace_id FROM messages WHERE id = ?", (steer.id,)).fetchone()
    assert (row["kind"], row["trace_id"]) == (None, None), "an ordinary row of theirs, which a later run may be handed as the words they are"


def test_the_reaper_marks_what_was_sent_a_dead_run_not_delivered(held):
    conn, session, steer = held

    reap_mod.close_run(conn, RUN, "the process that ran it is gone", was="running")

    assert _state(conn, session, steer) == "not_delivered"


def test_a_crash_in_the_launch_marks_what_was_sent_not_delivered(held, monkeypatch, tmp_path):
    conn, session, steer = held
    conn.execute("UPDATE runs SET status = 'queued' WHERE trace_id = ?", (RUN,))
    conn.commit()

    async def crash(*_a, **_k):
        raise RuntimeError("the loop broke")

    import core.agent.loop.run as run_mod
    monkeypatch.setattr(run_mod, "execute_task", crash)
    future = runbus_mod.launch(tmp_path / "m.db", RunRequest(text="x", trace_id=RUN), conversation_id=session.id)
    with pytest.raises(RuntimeError):
        future.result(timeout=20)

    fresh = fresh_db_view(tmp_path / "m.db")
    try:
        assert next(m for m in sessions_mod.messages_of(fresh, session.id) if m.id == steer.id).steer == "not_delivered"
    finally:
        fresh.close()


def test_a_room_that_never_took_the_turn_marks_what_was_sent_not_delivered(held, tmp_path):
    conn, session, steer = held
    import concurrent.futures

    relay_mod._the_room_never_took_it(tmp_path / "m.db", RUN, RuntimeError("no room"), concurrent.futures.Future())

    fresh = fresh_db_view(tmp_path / "m.db")
    try:
        assert next(m for m in sessions_mod.messages_of(fresh, session.id) if m.id == steer.id).steer == "not_delivered"
    finally:
        fresh.close()


def fresh_db_view(path):
    from core.db import migrate as migrations
    return migrations.connect(path)


def test_a_turn_that_never_started_leaves_the_sentence_it_said_in_the_thread(held, tmp_path):
    """The refusal reached the tab in the `done` frame and the run's row, and nowhere the thread reads from."""
    import concurrent.futures

    from core.security import turn as turn_mod

    conn, session, _steer = held
    relay_mod._the_room_never_took_it(tmp_path / "m.db", RUN, turn_mod.MintUnavailable("no route to the sentinel"), concurrent.futures.Future())

    fresh = fresh_db_view(tmp_path / "m.db")
    try:
        said = [m for m in sessions_mod.messages_of(fresh, session.id) if m.role == "assistant"]
        assert len(said) == 1 and said[0].status == "error" and said[0].trace_id == RUN
        assert said[0].content.startswith("the sentinel could not be reached, so this turn did not run")
        assert fresh.execute("SELECT output FROM runs WHERE trace_id = ?", (RUN,)).fetchone()["output"] == said[0].content
    finally:
        fresh.close()


def test_a_job_that_never_started_has_no_thread_to_write_to(tmp_path, monkeypatch):
    """A scheduled occurrence belongs to no conversation: nothing is appended, and nothing fails."""
    import concurrent.futures

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    runbus_mod._reset_for_tests()
    conn = fresh_db(tmp_path / "j.db")
    SqliteEventSink(conn).start_run("t-job", "a task", "work", "cheap", "provider:ollama-local", Caps(), now_ms())
    conn.commit()
    conn.close()
    relay_mod._the_room_never_took_it(tmp_path / "j.db", "t-job", RuntimeError("no room"), concurrent.futures.Future())
    view = fresh_db_view(tmp_path / "j.db")
    try:
        assert view.execute("SELECT COUNT(*) AS n FROM messages").fetchone()["n"] == 0
        assert view.execute("SELECT status FROM runs WHERE trace_id = 't-job'").fetchone()["status"] == "error"
    finally:
        view.close()
