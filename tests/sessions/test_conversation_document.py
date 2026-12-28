"""The conversation document, frozen — the shape the interface redesign will read first."""
from __future__ import annotations

import pathlib
import tempfile

import pytest


#: Every key `GET /sessions/{id}` answers with for a conversation at rest.
DOCUMENT = {
    "archived", "attribution", "claimed_by", "claimed_ms", "cli_session_id", "cost",
    "created_ms", "folder_id", "forked_at_message", "forked_from", "goal", "head_id", "id", "live",
    "match", "messages", "mode", "model", "ns", "overhead", "pinned_at", "snippet", "source", "space",
    "task_runs", "tasks", "tier", "title", "title_source", "updated_ms",
}

#: The fourteen fields on one message.
MESSAGE = {
    "content", "created_ms", "id", "kind", "parent_id", "replaces_id", "role", "seq",
    "status", "thinking", "trace_id", "work", "compaction_boundary_id", "took_ms",
}


@pytest.fixture
def conversation(monkeypatch):
    """One conversation with one turn, over the real app."""
    from fastapi.testclient import TestClient

    from core.api import create_app
    from tests.doubles import fresh_db
    from core.sessions import store as sessions_mod

    tmp = pathlib.Path(tempfile.mkdtemp())
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "conversation-token")
    monkeypatch.setenv("OPENASSIST_BRAINS_DIR", str(tmp / "brains"))
    db = tmp / "openassist.db"
    conn = fresh_db(db)
    session = sessions_mod.create(conn, title="A chat")
    sessions_mod.append(conn, session.id, "user", "what did I say about the pilot")
    client = TestClient(create_app(db))
    yield client, conn, session.id
    conn.close()


def _document(client, session_id: str) -> dict:
    reply = client.get(f"/api/v1/sessions/{session_id}",
                       headers={"Authorization": "Bearer conversation-token"})
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_the_conversation_document_is_exactly_this_set(conversation):
    """Both directions."""
    client, _conn, session_id = conversation

    got = _document(client, session_id)

    assert set(got) == DOCUMENT, f'missing: {sorted(DOCUMENT - set(got))}; unexpected: {sorted(set(got) - DOCUMENT)}.'
    assert got["snippet"] is None and got["match"] is None and got["tasks"] == [] and got["task_runs"] == [], \
        "the document is not the list: only `listing` quotes an answer or lists tasks and the nights of the tasks a chat made"
    assert got["goal"] is None
    assert (got["pinned_at"], got["space"], got["forked_from"], got["forked_at_message"]) == (None, None, None, None)


def test_every_message_carries_the_fourteen_fields(conversation):
    """The per-message shape, which is the half a screen actually renders."""
    client, _conn, session_id = conversation

    messages = _document(client, session_id)["messages"]

    assert messages, "the conversation answered with no messages at all"
    for message in messages:
        assert set(message) == MESSAGE, f'missing: {sorted(MESSAGE - set(message))}; unexpected'


def test_a_conversation_at_rest_says_live_is_null_rather_than_dropping_it(conversation):
    """NULL HERE, ABSENT ON THE LIST, and the difference is measured rather than assumed."""
    client, _conn, session_id = conversation

    document = _document(client, session_id)

    assert "live" in document and document["live"] is None


def test_a_run_in_flight_is_announced_with_the_trace_to_follow(conversation):
    """A run outlives the request that launched it, but only the tab that started it held the stream."""
    from core.types import now_ms

    client, conn, session_id = conversation
    # `conversation_id`, not the message's trace: `live_run` asks the RUNS table which run belongs to this
    # conversation, and that is the column it joins on.
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "conversation_id) VALUES (?,?,?,?,?,?,?,?)",
        ("live-trace", "asking", "work", "cheap", "loop", now_ms(), "running",
         session_id))
    conn.commit()

    live = _document(client, session_id).get("live")

    assert live, "a running run was not announced on its own conversation"
    assert live.get("trace_id") == "live-trace", 'the live block names no trace'


def test_the_cost_of_a_conversation_is_part_of_the_document(conversation):
    """It is one of the two numbers this product exists to make trustworthy."""
    client, _conn, session_id = conversation

    cost = _document(client, session_id)["cost"]

    assert isinstance(cost, dict), f"cost is {type(cost).__name__}, not a document"
