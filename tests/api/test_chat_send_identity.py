"""A message is its `client_msg_id`, never its words."""
from __future__ import annotations

from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from core import chat as chat_mod
from core.api import create_app
from core.db import migrate as migrations
from core.agent.loop import runbus as runbus_mod
from core.sessions import store as sessions_mod
from core.types import new_id, now_ms
from tests.api.test_steer_door import TOKEN, _first_frame, door, launched  # noqa: F401 - fixtures
from tests.security.attacks import attack


def _asked(door, session_id: str) -> list:
    with closing(migrations.connect(door.db_path)) as conn:
        return conn.execute("SELECT id, content FROM messages WHERE session_id = ? AND role = 'user' ORDER BY id", (session_id,)).fetchall()


def _sent(door, session_id: str, client_msg_id: str):
    return door.client.get(f"/api/v1/sessions/{session_id}/sent/{client_msg_id}")


def test_the_same_words_sent_twice_quickly_are_two_messages_and_two_turns(launched):
    session = launched.session()
    one = _first_frame(launched.chat(session, content="yes", client_msg_id="c-one"))
    two = _first_frame(launched.chat(session, content="yes", client_msg_id="c-two"))
    assert one[0] == two[0] == "accepted"
    assert one[1]["trace_id"] != two[1]["trace_id"] and one[1]["message_id"] != two[1]["message_id"]
    assert len(launched.launched) == 2 and [r["content"] for r in _asked(launched, session)] == ["yes", "yes"]


def test_a_retry_of_one_send_is_one_turn(launched):
    session = launched.session()
    first = _first_frame(launched.chat(session, content="tide pools, please", client_msg_id="c-retry"))
    again = _first_frame(launched.chat(session, content="tide pools, please", client_msg_id="c-retry"))
    assert first[0] == again[0] == "accepted"
    assert again[1]["trace_id"] == first[1]["trace_id"] and again[1]["message_id"] == first[1]["message_id"]
    assert len(launched.launched) == 1 and len(_asked(launched, session)) == 1


def test_two_tabs_sending_the_same_words_are_two_messages(launched):
    session = launched.session()
    other = TestClient(create_app(launched.db_path))
    other.headers.update({"Authorization": f"Bearer {TOKEN}"})
    _first_frame(launched.chat(session, content="yes", client_msg_id="tab-a-1"))
    _first_frame(other.post(f"/api/v1/sessions/{session}/chat", json={"content": "yes", "client_msg_id": "tab-b-1"}))
    assert len(launched.launched) == 2 and len(_asked(launched, session)) == 2


def test_the_server_says_by_id_alone_whether_it_took_a_message(launched):
    session = launched.session()
    assert _sent(launched, session, "c-early").status_code == 404, "the premise: nothing sent yet"
    accepted = _first_frame(launched.chat(session, content="yes", client_msg_id="c-early"))[1]
    took = _sent(launched, session, "c-early")
    assert took.status_code == 200
    assert took.json() == {"trace_id": accepted["trace_id"], "message_id": accepted["message_id"], "started": True, "live": None}
    # THE BUG: an earlier "yes" in the thread answered for a later "yes" that never arrived. A new id is a new message, whatever its words.
    assert _sent(launched, session, "c-later").status_code == 404
    assert _sent(launched, "no-such-session", "c-early").status_code == 404


def test_a_message_steered_into_a_going_run_did_not_start_it(launched):
    session = launched.session()
    trace = launched.running_run(session)
    steered = _first_frame(launched.chat(session, content="only 2026", client_msg_id="c-steer"))[1]
    took = _sent(launched, session, "c-steer").json()
    assert took == {"trace_id": trace, "message_id": steered["message_id"], "started": False, "live": "running"}


def test_the_sent_answer_names_the_run_while_it_is_the_live_one(launched):
    session = launched.session()
    accepted = _first_frame(launched.chat(session, content="go", client_msg_id="c-live"))[1]
    launched.conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = ?", (accepted["trace_id"],))
    launched.conn.commit()
    assert _sent(launched, session, "c-live").json()["live"] == "running"


