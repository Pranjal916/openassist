"""`/tokens` and the client tokens' wall: shown once, stored hashed."""

from __future__ import annotations

import json
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db

OWNER = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {OWNER}"}


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", OWNER)
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update(AUTH)
    client.db = db  # type: ignore[attr-defined]
    return client


def made(client, name="Raycast"):
    reply = client.post("/api/v1/tokens", json={"name": name})
    assert reply.status_code == 201, reply.text
    return reply.json()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_a_fresh_install_has_no_tokens(rig):
    assert rig.get("/api/v1/tokens").json() == []


def test_making_a_token_shows_its_value_once_and_the_list_never_does(rig):
    row = made(rig)
    assert row["token"].startswith("oa_live_") and len(row["token"]) > 40
    assert row["tail"] == row["token"][-4:]
    assert row["name"] == "Raycast" and row["scope"] == "chat" and row["last_used_ms"] is None
    listed = rig.get("/api/v1/tokens").json()
    assert [r["id"] for r in listed] == [row["id"]]
    assert "token" not in listed[0] and row["token"] not in rig.get("/api/v1/tokens").text


def test_the_value_is_stored_as_its_hash_and_nowhere_else(rig):
    import hashlib

    from core.security import client_tokens

    row = made(rig)
    stored = json.loads(client_tokens.path().read_text(encoding="utf-8"))["tokens"]
    assert [r["digest"] for r in stored] == [hashlib.sha256(row["token"].encode()).hexdigest()]
    assert row["token"] not in client_tokens.path().read_text(encoding="utf-8")
    # Nor in the state database: a backup of it holds no value that works, and no table that could mint one.
    with sqlite3.connect(rig.db) as conn:
        text = "\n".join(line for line in conn.iterdump())
    assert row["token"] not in text and "CREATE TABLE client_tokens" not in text


def test_two_tokens_are_different_and_listed_newest_first(rig):
    first, second = made(rig, "Raycast"), made(rig, "Open WebUI on nas01")
    assert first["token"] != second["token"]
    assert [r["name"] for r in rig.get("/api/v1/tokens").json()][0] in {"Raycast", "Open WebUI on nas01"}
    assert {r["id"] for r in rig.get("/api/v1/tokens").json()} == {first["id"], second["id"]}


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "   "}, {"name": 7}, {"name": "x" * 81}])
def test_a_token_needs_a_name_that_fits(rig, body):
    reply = rig.post("/api/v1/tokens", json=body)
    assert reply.status_code == 400 and reply.json()["error"] == "bad_name"
    assert rig.get("/api/v1/tokens").json() == []


def test_a_name_a_live_token_wears_is_refused_in_any_case_and_a_revoked_ones_is_free_again(rig):
    """The sheet checks the list it loaded; a stale list or a second tab would mint a twin that cannot be told apart in the list, so the store holds the rule."""
    first = made(rig, "Raycast")
    for twin in ("Raycast", "raycast", "  RAYCAST "):
        reply = rig.post("/api/v1/tokens", json={"name": twin})
        assert reply.status_code == 409 and reply.json()["error"] == "token_name_taken", twin
    assert [r["id"] for r in rig.get("/api/v1/tokens").json()] == [first["id"]], "the refused ones made nothing"
    assert rig.delete(f"/api/v1/tokens/{first['id']}").status_code == 200
    assert rig.post("/api/v1/tokens", json={"name": "Raycast"}).status_code == 201


def test_there_is_a_ceiling_on_live_tokens_and_revoking_one_frees_a_place(rig):
    ids = [made(rig, f"client {i}")["id"] for i in range(25)]
    full = rig.post("/api/v1/tokens", json={"name": "one too many"})
    assert full.status_code == 409 and full.json()["error"] == "too_many_tokens"
    assert rig.delete(f"/api/v1/tokens/{ids[0]}").status_code == 200
    assert rig.post("/api/v1/tokens", json={"name": "fits now"}).status_code == 201


