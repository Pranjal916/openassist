"""A vault-backed route answers 503 `vault-audit-unavailable` rather than completing
when the custody log would not take a row — the provider forward routes, so a model call never happens off the
record, and the provider-key routes, which write and erase custody directly.

Driven through a real, in-process hostd (`hostd.server.create_app`) exactly as
`tests/hostd/test_forward_anthropic.py` does: the route is the subject, never a live model or a live vault
failure — the vault write is broken by pointing `vault.audit_path()` at a directory nothing may write to.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.security import vault
from core.security import vault_audit
from hostd import server

TOKEN = "vault-audit-test-token-not-a-real-secret"
ENGINE_TOKEN = "vault-audit-test-engine-token-not-a-real-secret"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return TestClient(server.create_app(token=TOKEN, engine_token=ENGINE_TOKEN),
                      raise_server_exceptions=False)


def auth() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


def _break_the_audit_log(monkeypatch) -> None:
    """Every vault write or read goes through `audit()`, so pointing its target at a path
    nothing may create is the one fault that reaches every route below identically.

    PATCHED ON `vault_audit`, the module `audit()` is actually defined in and resolves its own
    `audit_path()` call against — `vault.py` re-exports the function object, so patching
    `vault.audit_path` would only rebind that module's own copy of the name.
    """
    monkeypatch.setattr(vault_audit, "audit_path", lambda: Path("/nonexistent-root/vault.jsonl"))


# ------------------------------------------------------------------------ the forward routes


def test_the_anthropic_route_answers_503_vault_audit_unavailable_rather_than_spend_a_key_off_the_record(
        client, monkeypatch):
    """`_key_for` reads the provider mount on EVERY forwarded call, hit or miss — so this
    needs no provider enrolled at all to prove the read never completes unmonitored."""
    _break_the_audit_log(monkeypatch)

    response = client.post("/v1/anthropic/v1/messages", headers=auth(), json={
        "model": "claude-sonnet-5-5", "max_tokens": 16,
        "messages": [{"role": "user", "content": "hi"}]})

    assert response.status_code == 503, response.text
    assert response.json() == {"detail": "vault-audit-unavailable"}


def test_the_openai_route_answers_the_same_503(client, monkeypatch):
    _break_the_audit_log(monkeypatch)

    response = client.post("/v1/openai/custom/chat/completions", headers=auth(), json={
        "model": "stub-large", "messages": [{"role": "user", "content": "hi"}]})

    assert response.status_code == 503, response.text
    assert response.json() == {"detail": "vault-audit-unavailable"}


# ------------------------------------------------------------------- the provider-key routes


def test_the_key_routes_answer_503_rather_than_400_or_a_silent_forget(client, monkeypatch):
    """PUT and DELETE both write through `audit()` — PUT inside `LocalEncryptedStore.put`,
    DELETE inside `.delete` — and both used to have a path that swallowed the failure: PUT's
    `except (ValueError, VaultError)` answered 400 (a client-error code for a server-side
    custody failure), and DELETE's `contextlib.suppress(VaultError)` reported
    `{"forgotten": false}` as though nothing had been asked to leave. Both now let
    `VaultAuditUnavailable` through to the one fixed answer."""
    _break_the_audit_log(monkeypatch)

    put = client.put("/v1/providers/custom/key", headers=auth(), json={"key": "sk-not-real"})
    assert put.status_code == 503, put.text
    assert put.json() == {"detail": "vault-audit-unavailable"}


def test_forgetting_a_key_answers_503_instead_of_forgotten_false(client, monkeypatch):
    # Enrol first, with the log still writable, so the delete below is a REAL revoke and
    # not "nothing was there" wearing the same status code.
    put = client.put("/v1/providers/custom/key", headers=auth(), json={"key": "sk-not-real"})
    assert put.status_code == 200, put.text

    _break_the_audit_log(monkeypatch)
    deleted = client.delete("/v1/providers/custom/key", headers=auth())
    assert deleted.status_code == 503, deleted.text
    assert deleted.json() == {"detail": "vault-audit-unavailable"}


def test_providers_held_answers_503_rather_than_an_empty_or_partial_listing(client, monkeypatch):
    put = client.put("/v1/providers/custom/key", headers=auth(), json={"key": "sk-not-real"})
    assert put.status_code == 200, put.text

    _break_the_audit_log(monkeypatch)
    listed = client.get("/v1/providers", headers=auth())
    assert listed.status_code == 503, listed.text
    assert listed.json() == {"detail": "vault-audit-unavailable"}


# ------------------------------------------------------------------- the connector routes
#
# 534.4: `stored_client`/`forget_client` (`hostd/routes/connectors.py`) caught `Exception`,
# so `VaultAuditUnavailable` — a `VaultError` subclass — never reached the handler above:
# `/v1/connect/{slug}/start` and the callback fell through to the next OAuth-client tier,
# and `POST /v1/connect/client` with `forget` reported `{"forgotten": false}` as though
# nothing had been asked to leave.


def test_starting_a_consent_flow_answers_503_rather_than_falling_through_a_tier(
        client, monkeypatch):
    """`_client_pair` calls `stored_client` unconditionally for any vendor-backed slug — a
    read that is audited (`outcome=missing`) even when nothing is stored there — so this
    needs no client configured at all to prove the read never silently falls through."""
    _break_the_audit_log(monkeypatch)

    answer = client.post("/v1/connect/google/start", headers=auth())
    assert answer.status_code == 503, answer.text
    assert answer.json() == {"detail": "vault-audit-unavailable"}


def test_the_callback_answers_503_rather_than_falling_through_a_tier(client, monkeypatch):
    """The ticket is minted while the log is still writable, and with a real OAuth client
    pair so `start` itself succeeds — a forged-ticket 401 would prove nothing about this
    route's OWN audit-unavailable path. Only the exchange itself runs with the log broken."""
    from hostd.routes import connectors as connectors_mod

    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "csecret")
    started = client.post("/v1/connect/google/start", headers=auth()).json()
    from urllib.parse import parse_qs, urlparse

    ticket = parse_qs(urlparse(started["url"]).query)["state"][0]

    _break_the_audit_log(monkeypatch)
    answer = client.get("/v1/connect/callback",
                        params={"code": "c", "state": ticket}, follow_redirects=False)
    assert answer.status_code == 503, answer.text
    assert answer.json() == {"detail": "vault-audit-unavailable"}
    connectors_mod._PENDING.clear()