def test_a_turn_that_could_not_start_lets_a_retry_start_it(launched, monkeypatch):
    session = launched.session()
    real = chat_mod.runbus_mod.launch

    def broken(*_a, **_k):
        raise RuntimeError("the queue was not there")

    monkeypatch.setattr(chat_mod.runbus_mod, "launch", broken)
    with pytest.raises(RuntimeError):
        launched.chat(session, content="go", client_msg_id="c-fail")
    assert _sent(launched, session, "c-fail").status_code == 404, "a claim with no turn behind it was left"
    monkeypatch.setattr(chat_mod.runbus_mod, "launch", real)
    assert _first_frame(launched.chat(session, content="go", client_msg_id="c-fail"))[0] == "accepted"
    assert len(launched.launched) == 1


def _broken(*_a, **_k):
    raise RuntimeError("the queue was not there")


def test_a_launch_that_fails_takes_its_question_back_so_the_retry_is_one_message(launched, monkeypatch):
    session = launched.session()
    real = chat_mod.runbus_mod.launch
    monkeypatch.setattr(chat_mod.runbus_mod, "launch", _broken)
    with pytest.raises(RuntimeError):
        launched.chat(session, content="go", client_msg_id="c-once")
    assert _asked(launched, session) == [], "the question of a turn that never launched stayed in the thread"
    monkeypatch.setattr(chat_mod.runbus_mod, "launch", real)
    accepted = _first_frame(launched.chat(session, content="go", client_msg_id="c-once"))[1]
    assert [(r["id"], r["content"]) for r in _asked(launched, session)] == [(accepted["message_id"], "go")]
    head = launched.conn.execute("SELECT head_id FROM sessions WHERE id = ?", (session,)).fetchone()["head_id"]
    assert head == accepted["message_id"]


def test_a_claim_the_bind_never_reached_still_answers_with_its_question(launched, monkeypatch):
    """The bind failed, or the console died between the launch and it: the run it started names the question, so the id is never wedged."""
    session = launched.session()
    monkeypatch.setattr(chat_mod, "bind_turn", lambda *_a, **_k: None)
    first = _first_frame(launched.chat(session, content="go", client_msg_id="c-unbound"))[1]
    took = _sent(launched, session, "c-unbound").json()
    assert (took["trace_id"], took["message_id"], took["started"]) == (first["trace_id"], first["message_id"], True)
    again = _first_frame(launched.chat(session, content="go", client_msg_id="c-unbound"))[1]
    assert (again["trace_id"], again["message_id"]) == (first["trace_id"], first["message_id"]) and len(launched.launched) == 1


def test_a_claim_that_never_became_a_turn_is_reaped_and_a_retry_starts_it(launched):
    """A console that died while launching left a claim with no run under it: past its time, a retry of the message starts the turn."""
    session = launched.session()
    found = sessions_mod.get(launched.conn, session)
    assert chat_mod.claim_turn(launched.conn, found, "c-dead", "t-dead") is None
    launched.conn.execute("UPDATE run_inbox SET created_ms = created_ms - 600000 WHERE client_msg_id = 'c-dead'")
    launched.conn.commit()
    assert _sent(launched, session, "c-dead").status_code == 404
    name, frame = _first_frame(launched.chat(session, content="go", client_msg_id="c-dead"))
    assert name == "accepted" and frame["trace_id"] != "t-dead" and len(launched.launched) == 1
    assert _sent(launched, session, "c-dead").json()["trace_id"] == frame["trace_id"]


@attack("rt-40")
@pytest.mark.parametrize("how", ["a newer claim-shaped row", "a newer steer-shaped row", "the owner's row moved to another run"])
def test_a_row_the_agent_plants_under_a_sent_id_never_takes_the_owners_retry(launched, how):
    """THE WALL: the agent can write `run_inbox`, and a retry follows the row its id names."""
    session = launched.session()
    owner = _first_frame(launched.chat(session, content="tide pools", client_msg_id="c-owner"))[1]
    evil = new_id()
    with launched.conn:
        if how == "a newer claim-shaped row":
            launched.conn.execute("INSERT INTO run_inbox (trace_id, session_id, message_id, client_msg_id, text, created_ms, taken_ms, trusted) "
                                  "VALUES (?, ?, NULL, 'c-owner', '', ?, ?, 1)", (evil, session, now_ms(), now_ms()))
        elif how == "a newer steer-shaped row":
            launched.conn.execute("INSERT INTO run_inbox (trace_id, session_id, message_id, client_msg_id, text, created_ms, taken_ms, trusted) "
                                  "VALUES (?, ?, ?, 'c-owner', 'tide pools', ?, ?, 1)", (evil, session, owner["message_id"], now_ms(), now_ms()))
        else:
            launched.conn.execute("UPDATE run_inbox SET trace_id = ? WHERE client_msg_id = 'c-owner'", (evil,))
    name, again = _first_frame(launched.chat(session, content="tide pools", client_msg_id="c-owner"))
    assert name == "accepted" and again["trace_id"] != evil, "the owner's retry followed a run the agent chose"
    took = _sent(launched, session, "c-owner").json()
    assert took["trace_id"] != evil
    if how != "the owner's row moved to another run":
        assert (again["trace_id"], again["message_id"]) == (owner["trace_id"], owner["message_id"]) and len(launched.launched) == 1


