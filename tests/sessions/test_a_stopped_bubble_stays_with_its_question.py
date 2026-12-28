"""The bubble that says a run stopped or was lost belongs to the question that run answered."""

from __future__ import annotations

import pytest

from core.agent.loop import reap as reap_mod
from core.sessions import store as sessions_mod
from core.types import now_ms
from tests.doubles import fresh_db


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    c = fresh_db(tmp_path / "o.db")
    yield c
    c.close()


def _a_run_that_was_lost(conn, session_id, *, trace="t-lost", question="what is on today"):
    asked = sessions_mod.append(conn, session_id, "user", question)
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id, source, anchor_message_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (trace, question, "work", "cheap", "ollama", now_ms() - 60_000, "running", session_id, "chat", asked.id))
    conn.commit()
    return asked


def _thread(conn, session_id) -> list[tuple[str, str]]:
    return [(m["role"], m["content"]) for m in sessions_mod.head_path(conn, session_id)]


def test_the_reapers_sentence_lands_before_a_question_asked_after_the_run_was_lost(conn):
    session = sessions_mod.create(conn, title="lost").id
    asked = _a_run_that_was_lost(conn, session)
    newer = sessions_mod.append(conn, session, "user", "are you there?")              # the owner types in the gap: the run's row is settled, so this is a new turn
    assert reap_mod.close_run(conn, "t-lost", "It stopped when the assistant restarted.", was="running") == "abandoned"

    thread = _thread(conn, session)
    assert thread == [("user", "what is on today"), ("assistant", "It stopped when the assistant restarted."), ("user", "are you there?")], thread
    assert sessions_mod.get(conn, session).head_id == newer.id, "the head moved onto the older question's bubble"
    stopped = conn.execute("SELECT parent_id FROM messages WHERE role = 'assistant' AND trace_id = 't-lost'").fetchone()
    assert stopped["parent_id"] == asked.id


def test_with_nothing_said_since_the_sentence_is_the_answer_and_the_head(conn):
    session = sessions_mod.create(conn, title="alone").id
    _a_run_that_was_lost(conn, session)
    reap_mod.close_run(conn, "t-lost", "It stopped when the assistant restarted.", was="running")
    assert _thread(conn, session) == [("user", "what is on today"), ("assistant", "It stopped when the assistant restarted.")]


def test_a_message_the_run_was_sent_while_it_ran_is_still_part_of_it(conn):
    """The run's own steers are its own rows (`kind='steer'`, its trace): the sentence follows them, as an answer always has."""
    session = sessions_mod.create(conn, title="steered").id
    _a_run_that_was_lost(conn, session)
    sessions_mod.append(conn, session, "user", "and the weather", trace_id="t-lost", kind="steer")
    reap_mod.close_run(conn, "t-lost", "It stopped when the assistant restarted.", was="running")
    assert [role for role, _ in _thread(conn, session)] == ["user", "user", "assistant"]


def test_a_finished_answer_the_door_writes_late_is_placed_the_same_way(conn):
    session = sessions_mod.create(conn, title="late").id
    asked = _a_run_that_was_lost(conn, session)
    sessions_mod.append(conn, session, "user", "are you there?")
    sessions_mod.append_answer(conn, session, "Nothing on today.", trace_id="t-lost", status="ok", asked_id=asked.id)
    assert _thread(conn, session) == [("user", "what is on today"), ("assistant", "Nothing on today."), ("user", "are you there?")]


def test_the_reapers_sentence_is_plain(conn):
    """No process id, no "evidence": the owner reads this in their chat."""
    session = sessions_mod.create(conn, title="plain").id
    _a_run_that_was_lost(conn, session)
    past = now_ms() - 60_000
    conn.execute("INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms, trace_id, writer) VALUES ('chat', 'x', ?, 'running', 999999999, ?, 't-lost', NULL)", (past, past))
    conn.commit()
    assert reap_mod.reap_orphans(conn) == ["t-lost"]
    [(_, said)] = [m for m in _thread(conn, session) if m[0] == "assistant"]
    assert "pid" not in said and "evidence" not in said and "previous agent" not in said, said
    assert said.startswith("The assistant restarted or stopped while this was running"), said


def test_the_chats_bookkeeping_writes_the_ending_beside_the_question_the_turn_was_started_for(conn, monkeypatch):
    """The door's own write (`chat.turn`'s `bookkeeping`, which the relay calls once a lost room's row settles): the owner asked again in the gap."""
    from concurrent.futures import Future

    from core import chat as chat_mod
    from core.db import migrate as migrations
    from core.agent.loop.outcome import RunOutcome

    path = conn.execute("PRAGMA database_list").fetchone()["file"]
    launched = {}

    def launch(db_path, request, **kwargs):
        launched.update(request=request, finish=kwargs["finish"])
        return Future()

    monkeypatch.setattr(chat_mod.cell_client, "configured", lambda: False)
    monkeypatch.setattr(chat_mod.runbus_mod, "launch", launch)
    session = sessions_mod.create(conn, title="c")
    chat_mod.turn(conn, None, session, "do it", picked={}, source="chat", kind="chat", label="chat", answer_text=lambda _c, outcome: outcome.output)
    trace = launched["request"].trace_id
    newer = sessions_mod.append(conn, session.id, "user", "hello?")

    work = migrations.connect(path)
    try:
        launched["finish"](work, RunOutcome(trace, "abandoned", "It stopped when the assistant restarted."))
    finally:
        work.close()

    assert _thread(conn, session.id) == [("user", "do it"), ("assistant", "It stopped when the assistant restarted."), ("user", "hello?")]
    assert sessions_mod.get(conn, session.id).head_id == newer.id
