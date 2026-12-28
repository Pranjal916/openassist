"""A conversation that forks, and a record that proves it did."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from core.sessions import store as sessions_mod
from core.api import create_app
from tests.doubles import fresh_db

TOKEN = "branch-test-token"


@pytest.fixture()
def conn(tmp_path):
    """A fresh database per test."""
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    """The same database, reachable over the wire as well as in process."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    c = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, c
    c.close()


def _talk(conn, session_id: str, *pairs: tuple[str, str]) -> list[sessions_mod.Message]:
    """Say a few things and get a few answers. Returns every row written, in order."""
    out = []
    for asked, answered in pairs:
        out.append(sessions_mod.append(conn, session_id, "user", asked))
        out.append(sessions_mod.append(conn, session_id, "assistant", answered,
                                       trace_id=f"t-{len(out)}", status="ok"))
    return out


def test_a_conversation_nobody_edited_reads_exactly_as_it_always_did(conn):
    """The regression that would matter most, asserted first."""
    session = sessions_mod.create(conn, ns="work")
    written = _talk(conn, session.id, ("first", "answer one"), ("second", "answer two"))

    visible = sessions_mod.messages_of(conn, session.id)
    assert [m.id for m in visible] == [m.id for m in written]
    assert [m.content for m in visible] == ["first", "answer one", "second", "answer two"]
    # No alternatives anywhere, so nothing a branch picker would render.
    assert len(sessions_mod.tree_of(conn, session.id)) == len(visible)
    assert [m.replaces_id for m in visible] == [None, None, None, None]


def test_the_parent_chain_is_the_order_and_the_head_is_the_last_thing_said(conn):
    """The invariant the walk depends on, stated where a reader will look for it."""
    session = sessions_mod.create(conn, ns="work")
    written = _talk(conn, session.id, ("first", "answer one"), ("second", "answer two"))

    assert written[0].parent_id is None, "the first message of a conversation has no parent"
    for earlier, later in zip(written, written[1:]):
        assert later.parent_id == earlier.id
    assert sessions_mod.get(conn, session.id).head_id == written[-1].id


def test_a_null_head_shows_the_conversation_rather_than_nothing(conn):
    """The fallback in `head_path`, driven rather than trusted."""
    session = sessions_mod.create(conn, ns="work")
    written = _talk(conn, session.id, ("first", "answer one"))

    with conn:
        conn.execute("UPDATE sessions SET head_id = NULL WHERE id = ?", (session.id,))
    assert [m.id for m in sessions_mod.messages_of(conn, session.id)] == \
        [m.id for m in written]


def test_a_head_cannot_be_pointed_at_a_message_that_does_not_exist(conn):
    """The reason `head_path` has NO dangling-head fallback: the database refuses one."""
    session = sessions_mod.create(conn, ns="work")
    _talk(conn, session.id, ("first", "answer one"))

    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1, 'foreign keys are off on a writable connection'
    with pytest.raises(sqlite3.IntegrityError):
        with conn:
            conn.execute("UPDATE sessions SET head_id = 9999 WHERE id = ?", (session.id,))


def _edit(conn, session_id, replaced, text):
    """What `POST /sessions/{id}/chat` does with `replaces`, as two lines."""
    return sessions_mod.append(conn, session_id, "user", text,
                               parent_id=replaced.parent_id, replaces_id=replaced.id)


def test_an_edit_hides_the_branch_it_replaced_and_keeps_every_row_of_it(conn):
    """Both halves, because either one alone is a bug."""
    session = sessions_mod.create(conn, ns="work")
    asked, answered, second, second_answer = _talk(
        conn, session.id, ("how do I sort this", "use sorted()"), ("thanks", "any time"))

    fresh = _edit(conn, session.id, asked, "how do I sort this by the second field")
    sessions_mod.append(conn, session.id, "assistant", "use a key function",
                        trace_id="t-new", status="ok")

    visible = [m.content for m in sessions_mod.messages_of(conn, session.id)]
    assert visible == ["how do I sort this by the second field", "use a key function"]

    # And nothing was destroyed to achieve it.
    tree = {m.id: m for m in sessions_mod.tree_of(conn, session.id)}
    assert set(tree) >= {asked.id, answered.id, second.id, second_answer.id, fresh.id}
    assert tree[answered.id].content == "use sorted()"


