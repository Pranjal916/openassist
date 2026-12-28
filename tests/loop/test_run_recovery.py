"""A turn that outlives a restart: closed when its process is gone, and answered in its thread."""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time

import pytest

from core import runtime
from core.cell.app import _sweep_this_role
from core.clients import cell as cell_client
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.agent.loop import reap as reap_mod
from core.agent.loop import run as run_mod
from core.agent.loop import relay as relay_mod
from core.agent.loop.outcome import RunOutcome, RunRequest
from core.memory.app import unanswered
from core.sessions import store as sessions_mod
from core.agent.subagents import follower as follower_mod
from core.agent.subagents import tasks as subagents
from core.types import Caps, now_ms
from tests.doubles import fresh_db, use_scripted_model

HOUR = 3_600_000


@pytest.fixture
def door(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_CELL_URL", raising=False)
    conn = fresh_db(tmp_path / "test.db")
    yield tmp_path / "test.db", conn
    conn.close()


def _asked(conn, session="s1"):
    """A conversation that ends on the owner's question; returns the question's message id."""
    conn.execute("INSERT INTO sessions (id, ns, created_ms, updated_ms, attribution) "
                 "VALUES (?, 'work', ?, ?, 'unverified')", (session, now_ms(), now_ms()))
    return sessions_mod.append(conn, session, "user", "what is due?").id


def _run(conn, trace, status, *, session="s1", age=0, ended=None, output="", anchor=None, cap=None):
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, ended_ts, status, output, "
        "conversation_id, anchor_message_id, cap_max_wall_s) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (trace, "ask", "work", "cheap", "test", now_ms() - age, ended, status, output,
         session, anchor, cap))
    conn.commit()


def _status(conn, trace):
    return conn.execute("SELECT status FROM runs WHERE trace_id = ?", (trace,)).fetchone()["status"]


def _head(conn, session="s1"):
    return conn.execute("SELECT head_id FROM sessions WHERE id = ?", (session,)).fetchone()[0]


def _answers(conn, session="s1"):
    return [(r["content"], r["status"]) for r in conn.execute(
        "SELECT content, status FROM messages WHERE session_id = ? AND role = 'assistant'",
        (session,))]


def test_a_queued_turn_with_nothing_in_front_of_it_is_closed(door):
    _, conn = door
    _asked(conn)
    _run(conn, "q1", "queued", age=2 * HOUR)
    assert reap_mod.reap_runs(conn) == ["q1"]
    assert _status(conn, "q1") == "abandoned"


def test_a_queued_turn_waiting_behind_a_live_one_is_left_alone(door):
    _, conn = door
    _asked(conn)
    _run(conn, "front", "running", age=2 * HOUR, cap=4 * 3600)
    _run(conn, "q1", "queued", age=2 * HOUR)
    assert reap_mod.reap_runs(conn) == []
    assert _status(conn, "q1") == "queued"


