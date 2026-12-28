"""`GET /healthz` stays a bare liveness answer for anyone; `GET /v1/vault/trail` tells the full bearer, and only it, the custody
trail's length and head. Reading it leaves no custody row behind (it would move the head it reports)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.security import vault_audit
from hostd import server

TOKEN = "trail-head-test-token-not-a-real-secret"
ENGINE_TOKEN = "trail-head-test-engine-token-not-a-real-secret"
pytestmark = pytest.mark.anonymous


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    yield TestClient(server.create_app(token=TOKEN, engine_token=ENGINE_TOKEN), raise_server_exceptions=False)


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _rows(n: int) -> None:
    for i in range(n):
        vault_audit.audit("get", "providers", f"name{i}", by="t", who="svc:t", because="t")


def test_the_full_bearer_gets_the_trails_length_head_and_a_chosen_lines_hash(client):
    _rows(3)
    got = client.get("/v1/vault/trail?at=2", headers=_bearer(TOKEN))
    assert got.status_code == 200
    lines = vault_audit.audit_path().read_text().splitlines()
    assert got.json()["vault_trail"] == {
        "lines": 3, "head": vault_audit._line_hash(lines[2]), "at_hash": vault_audit._line_hash(lines[1])}
    _rows(1)       # the next row's `prev` is the head that was reported
    assert json.loads(vault_audit.audit_path().read_text().splitlines()[3])["prev"] == (
        got.json()["vault_trail"]["head"])


def test_nobody_else_learns_anything_beyond_liveness(client):
    """Control: the full bearer above. Measured: no bearer, a wrong one, and the engine's own are refused, and
    `/healthz` stays bare for every caller, the full bearer included."""
    _rows(2)
    for headers in ({}, _bearer("wrong"), _bearer(ENGINE_TOKEN)):
        assert client.get("/v1/vault/trail", headers=headers).status_code in (401, 403), headers
        got = client.get("/healthz", headers=headers)
        assert got.status_code == 200 and got.json() == {"status": "ok"}, headers
    assert client.get("/healthz", headers=_bearer(TOKEN)).json() == {"status": "ok"}


def test_reading_the_head_leaves_no_custody_row(client):
    _rows(2)
    client.get("/v1/vault/trail", headers=_bearer(TOKEN))
    client.get("/healthz")
    assert vault_audit.trail_head()["lines"] == 2


def test_an_empty_or_short_trail_is_answered_not_failed(client):
    empty = client.get("/v1/vault/trail?at=5", headers=_bearer(TOKEN)).json()["vault_trail"]
    assert empty == {"lines": 0, "head": vault_audit.CHAIN_GENESIS, "at_hash": None}
    _rows(1)
    assert client.get("/v1/vault/trail?at=5", headers=_bearer(TOKEN)).json()["vault_trail"]["at_hash"] is None