def test_the_store_row_proves_the_fork(conn):
    """THE GATE'S OWN SENTENCE, as an assertion."""
    session = sessions_mod.create(conn, ns="work")
    asked, _answer = _talk(conn, session.id, ("original", "fine"))

    edited = _edit(conn, session.id, asked, "corrected")
    ordinary = sessions_mod.append(conn, session.id, "user", "a normal follow-up")

    assert edited.replaces_id == asked.id
    assert edited.parent_id == asked.parent_id, "a fork lands BESIDE its target, not after"
    assert ordinary.replaces_id is None
    assert ordinary.parent_id == edited.id


def test_regenerate_is_an_edit_that_did_not_change_the_words(conn):
    """One code path, driven from the other end."""
    session = sessions_mod.create(conn, ns="work")
    asked, first = _talk(conn, session.id, ("summarise this", "a bad summary"))

    again = _edit(conn, session.id, asked, "summarise this")
    sessions_mod.append(conn, session.id, "assistant", "a better summary",
                        trace_id="t-again", status="ok")

    assert [m.content for m in sessions_mod.messages_of(conn, session.id)] == \
        ["summarise this", "a better summary"]
    assert again.replaces_id == asked.id
    assert sessions_mod.tree_of(conn, session.id)[1].content == "a bad summary"


def test_the_seq_of_a_forked_turn_is_higher_than_the_branch_it_walked_away_from(conn):
    """Why `seq` stopped being the order, pinned so nobody restores it."""
    session = sessions_mod.create(conn, ns="work")
    asked, _a, second, _b = _talk(conn, session.id, ("one", "1"), ("two", "2"))

    fresh = _edit(conn, session.id, asked, "one, corrected")

    assert fresh.seq > second.seq
    assert [m.content for m in sessions_mod.messages_of(conn, session.id)] == \
        ["one, corrected"], "the visible branch came out in seq order, not tree order"


def test_switching_back_to_the_abandoned_branch_brings_all_of_it_back(conn):
    """The branch picker's whole job, at the level that survives a reload."""
    session = sessions_mod.create(conn, ns="work")
    asked, answered, second, second_answer = _talk(
        conn, session.id, ("one", "1"), ("two", "2"))
    _edit(conn, session.id, asked, "one, corrected")

    assert sessions_mod.set_head(conn, session.id, second_answer.id)
    assert [m.content for m in sessions_mod.messages_of(conn, session.id)] == \
        ["one", "1", "two", "2"]

    # And back again, to the tip of the other branch.
    assert sessions_mod.set_head(conn, session.id, sessions_mod.tree_of(conn, session.id)[-1].id)
    assert [m.content for m in sessions_mod.messages_of(conn, session.id)] == \
        ["one, corrected"]


def test_one_conversation_cannot_point_its_head_at_another_ones_message(conn):
    """Every id here arrived over the wire. Scoping is not a formality."""
    mine = sessions_mod.create(conn, ns="work")
    yours = sessions_mod.create(conn, ns="work")
    _talk(conn, mine.id, ("mine", "ok"))
    theirs = _talk(conn, yours.id, ("yours", "ok"))

    assert not sessions_mod.set_head(conn, mine.id, theirs[0].id)
    assert sessions_mod.get(conn, mine.id).head_id != theirs[0].id
    assert sessions_mod.message(conn, mine.id, theirs[0].id) is None


def test_the_local_lane_forks_for_real(conn):
    """`history()` is OURS, so an abandoned branch is genuinely not in the context."""
    session = sessions_mod.create(conn, ns="work")
    asked, _answer = _talk(conn, session.id, ("what is the capital of Fance", "did you mean France?"))
    _edit(conn, session.id, asked, "what is the capital of France")

    said = [turn["content"] for turn in sessions_mod.history(conn, session.id)]
    assert said == ["what is the capital of France"]
    assert "Fance" not in " ".join(said), 'the local lane replayed the turn the owner replaced — the fork is cosmetic'


