"""`GET /providers/{slug}/models` says each model's window."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.compaction.domain import numbers
from core.inference import listing as listing_mod
from core.inference import modelcache as modelcache_mod
from core.inference import window as window_mod
from tests.doubles import fresh_db

TOKEN = "provider-window-test-token"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    fresh_db(db_path).close()
    return TestClient(create_app(db_path))


def _auth():
    return {"Authorization": f"Bearer {TOKEN}"}


def _listing(monkeypatch, *rows):
    monkeypatch.setattr(listing_mod, "list_models", lambda slug, **kw: {"provider": slug, "wire": "openai-compat", "models": list(rows)})


def _rows(client, slug="custom") -> dict:
    body = client.get(f"/api/v1/providers/{slug}/models", headers=_auth()).json()
    return {m["id"]: m for m in body["models"]}


def test_a_model_whose_endpoint_published_no_window_says_what_it_is_assumed_to_hold(client, monkeypatch):
    _listing(monkeypatch, {"id": "claude/sonnet", "context_length": None})
    row = _rows(client)["claude/sonnet"]
    assert row["window"] == {"tokens": None, "source": "assumed", "assumed": numbers.UNKNOWN_WINDOW, "owner": None}


def test_a_model_whose_endpoint_published_a_window_says_so(client, monkeypatch):
    _listing(monkeypatch, {"id": "claude/sonnet", "context_length": 200_000})
    assert _rows(client)["claude/sonnet"]["window"]["tokens"] == 200_000
    assert _rows(client)["claude/sonnet"]["window"]["source"] == "listed"


def test_the_owner_writes_a_window_and_the_next_listing_and_the_loop_read_it(client, monkeypatch):
    _listing(monkeypatch, {"id": "claude/sonnet", "context_length": None})
    _rows(client)
    set_ = client.post("/api/v1/providers/custom/window", json={"model": "claude/sonnet", "tokens": 200_000}, headers=_auth())
    assert set_.status_code == 200, set_.text
    assert set_.json()["tokens"] == 200_000 and set_.json()["source"] == "owner" and set_.json()["owner"] == 200_000
    assert _rows(client)["claude/sonnet"]["window"]["owner"] == 200_000
    assert window_mod.window_for("claude/sonnet", provider="custom") == 200_000


def test_null_takes_the_owners_window_back(client, monkeypatch):
    _listing(monkeypatch, {"id": "claude/sonnet", "context_length": None})
    _rows(client)
    client.post("/api/v1/providers/custom/window", json={"model": "claude/sonnet", "tokens": 200_000}, headers=_auth())
    gone = client.post("/api/v1/providers/custom/window", json={"model": "claude/sonnet", "tokens": None}, headers=_auth())
    assert gone.json()["source"] == "assumed" and gone.json()["owner"] is None
    assert modelcache_mod.owner_window_for("custom", "claude/sonnet") is None


@pytest.mark.parametrize("tokens", [100, 99_999_999, "big", 12.5])
def test_a_window_out_of_bounds_is_a_400_that_keeps_nothing(client, monkeypatch, tokens):
    _listing(monkeypatch, {"id": "claude/sonnet", "context_length": None})
    _rows(client)
    bad = client.post("/api/v1/providers/custom/window", json={"model": "claude/sonnet", "tokens": tokens}, headers=_auth())
    assert bad.status_code == 400
    assert modelcache_mod.owner_window_for("custom", "claude/sonnet") is None


def test_a_model_the_listing_does_not_name_is_a_404(client, monkeypatch):
    _listing(monkeypatch, {"id": "claude/sonnet", "context_length": None})
    _rows(client)
    assert client.post("/api/v1/providers/custom/window", json={"model": "other", "tokens": 200_000}, headers=_auth()).status_code == 404


def test_a_row_on_this_machine_has_no_window_to_write(client, monkeypatch):
    _listing(monkeypatch, {"id": "qwen3.8", "context_length": None})
    rows = _rows(client, "ollama-local")
    assert "window" not in rows["qwen3.8"]
    refused = client.post("/api/v1/providers/ollama-local/window", json={"model": "qwen3.8", "tokens": 100_000}, headers=_auth())
    assert refused.status_code == 400 and "on this machine" in refused.json()["detail"]


def test_the_chat_chain_says_each_members_window_and_a_member_on_this_machine_says_none(client, monkeypatch):
    from core.inference import chain as chain_mod

    _listing(monkeypatch, {"id": "claude/sonnet", "context_length": None})
    _rows(client)
    monkeypatch.setattr(chain_mod, "describe", lambda conn, **kw: {"chain": [{"model": "custom/claude/sonnet"}, {"model": "ollama-local/qwen3.8"}]})
    first, second = client.get("/api/v1/models/chain", headers=_auth()).json()["chain"]
    assert first["window"] == {"tokens": None, "source": "assumed", "assumed": numbers.UNKNOWN_WINDOW, "owner": None}
    assert "window" not in second