def _silent_room(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(time, "sleep", lambda s: clock.update(now=clock["now"] + s))


def test_a_room_silent_past_the_cap_does_not_leave_the_turn_running(door, monkeypatch):
    db_path, conn = door
    _asked(conn)
    _run(conn, "t1", "running", age=HOUR, cap=1800)
    _silent_room(monkeypatch)
    status, output = relay_mod._wait_for_an_ending(db_path, "t1")
    assert (status, _status(conn, "t1")) == ("abandoned", "abandoned")
    assert output == relay_mod._SILENT
    assert _answers(conn) == [], "the door's finish writes the thread, not the reaper"


def test_a_stop_on_a_turn_nobody_is_running_ends_it_cancelled(door, monkeypatch):
    db_path, conn = door
    _asked(conn)
    _run(conn, "t1", "running", age=HOUR, cap=1800)
    conn.execute("UPDATE runs SET cancel_requested_ms = ? WHERE trace_id = 't1'", (now_ms(),))
    conn.commit()
    _silent_room(monkeypatch)
    assert relay_mod._wait_for_an_ending(db_path, "t1")[0] == "cancelled"
    assert _status(conn, "t1") == "cancelled"


def _as_the_room(monkeypatch):
    monkeypatch.setenv(runtime.ROLE_ENV, "agent")
    runtime.mark_service()
    return runtime.process_started_ms() - 60_000


def test_a_restarted_room_closes_the_turns_it_held_and_leaves_the_thread_to_the_door(door, monkeypatch):
    _, conn = door
    _asked(conn)
    try:
        before = _as_the_room(monkeypatch)
        _run(conn, "t1", "running", age=60_000)
        _run(conn, "t2", "queued", age=50_000)                       # the second message, waiting behind t1
        _asked(conn, "s2")
        _run(conn, "t3", "queued", age=40_000, session="s2")        # another conversation's, with a stop on it
        conn.execute("UPDATE runs SET cancel_requested_ms = ? WHERE trace_id = 't3'", (now_ms(),))
        conn.execute("INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms, "
                     "trace_id, writer) VALUES ('chat', 'q', ?, 'running', 1, ?, 't1', 'agent')",
                     (before, before))
        conn.commit()
        _sweep_this_role(conn)
    finally:
        monkeypatch.delenv(runtime.ROLE_ENV)
        runtime.mark_service()
    assert [_status(conn, t) for t in ("t1", "t2", "t3")] == ["abandoned", "abandoned", "cancelled"]
    assert conn.execute("SELECT output FROM runs WHERE trace_id = 't2'").fetchone()[0] == reap_mod.NEVER_STARTED
    assert _answers(conn) == []


def test_a_queued_turn_behind_a_run_the_room_still_owns_is_left_alone_at_its_boot(door, monkeypatch):
    _, conn = door
    _asked(conn)
    try:
        _as_the_room(monkeypatch)
        _run(conn, "t1", "running", age=1_000)
        _run(conn, "t2", "queued", age=500)
        assert reap_mod.reap_unstarted(conn) == []
    finally:
        monkeypatch.delenv(runtime.ROLE_ENV)
        runtime.mark_service()


def test_an_answer_finished_while_the_console_was_down_lands_in_its_thread_once(door):
    db_path, conn = door
    asked = _asked(conn)
    _run(conn, "done1", "ok", age=HOUR, ended=now_ms() - HOUR + 5, output="Friday", anchor=asked)
    assert subagents.on_door_boot(conn, db_path)["answered"] == ["done1"]
    assert _answers(conn) == [("Friday", "ok")]
    assert _head(conn) == conn.execute("SELECT id FROM messages WHERE role = 'assistant'").fetchone()[0]
    assert subagents.on_door_boot(conn, db_path)["answered"] == []
    assert _answers(conn) == [("Friday", "ok")]


def test_an_answer_older_than_the_catch_up_window_is_not_dug_up(door):
    db_path, conn = door
    _run_old = 10 * 24 * HOUR
    _asked(conn)
    _run(conn, "old1", "ok", age=_run_old, ended=now_ms() - _run_old + 5, output="Friday")
    assert subagents.on_door_boot(conn, db_path)["answered"] == []


def test_a_turn_still_running_in_the_room_is_followed_and_answered(door, monkeypatch):
    db_path, conn = door
    asked = _asked(conn)
    _run(conn, "live1", "running", age=60_000, anchor=asked)

    async def stream(trace_id, **_kw):
        yield "span", {"trace_id": trace_id}
        with contextlib.closing(migrations.connect(db_path)) as other, other:
            other.execute("UPDATE runs SET status = 'ok', ended_ts = ?, output = 'Friday' "
                          "WHERE trace_id = ?", (now_ms(), trace_id))
        yield "done", {"trace_id": trace_id, "status": "ok", "output": "Friday"}

    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://room.invalid")
    monkeypatch.setattr(cell_client, "stream_turn", stream)
    assert subagents.on_door_boot(conn, db_path)["followed"] == ["live1"]
    deadline = time.monotonic() + 30
    while not _answers(conn) and time.monotonic() < deadline:
        asyncio.run(asyncio.sleep(0.02))
    assert _answers(conn) == [("Friday", "ok")]


def test_a_question_with_a_run_is_never_called_unanswered(door):
    _, conn = door
    asked = _asked(conn)
    conn.execute("UPDATE messages SET created_ms = ?", (now_ms() - 2 * HOUR,))
    _run(conn, "r1", "ok", age=2 * HOUR, output="Friday", anchor=asked)
    assert unanswered.explain_unanswered(conn) == []
    assert _answers(conn) == []


def test_an_old_ending_hangs_under_its_own_question_and_never_takes_the_head(door):
    """The owner asked again after a turn that ended with no answer under it, and got one."""
    db_path, conn = door
    q1 = _asked(conn)
    _run(conn, "r1", "error", age=3 * HOUR, ended=now_ms() - 3 * HOUR + 5, output="the room did not take this turn", anchor=q1)
    q2 = sessions_mod.append(conn, "s1", "user", "and again?").id
    _run(conn, "r2", "ok", age=HOUR, ended=now_ms() - HOUR + 5, output="Friday", anchor=q2)
    a2 = sessions_mod.append(conn, "s1", "assistant", "Friday", trace_id="r2", status="ok").id
    assert subagents.on_door_boot(conn, db_path)["answered"] == ["r1"]
    assert conn.execute("SELECT parent_id FROM messages WHERE trace_id = 'r1'").fetchone()[0] == q1
    assert _head(conn) == a2


def test_a_turn_the_follower_and_the_boot_pass_both_reach_is_answered_once(door, monkeypatch):
    db_path, conn = door
    asked = _asked(conn)
    _run(conn, "d1", "ok", age=HOUR, ended=now_ms() - HOUR + 5, output="Friday", anchor=asked)
    real = sessions_mod.record_outcome

    def slowly(*args, **kwargs):
        time.sleep(0.2)                         # both writers have read "not answered" by now, unless one waits for the other
        return real(*args, **kwargs)

    monkeypatch.setattr(sessions_mod, "record_outcome", slowly)

    def write():
        with contextlib.closing(migrations.connect(db_path)) as own:
            follower_mod.answer_the_thread(own, RunOutcome("d1", "ok", "Friday"))

    writers = [threading.Thread(target=write) for _ in range(2)]
    for t in writers:
        t.start()
    for t in writers:
        t.join(timeout=30)
    assert _answers(conn) == [("Friday", "ok")]


def test_a_turn_closed_while_it_waited_is_not_reopened_when_the_room_starts_it(door):
    _, conn = door
    _asked(conn)
    _run(conn, "w1", "queued", age=2 * HOUR)
    _run(conn, "w2", "queued", age=2 * HOUR)
    assert reap_mod.close_run(conn, "w1", "gone", was="queued") == "abandoned"
    opened = [SqliteEventSink(conn).start_run(trace, "ask", "work", "cheap", "test", Caps(), now_ms()) for trace in ("w1", "w2")]
    assert (_status(conn, "w1"), _status(conn, "w2")) == ("abandoned", "running")
    assert opened == [False, True], "start_run says whether it opened the row"


def test_a_run_whose_row_was_closed_while_it_waited_executes_nothing(door, monkeypatch):
    _, conn = door
    use_scripted_model(monkeypatch, lambda: None)
    ran: list[int] = []

    async def executes(*args, **kwargs):
        ran.append(1)
        return "ok", "done", 1

    monkeypatch.setattr(run_mod, "execute_provider", executes)
    _asked(conn)
    _run(conn, "w1", "abandoned", output=reap_mod.NEVER_STARTED)
    outcome = asyncio.run(run_mod.execute_task(conn, RunRequest(text="tidy my notes", interactive=True, trace_id="w1")))
    assert ran == [] and (outcome.status, outcome.output) == ("abandoned", reap_mod.NEVER_STARTED)
    assert _status(conn, "w1") == "abandoned"


def test_a_queued_turn_that_starts_running_is_waited_for_by_its_own_cap_not_the_queued_rows(door, monkeypatch):
    """A queued row has no cap, so the patience read from it is 660 s."""
    db_path, conn = door
    _asked(conn)
    _run(conn, "t1", "queued", age=1_000)
    clock = {"now": 0.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])

    def sleeping(seconds):
        clock["now"] += seconds
        with contextlib.closing(migrations.connect(db_path)) as other, other:
            if clock["now"] >= 100:
                other.execute("UPDATE runs SET status = 'running', cap_max_wall_s = 1800 WHERE trace_id = 't1' AND status = 'queued'")
            if clock["now"] >= 1000:
                other.execute("UPDATE runs SET status = 'ok', output = 'Friday' WHERE trace_id = 't1' AND status = 'running'")

    monkeypatch.setattr(time, "sleep", sleeping)
    assert relay_mod._wait_for_an_ending(db_path, "t1") == ("ok", "Friday")