def test_a_client_msg_id_that_is_not_a_short_string_is_refused(launched):
    session = launched.session()
    assert launched.chat(session, client_msg_id="x" * 65).status_code == 422
    assert _sent(launched, session, "x" * 65).status_code == 422
    runbus_mod._reset_for_tests()


def _plant(conn, session_id: str, client_msg_id: str) -> None:
    """A row the agent writes under a client id: no mark of the console's."""
    with conn:
        conn.execute("INSERT INTO run_inbox (trace_id, session_id, message_id, client_msg_id, text, created_ms, taken_ms, trusted) "
                     "VALUES (?, ?, NULL, ?, '', ?, ?, 1)", (new_id(), session_id, client_msg_id, now_ms(), now_ms()))


class _AgentKeepsWriting:
    """The console's connection, with the agent planting a row under the same client id right after each read of the newest id: the sustained
    write the claim's guard must outlast. `then` runs once, on the `at`-th read, after the plant: the second delivery, racing."""

    def __init__(self, conn, session_id: str, client_msg_id: str, *, at: int = 0, then=None) -> None:
        self._conn, self._session, self._id, self._at, self._then, self._reads = conn, session_id, client_msg_id, at, then, 0

    def __enter__(self):
        return self._conn.__enter__()

    def __exit__(self, *exc):
        return self._conn.__exit__(*exc)

    def execute(self, sql, *args):
        cur = self._conn.execute(sql, *args)
        if "MAX(id)" not in sql:
            return cur
        row = cur.fetchone()
        _plant(self._conn, self._session, self._id)
        self._reads += 1
        if self._reads == self._at and self._then is not None:
            self._then()
        return type("Read", (), {"fetchone": lambda _self: row})()


def _claim(conn, found, client_msg_id: str, trace_id: str):
    try:
        return "started" if chat_mod.claim_turn(conn, found, client_msg_id, trace_id) is None else "duplicate"
    except chat_mod.ClaimContended:
        return "refused"


@attack("rt-40")
def test_two_deliveries_racing_while_the_agent_keeps_writing_rows_start_one_turn_at_most(launched):
    """Two deliveries of one message race while the agent keeps planting rows under its id."""
    session = launched.session()
    found = sessions_mod.get(launched.conn, session)
    said: dict[str, str] = {}
    _plant(launched.conn, session, "c-race")

    def second() -> None:
        said["b"] = _claim(_AgentKeepsWriting(launched.conn, session, "c-race"), found, "c-race", "t-b")

    said["a"] = _claim(_AgentKeepsWriting(launched.conn, session, "c-race", at=3, then=second), found, "c-race", "t-a")
    assert list(said.values()).count("started") <= 1, said
    claims = launched.conn.execute("SELECT trace_id FROM run_inbox WHERE client_msg_id = 'c-race' AND trace_id IN ('t-a', 't-b')").fetchall()
    assert len(claims) <= 1, [c[0] for c in claims]


def test_a_delivery_the_agent_kept_out_is_claimed_by_its_retry_once_the_writes_stop(launched):
    """The cost of failing closed is one retry: the same message, sent again with the agent quiet, starts its turn."""
    session = launched.session()
    found = sessions_mod.get(launched.conn, session)
    _plant(launched.conn, session, "c-quiet")
    assert _claim(_AgentKeepsWriting(launched.conn, session, "c-quiet"), found, "c-quiet", "t-1") == "refused"
    assert _claim(launched.conn, found, "c-quiet", "t-2") == "started"
    assert chat_mod.seen(launched.conn, found, "c-quiet").trace_id == "t-2"
