"""The chat API refuses a client-supplied source the system alone stamps on a run."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from tests.doubles import ReplayClient, use_scripted_model

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "reserved-sources-token")
    use_scripted_model(monkeypatch, lambda: ReplayClient([{"text": "ok", "tokens_in": 1,
                                                           "tokens_out": 1}] * 4))
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    c = TestClient(create_app(path))
    c.headers.update({"Authorization": "Bearer reserved-sources-token"})
    return c


@pytest.mark.parametrize("source", ["subagent", "Subagent", " subagent ", "compact"])
def test_a_session_cannot_be_started_with_a_reserved_source(client, source):
    got = client.post("/api/v1/sessions", json={"source": source})
    assert got.status_code == 422 and "source" in got.json()["detail"]


@pytest.mark.parametrize("source", ["subagent", "SUBAGENT"])
def test_a_chat_turn_cannot_carry_a_reserved_source(client, source):
    session = client.post("/api/v1/sessions", json={"title": "x"}).json()
    got = client.post(f"/api/v1/sessions/{session['id']}/chat",
                      json={"content": "hello", "source": source})
    assert got.status_code == 422 and "source" in got.json()["detail"]


def test_control_an_ordinary_source_is_still_accepted(client):
    assert client.post("/api/v1/sessions", json={"source": "smoke-cli"}).status_code == 201
    session = client.post("/api/v1/sessions", json={"title": "x"}).json()
    with client.stream("POST", f"/api/v1/sessions/{session['id']}/chat",
                       json={"content": "hello", "source": "web"}) as response:
        assert response.status_code == 200
        "".join(response.iter_text())