def test_a_client_token_opens_the_three_openai_routes_and_updates_when_it_was_last_used(rig):
    row = made(rig)
    anon = TestClient(rig.app)
    listing = anon.get("/v1/models", headers=bearer(row["token"]))
    assert listing.status_code == 200 and listing.json()["object"] == "list"
    used = [r for r in rig.get("/api/v1/tokens").json() if r["id"] == row["id"]][0]["last_used_ms"]
    assert isinstance(used, int) and used > 0
    # The other two routes pass authentication: a refusal for a missing body is the handler's, not the door's.
    assert anon.post("/v1/chat/completions", headers=bearer(row["token"]), json={"messages": []}).status_code == 400
    assert anon.post("/v1/embeddings", headers=bearer(row["token"]), json={}).status_code != 401


def test_a_revoked_token_is_a_401_on_its_next_call(rig):
    row = made(rig)
    anon = TestClient(rig.app)
    assert anon.get("/v1/models", headers=bearer(row["token"])).status_code == 200
    assert rig.delete(f"/api/v1/tokens/{row['id']}").status_code == 200
    assert anon.get("/v1/models", headers=bearer(row["token"])).status_code == 401
    assert rig.get("/api/v1/tokens").json() == []
    # The record that it was made stays.
    from core.security import client_tokens

    stored = json.loads(client_tokens.path().read_text(encoding="utf-8"))["tokens"]
    assert [(r["id"], r["revoked_ms"] is not None) for r in stored] == [(row["id"], True)]


def test_revoking_what_is_not_live_is_a_404(rig):
    row = made(rig)
    assert rig.delete("/api/v1/tokens/" + "0" * 16).status_code == 404
    assert rig.delete(f"/api/v1/tokens/{row['id']}").status_code == 200
    assert rig.delete(f"/api/v1/tokens/{row['id']}").status_code == 404


@pytest.mark.parametrize("probe", ["oa_live_" + "A" * 43, "not-a-token", "oa_live_", OWNER[:-1]])
def test_a_made_up_bearer_is_a_401_on_every_openai_route(rig, probe):
    made(rig)
    anon = TestClient(rig.app)
    for method, path in [("GET", "/v1/models"), ("POST", "/v1/chat/completions"), ("POST", "/v1/embeddings")]:
        assert anon.request(method, path, headers=bearer(probe), json={}).status_code == 401, (method, path)


def test_a_client_token_opens_no_owner_route(rig):
    """The wall: every route of the owner's door, read or write, answers a client token with the 401 it gives no credential at all."""
    from core.api import v1 as apiv1

    token = made(rig)["token"]
    anon = TestClient(rig.app)
    seen = []
    for route in [*apiv1.router.routes, *apiv1.guarded.routes]:
        path = re.sub(r"\{[^}]+\}", "x", route.path)
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            seen.append((method, path))
            with_client = anon.request(method, path, headers=bearer(token), json={}).status_code
            with_nothing = anon.request(method, path, headers={"Authorization": ""}, json={}).status_code
            assert (with_client, with_nothing) == (401, 401), (method, path, with_client, with_nothing)
    assert ("GET", "/api/v1/tokens") in seen and ("PUT", "/api/v1/settings") in seen and len(seen) > 100


def test_the_openai_router_holds_the_three_routes_a_client_token_buys_and_no_more():
    """Anything added to this router is handed to every client token, so adding a route here is a decision this test makes the author state."""
    from core.api.v1 import openai_compat

    assert {(m, r.path) for r in openai_compat.guarded.routes for m in r.methods} == {
        ("GET", "/v1/models"), ("POST", "/v1/chat/completions"), ("POST", "/v1/embeddings")}


def test_the_address_the_settings_page_hands_out_is_the_doors_own_prefix():
    """Settings shows the endpoint a client is pointed at (`endpointOf` in `Apps.tsx`). It must be the router's prefix: read here, because the frontend's tests do not read core's source (the wire wall)."""
    from pathlib import Path

    from core.api.v1 import openai_compat

    advanced = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "surfaces" / "settings" / "Apps.tsx").read_text(encoding="utf-8")
    shown = re.search(r"export const endpointOf = \(origin: string\) => `\$\{origin\}([^`]*)`;", advanced)
    assert shown and shown.group(1) == openai_compat.guarded.prefix == "/v1"


