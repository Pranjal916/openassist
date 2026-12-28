"""`/api/v1/goals` and `/today/strip`: the owner makes, links and finishes; the strip reads."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.jobs.goals.store import SqliteIdeas
from core.jobs.goals.ideas import Idea
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db

TOKEN = "goals-route-test-token"


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "openassist.db")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn, SqliteIdeas(lambda: migrations.connect(tmp_path / "openassist.db"))
    conn.close()


def _chat(conn, title="chat"):
    s = sessions_mod.create(conn, title=title)
    sessions_mod.append(conn, s.id, "user", title)
    conn.commit()
    return s.id


def test_an_empty_strip_is_an_empty_list(wired):
    client, _, _ = wired
    assert client.get("/api/v1/today/strip").json() == {"items": []}


def test_a_goal_made_from_a_conversation_is_on_the_strip_and_on_that_conversation(wired):
    client, conn, _ = wired
    s = _chat(conn, "Fix retention")
    made = client.post("/api/v1/goals", json={"title": " Fix backup retention ", "session_id": s})
    assert made.status_code == 201 and made.json()["href"] == f"/chat/{s}"
    [card] = client.get("/api/v1/today/strip").json()["items"]
    assert (card["kind"], card["title"], card["chats"]) == ("goal", "Fix backup retention", 1)
    assert client.get(f"/api/v1/sessions/{s}").json()["goal"] == {"id": made.json()["id"], "title": "Fix backup retention"}
    assert client.get(f"/api/v1/sessions/{_chat(conn)}").json()["goal"] is None


@pytest.mark.parametrize("body, code", [({}, 422), ({"title": "  "}, 422), ({"title": 3}, 422), ({"title": "x", "session_id": 4}, 422),
                                         ({"title": "x", "session_id": "nope"}, 404)])
def test_a_goal_needs_a_title_and_a_real_conversation(wired, body, code):
    client, _, _ = wired
    assert client.post("/api/v1/goals", json=body).status_code == code


def test_finishing_a_goal_takes_it_off_the_strip_and_off_the_conversation(wired):
    client, conn, _ = wired
    s = _chat(conn)
    goal = client.post("/api/v1/goals", json={"title": "G", "session_id": s}).json()
    assert client.post(f"/api/v1/goals/{goal['id']}/finish", json={"how": "done"}).status_code == 200
    assert client.get("/api/v1/today/strip").json() == {"items": []}
    assert client.get(f"/api/v1/sessions/{s}").json()["goal"] is None
    assert client.post(f"/api/v1/goals/{goal['id']}/finish", json={"how": "done"}).status_code == 404
    other = client.post("/api/v1/goals", json={"title": "H"}).json()
    assert client.post(f"/api/v1/goals/{other['id']}/finish", json={"how": "paused"}).status_code == 422
    assert client.post(f"/api/v1/goals/{other['id']}/finish", json={"how": "dropped"}).json() == {"id": other["id"], "how": "dropped"}


def test_a_second_conversation_is_linked(wired):
    client, conn, _ = wired
    a, b = _chat(conn, "a"), _chat(conn, "b")
    goal = client.post("/api/v1/goals", json={"title": "G", "session_id": a}).json()
    assert client.post(f"/api/v1/goals/{goal['id']}/sessions", json={"session_id": b}).json()["chats"] == 2
    assert client.post(f"/api/v1/goals/{goal['id']}/sessions", json={"session_id": "nope"}).status_code == 404
    assert client.post("/api/v1/goals/nope/sessions", json={"session_id": a}).status_code == 404
    assert client.post(f"/api/v1/goals/{goal['id']}/sessions", json={}).status_code == 422
    assert client.get("/api/v1/today/strip").json()["items"][0]["chats"] == 2


def test_an_idea_is_a_link_on_the_strip(wired):
    client, _, ideas = wired
    ideas.add([Idea("Weekly report", "You ask often", "/tasks")])
    [card] = client.get("/api/v1/today/strip").json()["items"]
    assert (card["kind"], card["href"], card["why"]) == ("idea", "/tasks", "You ask often")


def test_the_strip_that_cannot_be_read_is_a_503_not_an_empty_strip(wired):
    client, conn, _ = wired
    conn.execute("ALTER TABLE ideas RENAME TO ideas_gone")
    conn.commit()
    assert client.get("/api/v1/today/strip").status_code == 503
