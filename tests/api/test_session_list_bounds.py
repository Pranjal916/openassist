"""The session list's bounds are the policy file's: `agent.sessions_list_*` and `..._query_chars_max`."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.security import rails
from core.sessions import store as sessions_mod

chat_mod = importlib.import_module("core.api.v1.chat")   # `core.api.v1.chat` the name is a route
SHIPPED = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())
KEYS = ("sessions_list_default", "sessions_list_max", "sessions_query_chars_max")


def _policy(tmp_path, monkeypatch, **agent) -> None:
    doc = json.loads(json.dumps(SHIPPED))
    for key in KEYS:
        doc["agent"].pop(key, None)
    doc["agent"].update(agent)
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    rails.forget()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "bounds-token")
    _policy(tmp_path, monkeypatch, sessions_list_default=2, sessions_list_max=3,
            sessions_query_chars_max=5)
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    for i in range(4):
        sessions_mod.create(conn, session_id=f"s{i}", title=f"conversation {i}")
    conn.close()
    c = TestClient(create_app(path))
    c.headers.update({"Authorization": "Bearer bounds-token"})
    yield c
    rails.forget()


def test_the_route_follows_the_policys_bounds(client):
    assert len(client.get("/api/v1/sessions").json()) == 2
    assert len(client.get("/api/v1/sessions?limit=3").json()) == 3
    over = client.get("/api/v1/sessions?limit=4")
    assert over.status_code == 422
    for part in ("agent.sessions_list_max", "4", "3"):
        assert part in over.json()["detail"]
    assert client.get("/api/v1/sessions?q=abcde").status_code == 200
    long = client.get("/api/v1/sessions?q=abcdef")
    assert long.status_code == 422
    for part in ("agent.sessions_query_chars_max", "6", "5"):
        assert part in long.json()["detail"]


@pytest.mark.parametrize("bad", ["missing", 0, True, "500"])
def test_a_bad_key_names_itself(tmp_path, monkeypatch, bad):
    agent = {"sessions_list_default": 50, "sessions_query_chars_max": 200}
    if bad != "missing":
        agent["sessions_list_max"] = bad
    _policy(tmp_path, monkeypatch, **agent)
    with pytest.raises(rails.PolicyKeyError, match="agent.sessions_list_max"):
        chat_mod._list_bounds()
    rails.forget()


def test_a_default_over_the_max_is_refused(tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, sessions_list_default=9, sessions_list_max=3,
            sessions_query_chars_max=5)
    with pytest.raises(rails.PolicyKeyError, match="sessions_list_default.*sessions_list_max"):
        chat_mod._list_bounds()
    rails.forget()


def test_the_shipped_values_are_pinned():
    assert [SHIPPED["agent"][k] for k in KEYS] == [50, 500, 200]
    assert SHIPPED["agent"]["run_label_chars_max"] == 120
