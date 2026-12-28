"""A resumed leg takes its conversation's turn, as a first leg does."""

from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest

from core.db.events import SqliteEventSink
from core.agent.loop import resume as resume_mod
from core.agent.loop import run as run_mod
from core.agent.loop import runbus as runbus_mod
from core.sessions import store as sessions_mod
from core.types import Caps, now_ms
from tests.doubles import fresh_db


@pytest.fixture
def parked(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    runbus_mod._reset_for_tests()
    conn = fresh_db(tmp_path / "m.db")
    session = sessions_mod.create(conn, title="t").id
    SqliteEventSink(conn).start_run("t-resume", "a task", "work", "cheap", "provider:ollama-local", Caps(), now_ms())
    conn.execute("UPDATE runs SET conversation_id = ?, status = 'cancelled', ended_ts = ? WHERE trace_id = 't-resume'",
                 (session, now_ms()))
    conn.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES ('t-resume', 1, 'messages', ?, ?)",
                 (json.dumps([{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]), now_ms()))
    conn.commit()
    yield conn, session
    conn.close()


def _resume_in_a_thread(conn, ran: list) -> threading.Thread:
    async def leg(*_a, **_k):
        ran.append(time.monotonic())
        return "ok", "done", 0

    path = str(conn.execute("SELECT file FROM pragma_database_list WHERE name = 'main'").fetchone()[0])

    def go():
        from core.db import migrate as migrations
        own = migrations.connect(path)
        try:
            asyncio.run(resume_mod.resume_run(own, "t-resume"))
        finally:
            own.close()

    run_mod.execute_provider = leg
    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return thread


def test_a_resume_waits_for_the_turn_in_front_of_it_and_says_so(parked, monkeypatch):
    conn, session = parked
    monkeypatch.setattr(run_mod, "execute_provider", run_mod.execute_provider)
    in_front = runbus_mod.hold_conversation(session, "another-turn")
    assert in_front is not None
    ran: list = []

    thread = _resume_in_a_thread(conn, ran)
    time.sleep(0.6)

    assert ran == [], "the leg ran beside the turn in front of it"
    assert ("queued" in [name for name, _ in runbus_mod.backlog_of("t-resume")]), "a waiting leg says nothing"
    in_front.release()
    thread.join(timeout=10)
    assert not thread.is_alive() and len(ran) == 1, "the leg never ran once the conversation was free"
    freed = runbus_mod.hold_conversation(session, "next")
    assert freed is not None and freed is not runbus_mod.STOPPED_IN_QUEUE, "the leg did not let the conversation go"
    freed.release()


def test_a_resume_with_nobody_in_front_runs_at_once_and_lets_go(parked, monkeypatch):
    conn, session = parked
    monkeypatch.setattr(run_mod, "execute_provider", run_mod.execute_provider)
    ran: list = []

    thread = _resume_in_a_thread(conn, ran)
    thread.join(timeout=10)

    assert len(ran) == 1
    assert "queued" not in [name for name, _ in runbus_mod.backlog_of("t-resume")]
    lock = runbus_mod.hold_conversation(session, "next")
    assert lock is not None
    lock.release()