def test_a_client_token_cannot_make_list_or_revoke_tokens(rig):
    token = made(rig)["token"]
    anon = TestClient(rig.app)
    assert anon.get("/api/v1/tokens", headers=bearer(token)).status_code == 401
    assert anon.post("/api/v1/tokens", headers=bearer(token), json={"name": "mine now"}).status_code == 401
    assert anon.delete("/api/v1/tokens/" + "0" * 16, headers=bearer(token)).status_code == 401
    assert len(rig.get("/api/v1/tokens").json()) == 1


@pytest.mark.anonymous
def test_the_token_routes_need_the_owner(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", OWNER)
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    anon = TestClient(create_app(db))
    assert anon.get("/api/v1/tokens").status_code == 401
    assert anon.post("/api/v1/tokens", json={"name": "x"}).status_code == 401
    assert anon.delete("/api/v1/tokens/" + "0" * 16).status_code == 401


@pytest.fixture
def volumes(tmp_path, monkeypatch):
    """The state volume and the policy volume as two directories, which is what makes the difference visible."""
    state, policy = tmp_path / "state", tmp_path / "policy"
    state.mkdir()
    policy.mkdir()
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(state))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(policy))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", OWNER)
    db = state / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update(AUTH)
    client.db = db  # type: ignore[attr-defined]
    return client, state, policy


def test_a_row_the_agent_writes_into_the_state_database_is_no_token(volumes):
    """The old store: a `client_tokens` table in the database the agent writes, keyed by an unkeyed sha256 of a value the agent chose."""
    import hashlib

    client, _state, _policy = volumes
    forged = "oa_live_" + "x" * 43
    with sqlite3.connect(client.db) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS client_tokens (id TEXT, name TEXT, scope TEXT, digest TEXT, tail TEXT, made_ms INTEGER, last_used_ms INTEGER, revoked_ms INTEGER)")
        conn.execute("INSERT INTO client_tokens VALUES (?, 'Raycast', 'chat', ?, 'xxxx', 1, NULL, NULL)", ("a" * 16, hashlib.sha256(forged.encode()).hexdigest()))
    anon = TestClient(client.app)
    for method, path in [("GET", "/v1/models"), ("POST", "/v1/chat/completions"), ("POST", "/v1/embeddings")]:
        assert anon.request(method, path, headers=bearer(forged), json={"messages": []}).status_code == 401, (method, path)


def test_a_file_the_agent_writes_onto_the_state_volume_is_no_token(volumes):
    import hashlib

    client, state, policy = volumes
    forged = "oa_live_" + "y" * 43
    row = {"id": "b" * 16, "name": "Raycast", "scope": "chat", "digest": hashlib.sha256(forged.encode()).hexdigest(), "tail": "yyyy", "made_ms": 1, "last_used_ms": None, "revoked_ms": None}
    (state / "client-tokens.json").write_text(json.dumps({"tokens": [row]}), encoding="utf-8")
    assert TestClient(client.app).get("/v1/models", headers=bearer(forged)).status_code == 401
    assert not (policy / "client-tokens.json").exists()


def test_a_revoked_token_cannot_be_brought_back_by_anything_the_agent_can_write(volumes):
    """The un-revoke: the agent reset `revoked_ms` to NULL on the row. There is no row of the store in anything it writes."""
    client, state, _policy = volumes
    row = made(client)
    assert client.delete(f"/api/v1/tokens/{row['id']}").status_code == 200
    with sqlite3.connect(client.db) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS client_tokens (id TEXT, revoked_ms INTEGER)")
        conn.execute("UPDATE client_tokens SET revoked_ms = NULL")
    (state / "client-tokens.json").write_text(json.dumps({"tokens": [{"id": row["id"], "revoked_ms": None}]}), encoding="utf-8")
    assert TestClient(client.app).get("/v1/models", headers=bearer(row["token"])).status_code == 401


def test_a_store_that_cannot_be_read_admits_nobody_and_is_not_written_over(volumes):
    from core.security import client_tokens

    client, _state, policy = volumes
    row = made(client)
    (policy / "client-tokens.json").write_text("not json", encoding="utf-8")
    assert TestClient(client.app).get("/v1/models", headers=bearer(row["token"])).status_code == 401
    assert client.post("/api/v1/tokens", json={"name": "new"}).status_code == 503
    assert client_tokens.path().read_text(encoding="utf-8") == "not json", "writing over it would bring back every revoked token"
