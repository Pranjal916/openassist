"""`/api/v1/topics` and the `topic` each row of the session list carries: the list, a rename."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.sessions import store as sessions_mod
from core.topics.adapters.store import SqliteTopics
from core.topics.domain.sorting import Group
from tests.doubles import fresh_db

TOKEN = "topics-route-test-token"


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "openassist.db")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    topics = SqliteTopics(lambda: migrations.connect(tmp_path / "openassist.db"))
    yield client, conn, topics
    conn.close()


def _chat(conn, title):
    s = sessions_mod.create(conn, title=title)
    sessions_mod.append(conn, s.id, "user", title)
    conn.commit()
    return s.id


def _two(conn, topics):
    a, b = _chat(conn, "a"), _chat(conn, "b")
    topics.file([Group("Backups", (a,)), Group("Reports", (b,))], by="job")
    return a, b, {t.name: t.id for t in topics.live()}


def test_the_list_is_the_live_topics_largest_first(wired):
    client, conn, topics = wired
    assert client.get("/api/v1/topics").json() == {"topics": []}
    a, b, ids = _two(conn, topics)
    topics.file([Group("Reports", (_chat(conn, "c"),))], by="job")
    got = client.get("/api/v1/topics").json()["topics"]
    assert [(t["name"], t["count"], t["named_by"]) for t in got] == [("Reports", 2, "job"), ("Backups", 1, "job")]


def test_the_session_list_names_the_topic_each_row_is_filed_under(wired):
    client, conn, topics = wired
    a, b, ids = _two(conn, topics)
    loose = _chat(conn, "loose")
    rows = {r["id"]: r for r in client.get("/api/v1/sessions?spoken_in=true").json()}
    assert rows[a]["topic"] == {"id": ids["Backups"], "name": "Backups"} and rows[loose]["topic"] is None


def test_a_rename_is_the_owners_and_is_kept(wired):
    client, conn, topics = wired
    _, _, ids = _two(conn, topics)
    got = client.patch(f"/api/v1/topics/{ids['Backups']}", json={"name": "  My homelab "})
    assert got.status_code == 200 and (got.json()["name"], got.json()["named_by"]) == ("My homelab", "owner")


def test_a_rename_onto_another_topic_is_a_409_that_names_it_and_changes_nothing(wired):
    client, conn, topics = wired
    _, _, ids = _two(conn, topics)
    got = client.patch(f"/api/v1/topics/{ids['Backups']}", json={"name": "reports"})
    assert got.status_code == 409 and got.json()["error"] == "name_taken" and "already called" in got.json()["detail"]
    assert {t["name"] for t in client.get("/api/v1/topics").json()["topics"]} == {"Backups", "Reports"}


@pytest.mark.parametrize("body", [{}, {"name": 7}, {"name": "   "}, [], "x"])
def test_a_rename_needs_a_printable_name(wired, body):
    client, conn, topics = wired
    _, _, ids = _two(conn, topics)
    assert client.patch(f"/api/v1/topics/{ids['Backups']}", json=body).status_code == 422


def test_a_rename_of_a_topic_that_is_not_there_is_a_404(wired):
    client, _, _ = wired
    assert client.patch("/api/v1/topics/nope", json={"name": "x"}).status_code == 404


def test_topics_that_cannot_be_read_are_a_503_and_the_session_list_still_comes(wired):
    client, conn, _ = wired
    _chat(conn, "a")
    conn.execute("ALTER TABLE session_topics RENAME TO session_topics_gone")
    conn.commit()
    unreadable = client.get("/api/v1/topics")
    assert unreadable.status_code == 503 and unreadable.json()["error"] == "topics_unreadable"
    rows = client.get("/api/v1/sessions?spoken_in=true")
    assert rows.status_code == 200 and rows.json()[0]["topic"] is None
