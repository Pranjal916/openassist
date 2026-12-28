"""`GET /api/v1/sessions/{id}/trace`, driven over the wire like its sibling `get_session`."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db

TOKEN = "session-trace-test-token"


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn
    conn.close()


def test_the_route_serves_the_read(wired):
    client, conn = wired
    session = sessions_mod.create(conn, ns="work")
    sessions_mod.append(conn, session.id, "user", "what happened?")

    got = client.get(f"/api/v1/sessions/{session.id}/trace")

    assert got.status_code == 200
    body = got.json()
    assert body["session_id"] == session.id and body["truncated"] is False
    assert [t["asked"]["content"] for t in body["turns"]] == ["what happened?"]
    assert body["totals"]["turns"] == 1 and body["ledger"]["runs"] == 0


def test_an_unknown_session_is_a_404_in_get_sessions_words(wired):
    client, _ = wired
    traced = client.get("/api/v1/sessions/nope/trace")
    plain = client.get("/api/v1/sessions/nope")
    assert traced.status_code == plain.status_code == 404
    assert traced.json() == plain.json()

