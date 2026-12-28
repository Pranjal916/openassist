"""A vault that FAILS is not a vault that holds NOTHING. `stored_client` and
`forget_client` used to answer `None` / `False` for any exception, so an outage read as "you
never connected this". Now the failure is logged and answered as a 503 `vault-unavailable`."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from hostd import secrets as secrets_mod
from hostd import server
from hostd.routes import connectors as connectors_mod

TOKEN = "connector-vault-failure-token-not-a-real-secret"


class _BrokenVault:
    def get(self, mount, path):
        raise RuntimeError("the vault would not open")

    def delete(self, mount, path):
        raise RuntimeError("the vault would not open")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    app = server.create_app(token=TOKEN, engine_token="engine-token-not-a-real-secret")
    return TestClient(app, raise_server_exceptions=False)


def _auth() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


def test_a_failing_read_is_raised_and_logged_not_none(monkeypatch, caplog):
    monkeypatch.setattr(secrets_mod, "provider", lambda: _BrokenVault())
    with caplog.at_level("ERROR"), pytest.raises(secrets_mod.VaultUnavailable):
        connectors_mod.stored_client("google")
    assert any(r.exc_info and "would not open" in str(r.exc_info[1]) for r in caplog.records)


def test_a_failing_forget_is_raised_not_false(monkeypatch):
    monkeypatch.setattr(secrets_mod, "provider", lambda: _BrokenVault())
    with pytest.raises(secrets_mod.VaultUnavailable):
        connectors_mod.forget_client("google")


def test_absent_is_still_none_and_false(client):
    assert connectors_mod.stored_client("google") is None
    assert connectors_mod.forget_client("google") is False


def test_starting_a_flow_answers_503_not_the_next_client_tier(client, monkeypatch):
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "csecret")
    monkeypatch.setattr(secrets_mod, "provider", lambda: _BrokenVault())
    answer = client.post("/v1/connect/google/start", headers=_auth())
    assert answer.status_code == 503, answer.text
    assert answer.json() == {"detail": "vault-unavailable"}


def test_forgetting_a_client_answers_503_not_forgotten_false(client, monkeypatch):
    monkeypatch.setattr(secrets_mod, "provider", lambda: _BrokenVault())
    answer = client.post("/v1/connect/client", headers=_auth(),
                         json={"vendor": "google", "forget": True})
    assert answer.status_code == 503, answer.text
    assert answer.json() == {"detail": "vault-unavailable"}


def test_forgetting_a_vendor_the_vault_refuses_as_a_path_is_a_400_not_a_vault_outage(
        client, monkeypatch, caplog):
    monkeypatch.setattr(secrets_mod, "provider", lambda: _BrokenVault())
    with caplog.at_level("ERROR"):
        answer = client.post("/v1/connect/client", headers=_auth(),
                             json={"vendor": "Google/Cal", "forget": True})
    assert answer.status_code == 400, answer.text
    assert "not a plain name" in answer.json()["detail"]
    assert not any("the vault failed" in r.getMessage() for r in caplog.records)