def test_forgetting_a_stored_client_answers_503_instead_of_forgotten_false(client, monkeypatch):
    # Store one first, with the log still writable, so `delete` below reaches its own
    # `audit()` call rather than returning `False` early for a mount with nothing on it.
    stored = client.post("/v1/connect/client", headers=auth(),
                         json={"vendor": "google", "client_id": "cid",
                               "client_secret": "csecret"})
    assert stored.status_code == 200, stored.text

    _break_the_audit_log(monkeypatch)
    answer = client.post("/v1/connect/client", headers=auth(),
                         json={"vendor": "google", "forget": True})
    assert answer.status_code == 503, answer.text
    assert answer.json() == {"detail": "vault-audit-unavailable"}


# ------------------------------------------------------------------------------- `by`


def test_a_forwarded_calls_key_read_is_attributed_to_the_route_that_asked(client, monkeypatch):
    """`by` is `"<scope>:<METHOD> <route path>"`, set once in `authorize()` and
    read by every vault call the request goes on to make — no provider needs to actually be
    reachable for the READ to have happened and been logged."""
    response = client.post("/v1/openai/custom/chat/completions", headers=auth(), json={
        "model": "stub-large", "messages": [{"role": "user", "content": "hi"}]})
    # The call itself fails further on (no real endpoint admitted) — the subject here is
    # only that the key read along the way left a row naming this route.
    assert response.status_code in (400, 403, 502, 503), response.text

    trail = vault.audit_trail()
    rows = [row for row in trail if row.get("action") == "get" and row.get("mount") == "providers"]
    assert rows, f"no `get` row for the provider mount was written: {trail}"
    assert rows[-1]["by"] == "full:POST /v1/openai/{slug}/{path}", rows[-1]


def test_a_public_routes_credential_write_is_attributed_rather_than_blank(client, monkeypatch):
    """534.6: `authorize` answered `"public"` before `_name_the_caller` ran, so the OAuth
    callback — the one route that stores a credential with no bearer presented — left
    `vault.caller` whatever an earlier request set it to, or empty on a fresh process. The
    callback is public by necessity (a browser redirect carries no header), not by exemption
    from the rule that every hostd vault access names its route."""
    from hostd.routes import connectors as connectors_mod

    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "csecret")
    monkeypatch.setattr(connectors_mod, "exchange_code", lambda **kw: {
        "refresh_token": "1//r", "access_token": "ya29.a", "expires_in": 3599,
        "scope": "https://www.googleapis.com/auth/gmail.readonly"})
    monkeypatch.setattr(connectors_mod, "api_get",
                        lambda slug, path, *, token: {"emailAddress": "owner@example.test"})

    from urllib.parse import parse_qs, urlparse

    started = client.post("/v1/connect/google/start", headers=auth()).json()
    ticket = parse_qs(urlparse(started["url"]).query)["state"][0]
    answer = client.get("/v1/connect/callback", params={"code": "c", "state": ticket})
    assert answer.status_code == 200, answer.text
    connectors_mod._PENDING.clear()

    trail = vault.audit_trail()
    rows = [row for row in trail if row.get("action") == "put"
           and row.get("mount") == "openassist.connector"]
    assert rows, f"no `put` row for the connector mount was written: {trail}"
    assert rows[-1]["by"] == "public:GET /v1/connect/callback", rows[-1]