def test_the_cloud_lane_cannot_rewind_so_it_says_so(conn):
    """The honest half. `--resume` is forward-only and the preamble is the whole answer."""
    session = sessions_mod.create(conn, ns="work")
    asked, _answer = _talk(conn, session.id, ("sort by name", "here you go"))

    edited = sessions_mod.supersede_preamble(conn, asked, "sort by date")
    assert "sort by name" in edited, "the model was told to disregard something unnamed"
    assert "no longer counts" in edited

    redone = sessions_mod.supersede_preamble(conn, asked, "sort by name")
    assert "again" in redone and "do not repeat it" in redone
    assert redone != edited, 'an edit and a regenerate produced the same instruction — one of them is wrong'


def test_the_preamble_names_the_old_turn_without_re_sending_all_of_it(conn):
    """A cap, not a summary."""
    session = sessions_mod.create(conn, ns="work")
    long_ask = "please analyse " + ("this paragraph " * 200)
    asked, _answer = _talk(conn, session.id, (long_ask, "done"))

    preamble = sessions_mod.supersede_preamble(conn, asked, "analyse it differently")
    assert len(preamble) < 600, f"the preamble grew to {len(preamble)} characters"
    assert "please analyse this paragraph" in preamble
    assert preamble.rstrip().endswith(":")


def test_the_endpoint_refuses_to_fork_from_an_answer(wired):
    """Regenerate arrives as the id of the QUESTION, never of the answer being discarded."""
    client, conn = wired
    session = client.post("/api/v1/sessions", json={}).json()
    asked = sessions_mod.append(conn, session["id"], "user", "a question")
    answered = sessions_mod.append(conn, session["id"], "assistant", "an answer",
                                   trace_id="t-1", status="ok")

    refused = client.post(f"/api/v1/sessions/{session['id']}/chat",
                          json={"content": "again", "replaces": answered.id})
    assert refused.status_code == 400
    assert "you sent" in refused.json()["detail"]

    missing = client.post(f"/api/v1/sessions/{session['id']}/chat",
                          json={"content": "again", "replaces": 999999})
    assert missing.status_code == 404

    # AND THE REFUSALS CHANGED NOTHING. A guard that rejects the request after moving the
    # head would leave the conversation shorter than it was — the failure mode the atomic
    # append exists to make impossible, asserted where a refactor would break it.
    assert sessions_mod.get(conn, session["id"]).head_id == answered.id
    assert [m.id for m in sessions_mod.messages_of(conn, session["id"])] == \
        [asked.id, answered.id]


def test_the_thread_carries_the_alternatives_only_when_there_are_any(wired):
    """`tree` is what a branch picker needs and what an unforked conversation must not pay for."""
    client, conn = wired
    session = client.post("/api/v1/sessions", json={}).json()
    asked = sessions_mod.append(conn, session["id"], "user", "one")
    sessions_mod.append(conn, session["id"], "assistant", "1", trace_id="t", status="ok")

    plain = client.get(f"/api/v1/sessions/{session['id']}").json()
    assert "tree" not in plain
    assert [m["content"] for m in plain["messages"]] == ["one", "1"]

    sessions_mod.append(conn, session["id"], "user", "one, corrected",
                        parent_id=asked.parent_id, replaces_id=asked.id)

    forked = client.get(f"/api/v1/sessions/{session['id']}").json()
    assert [m["content"] for m in forked["messages"]] == ["one, corrected"]
    assert [m["content"] for m in forked["tree"]] == ["one", "1", "one, corrected"]
    assert forked["messages"][0]["replaces_id"] == asked.id


def test_switching_branches_over_the_wire_survives_a_reload(wired):
    """The PATCH, and then the GET that a reloaded tab would make."""
    client, conn = wired
    session = client.post("/api/v1/sessions", json={}).json()
    asked = sessions_mod.append(conn, session["id"], "user", "one")
    answered = sessions_mod.append(conn, session["id"], "assistant", "1",
                                   trace_id="t", status="ok")
    sessions_mod.append(conn, session["id"], "user", "one, corrected",
                        parent_id=asked.parent_id, replaces_id=asked.id)

    moved = client.patch(f"/api/v1/sessions/{session['id']}", json={"head_id": answered.id})
    assert moved.status_code == 200
    assert moved.json()["head_id"] == answered.id

    reloaded = client.get(f"/api/v1/sessions/{session['id']}").json()
    assert [m["content"] for m in reloaded["messages"]] == ["one", "1"]

    refused = client.patch(f"/api/v1/sessions/{session['id']}", json={"head_id": 999999})
    assert refused.status_code == 404