def test_a_question_whose_run_ended_long_ago_with_no_answer_is_still_explained(door):
    _, conn = door
    asked = _asked(conn)
    long_ago = 3 * 24 * HOUR
    conn.execute("UPDATE messages SET created_ms = ?", (now_ms() - long_ago,))
    _run(conn, "r1", "ok", age=long_ago, ended=now_ms() - long_ago + 5, output="Friday", anchor=asked)
    assert unanswered.explain_unanswered(conn) == ["s1"]


def test_a_turn_that_starts_in_the_instant_the_door_gives_up_is_waited_for_not_ended(door, monkeypatch):
    """The close finds nothing to close because the row began between the read and the write; the stream must not end `error` over a turn that is running."""
    db_path, conn = door
    _asked(conn)
    _run(conn, "t1", "queued", age=1_000)
    clock = {"now": 0.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    real = reap_mod.close_run

    def started_meanwhile(conn_, trace_id, reason, **kwargs):
        with contextlib.closing(migrations.connect(db_path)) as other, other:
            other.execute("UPDATE runs SET status = 'running', cap_max_wall_s = 1800 WHERE trace_id = ? AND status = 'queued'", (trace_id,))
        return real(conn_, trace_id, reason, **kwargs)

    def sleeping(seconds):
        clock["now"] += seconds
        if clock["now"] >= 1500:
            with contextlib.closing(migrations.connect(db_path)) as other, other:
                other.execute("UPDATE runs SET status = 'ok', output = 'Friday' WHERE trace_id = 't1' AND status = 'running'")

    monkeypatch.setattr(reap_mod, "close_run", started_meanwhile)
    monkeypatch.setattr(time, "sleep", sleeping)
    assert relay_mod._wait_for_an_ending(db_path, "t1") == ("ok", "Friday")
