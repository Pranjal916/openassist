"""The tables behind the Topics view and the goals strip hold the rules their LLD rows state, in the schema itself, so no writer can break them."""

from __future__ import annotations

import sqlite3

import pytest

from tests.doubles import fresh_db


@pytest.fixture
def db(tmp_path):
    conn = fresh_db(tmp_path / "t.db")
    conn.execute("INSERT INTO sessions (id, created_ms, updated_ms, title, attribution) VALUES "
                 "('s1', 1, 1, 'a', 'unverified'), ('s2', 1, 1, 'b', 'unverified')")
    conn.commit()
    yield conn
    conn.close()


def _topic(db, id, name, merged_into=None):
    db.execute("INSERT INTO topics (id, name, merged_into, created_ms, updated_ms) VALUES (?, ?, ?, 1, 1)",
               (id, name, merged_into))


def test_two_live_topics_cannot_share_a_name_but_a_merged_one_frees_it(db):
    _topic(db, "t1", "Backups")
    with pytest.raises(sqlite3.IntegrityError):
        _topic(db, "t2", "backups")
    _topic(db, "t2", "Storage")
    db.execute("UPDATE topics SET merged_into = 't1' WHERE id = 't2'")
    _topic(db, "t3", "storage")           # the name Storage is free once t2 was folded into t1
    assert db.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 3


def test_a_topic_cannot_be_merged_into_itself_or_named_nothing(db):
    _topic(db, "t1", "Backups")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE topics SET merged_into = 't1' WHERE id = 't1'")
    with pytest.raises(sqlite3.IntegrityError):
        _topic(db, "t2", "   ")


def test_a_conversation_is_in_one_topic_and_removing_it_removes_its_filing(db):
    _topic(db, "t1", "Backups")
    _topic(db, "t2", "Travel")
    db.execute("INSERT INTO session_topics (session_id, topic_id, filed_ms) VALUES ('s1', 't1', 1)")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO session_topics (session_id, topic_id, filed_ms) VALUES ('s1', 't2', 2)")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO session_topics (session_id, topic_id, filed_by, filed_ms) VALUES ('s2', 't2', 'model', 2)")
    db.execute("DELETE FROM sessions WHERE id = 's1'")
    assert db.execute("SELECT COUNT(*) FROM session_topics").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 2


def test_a_goal_is_done_or_dropped_never_both_and_its_links_go_with_it_or_its_conversation(db):
    db.execute("INSERT INTO goals (id, title, created_ms, updated_ms) VALUES ('g1', 'Move the printer', 1, 1)")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE goals SET done_ms = 5, dropped_ms = 6 WHERE id = 'g1'")
    db.execute("INSERT INTO goal_sessions (goal_id, session_id, linked_ms) VALUES ('g1', 's1', 1), ('g1', 's2', 1)")
    db.execute("DELETE FROM sessions WHERE id = 's1'")
    assert db.execute("SELECT session_id FROM goal_sessions").fetchall()[0][0] == "s2"
    db.execute("DELETE FROM goals WHERE id = 'g1'")
    assert db.execute("SELECT COUNT(*) FROM goal_sessions").fetchone()[0] == 0


def test_an_idea_links_inside_the_app_and_nowhere_else(db):
    ok = "INSERT INTO ideas (id, title, href, made_ms) VALUES (?, 'Look at backups', ?, 1)"
    db.execute(ok, ("i1", "/memory/held"))
    for href in ("https://example.com/x", "//example.com/x", "", "memory"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(ok, ("i2", href))
