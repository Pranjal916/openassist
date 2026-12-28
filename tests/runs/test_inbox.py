"""The inbox of a running turn: a message sent while the agent works is taken by that run or starts a new one."""

from __future__ import annotations

import pytest

from core.db.events import SqliteEventSink
from core.agent.loop import replay as replay_mod
from core.runs import cancel as cancel_mod
from core.runs import inbox as inbox_mod
from core.types import Caps, now_ms
from tests.doubles import fresh_db

RUN = "t-run"


@pytest.fixture
def conn(tmp_path):
    db = fresh_db(tmp_path / "m.db")
    SqliteEventSink(db).start_run(RUN, "a task", "work", "cheap", "ollama", Caps(), now_ms())
    yield db
    db.close()


def _post(conn, text="hello", **kw):
    return inbox_mod.post(conn, RUN, "s1", text, **kw)


def test_a_message_to_a_running_turn_is_taken_in_order_as_one_batch(conn):
    for text in ("one", "two", "three"):
        assert _post(conn, text).status == inbox_mod.POSTED

    assert [s.text for s in inbox_mod.take(conn, RUN)] == ["one", "two", "three"]
    assert inbox_mod.take(conn, RUN) == [], "a row is taken once"


def test_the_same_client_message_is_one_row(conn):
    first = _post(conn, "once", client_msg_id="abc")
    again = _post(conn, "once", client_msg_id="abc")

    assert (first.status, again.status) == (inbox_mod.POSTED, inbox_mod.DUPLICATE) and first.id == again.id
    assert conn.execute("SELECT COUNT(*) FROM run_inbox").fetchone()[0] == 1


def test_a_run_that_is_not_running_takes_no_message(conn):
    conn.execute("UPDATE runs SET status = 'ok' WHERE trace_id = ?", (RUN,))
    assert _post(conn).status == inbox_mod.CLOSED
    assert conn.execute("SELECT COUNT(*) FROM run_inbox").fetchone()[0] == 0


def test_a_run_asked_to_stop_takes_no_message_so_the_owner_starts_the_next_one(conn):
    cancel_mod.request(conn, RUN, by="owner", reason="test")
    assert _post(conn).status == inbox_mod.CLOSED


def test_the_loop_cannot_close_an_inbox_with_a_row_waiting(conn):
    _post(conn)
    assert inbox_mod.close(conn, RUN) is False
    inbox_mod.take(conn, RUN)
    assert inbox_mod.close(conn, RUN) is True


def test_a_message_that_loses_the_race_with_the_close_is_refused_so_it_starts_a_new_run(conn):
    """Close first: the insert is refused. Insert first: the close fails and the loop reads it. Neither order loses the message."""
    assert inbox_mod.close(conn, RUN) is True
    assert _post(conn, "late").status == inbox_mod.CLOSED


def test_a_row_posted_before_the_close_is_read_by_the_loop_not_lost(conn):
    _post(conn, "early")
    assert inbox_mod.close(conn, RUN) is False
    assert [s.text for s in inbox_mod.take(conn, RUN)] == ["early"]
    assert inbox_mod.close(conn, RUN) is True


def test_a_run_that_ends_with_a_row_pending_hands_it_to_the_door(conn):
    _post(conn, "never read")
    conn.execute("UPDATE runs SET status = 'ok' WHERE trace_id = ?", (RUN,))

    assert _post(conn, "after the end").status == inbox_mod.CLOSED
    assert [s.text for s in inbox_mod.leftovers(conn, RUN)] == ["never read"]


def test_a_retry_is_found_in_whichever_run_of_the_conversation_took_it_and_keeps_what_the_first_got(conn):
    first = _post(conn, "once", client_msg_id="abc", trusted=False, message_id=7)
    conn.execute("UPDATE runs SET status = 'ok' WHERE trace_id = ?", (RUN,))

    found = inbox_mod.seen(conn, "s1", "abc")

    assert found is not None and found.id == first.id and found.trace_id == RUN and found.message_id == 7
    assert found.trusted is False, "a retry answered `trusted` when the first did not"
    assert inbox_mod.seen(conn, "another-session", "abc") is None
    assert inbox_mod.seen(conn, "s1", None) is None


def test_a_message_can_be_withdrawn_until_the_run_reads_it_and_not_after(conn):
    _post(conn, "mine", message_id=5)
    _post(conn, "taken", message_id=6)
    assert inbox_mod.count(conn, RUN) == 2

    assert inbox_mod.withdraw(conn, "s1", 5) is True
    assert [s.text for s in inbox_mod.take(conn, RUN)] == ["taken"], "a withdrawn message was still read"
    assert inbox_mod.withdraw(conn, "s1", 6) is False, "a message the run had read was withdrawn"
    assert inbox_mod.withdraw(conn, "s1", 99) is False


def test_claiming_a_resume_reopens_the_inbox(conn):
    inbox_mod.close(conn, RUN)
    conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (RUN,))
    plan = replay_mod.ResumePlan(RUN, "local", "x", status="needs_approval", cancel_requested_ms=None)

    assert replay_mod.claim_resume(conn, plan) is True
    assert _post(conn).status == inbox_mod.POSTED
