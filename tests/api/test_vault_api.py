"""`GET /api/v1/vault` relays hostd's metadata to the Vault surface: names, kinds and scopes, never a value."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.clients import hostd as hostd_mod
from tests.doubles import fresh_db
from core.security import vault_audit

TOKEN = "vault-api-test-token"
KEY = "sk-A-VALUE-THAT-MUST-NEVER-REACH-THE-PAGE"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "openassist.db")
    conn.close()
    return TestClient(create_app(tmp_path / "openassist.db"))


def _auth() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


def test_the_page_gets_what_exists_and_its_scope_and_no_value(client, credentials_process):
    hostd_mod.provider_key_put("custom", KEY)
    answer = client.get("/api/v1/vault", headers=_auth())

    assert answer.status_code == 200, answer.text
    assert KEY not in answer.text
    (entry,) = answer.json()["entries"]
    assert (entry["service"], entry["kind"], entry["scoped_to"], entry["state"]) == (
        "custom", "api_key", ["inference"], "held")


def test_an_empty_vault_is_an_empty_list_only_when_hostd_said_so(client, credentials_process):
    assert client.get("/api/v1/vault", headers=_auth()).json() == {"entries": []}


def test_a_custody_log_that_will_not_write_reaches_the_page_as_a_503(
        client, credentials_process, monkeypatch):
    hostd_mod.provider_key_put("custom", KEY)
    assert client.get("/api/v1/vault", headers=_auth()).status_code == 200, "control"

    monkeypatch.setattr(vault_audit, "audit_path", lambda: Path("/nonexistent-root/vault.jsonl"))
    refused = client.get("/api/v1/vault", headers=_auth())
    assert refused.status_code == 503, refused.text
    assert "vault-audit-unavailable" in refused.text and "entries" not in refused.json()


def test_a_vault_that_cannot_be_reached_is_an_error_not_an_empty_list(client, monkeypatch):
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", "a-bearer-for-a-hostd-nobody-runs")
    refused = client.get("/api/v1/vault", headers=_auth())
    assert refused.status_code == 503, refused.text
    assert "hostd_unreachable" in refused.text


@pytest.mark.anonymous
def test_it_wants_the_owners_bearer(client, credentials_process):
    assert client.get("/api/v1/vault", headers=_auth()).status_code == 200, "control"
    assert client.get("/api/v1/vault").status_code == 401, "the autouse bearer must not mask this"
