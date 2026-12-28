"""The vault admits each service only to the routes the policy grants it.

`services.vault` in `config/policy.json` lists, per service the hop table admits to the vault, the routes
it may reach. These walls hold the block to the routes the app serves (a census over `app.openapi()`, like
`test_hostd_scopes.py`), to the hop table, and to the request: a caller outside its grants is refused
`service-not-granted` even with the console's full bearer. Each refusal has a control that passes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.util import hops
from hostd import identity
from tests.security.attacks import attack
from hostd.server import create_app

pytestmark = pytest.mark.anonymous

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "config" / "policy.json"
TABLE = ROOT / "deploy" / "uids.table"
FULL = "full-token-not-a-real-secret"
ENGINE = "engine-token-not-a-real-secret"
BEARER = {"Authorization": f"Bearer {FULL}"}
REFUSED = "service-not-granted"


def _block() -> dict:
    return json.loads(POLICY.read_text(encoding="utf-8"))["services"]["vault"]


@pytest.fixture
def behind_the_hop_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(hops.HOP_DIR_ENV, str(tmp_path / "hops"))
    monkeypatch.setenv(hops.TABLE_ENV, str(TABLE))


def as_service(who: str) -> TestClient:
    """`hops.gated` names the connecting uid as the request's client; so does this."""
    return TestClient(create_app(token=FULL, engine_token=ENGINE), client=(who, 0))


def granted_somewhere() -> set[str]:
    return {route for routes in _block().values() for route in routes}


@attack("idn-06")
def test_every_vault_route_is_granted_to_at_least_one_service(behind_the_hop_gate):
    served = {path for path in as_service("console").app.openapi()["paths"]}
    granted = granted_somewhere()
    assert not served - granted, f"routes no service is granted: {sorted(served - granted)}"
    assert not granted - served, f"grants naming a route the vault does not serve: {sorted(granted - served)}"


@attack("idn-06")
def test_the_agent_is_refused_what_changes_custody_even_with_the_full_bearer(behind_the_hop_gate):
    agent = as_service("agent")
    for method, path in [("put", "/v1/providers/openai/key"), ("delete", "/v1/providers/openai/key"),
                         ("get", "/v1/account"),
                         ("post", "/v1/connect/gmail/start")]:
        got = getattr(agent, method)(path, headers=BEARER)
        assert got.status_code in (401, 403) and REFUSED in got.text and "services.vault" in got.text, (
            method, path, got.status_code, got.text)
    # Control: the console, with the same bearer, is not refused by the gate on the same route; the route
    # answers on its merits (an empty body is a 4xx that is not the gate's).
    got = as_service("console").put("/v1/providers/openai/key", headers=BEARER, json={})
    assert REFUSED not in got.text and got.status_code != 401, (got.status_code, got.text)


@attack("idn-06")
def test_the_edge_is_refused_the_model_route_and_the_agent_is_not(behind_the_hop_gate):
    got = as_service("edge").post("/v1/anthropic/v1/messages", headers=BEARER, json={})
    assert got.status_code == 403 and REFUSED in got.text, (got.status_code, got.text)
    # Control: the agent on the same route passes the gate, and the route refuses a path it does not carry itself.
    got = as_service("agent").get("/v1/anthropic/v1/nothing", headers=BEARER)
    assert got.status_code == 404 and REFUSED not in got.text, (got.status_code, got.text)


@attack("idn-06")
@pytest.mark.parametrize("host", ["172.18.0.5", "10.213.77.9", "192.168.65.1", "testclient"])
def test_a_tcp_peer_is_unnamed_and_refused_everything(behind_the_hop_gate, host):
    """A TCP peer has no uid: whatever address it dials from, no hop caller is named."""
    for method, path, headers in [("post", "/v1/anthropic/v1/messages", {"Authorization": f"Bearer {ENGINE}"}),
                                  ("get", "/healthz", {}), ("put", "/v1/providers/openai/key", BEARER)]:
        got = getattr(as_service(host), method)(path, headers=headers)
        assert got.status_code == 403 and REFUSED in got.text and "unnamed peer" in got.text, (host, path, got.text)


@attack("idn-06")
def test_loopback_is_the_vaults_own_healthcheck_and_reaches_healthz_only(behind_the_hop_gate):
    c = as_service("127.0.0.1")
    assert c.get("/healthz").status_code == 200
    got = c.post("/v1/anthropic/v1/messages", headers={"Authorization": f"Bearer {ENGINE}"}, json={})
    assert got.status_code == 403 and REFUSED in got.text


@attack("idn-06")
def test_no_service_but_the_console_is_granted_a_custody_route_by_path(behind_the_hop_gate):
    """Grants match by path, scopes by (method, path): a path the agent holds must carry no `full` method."""
    from hostd.server import ROUTE_SCOPES
    block = _block()
    holders = {"agent": block["agent"], "rooms": block["rooms"]}
    full = {path for (_, path), scope in ROUTE_SCOPES.items() if scope == "full"}
    for name, routes in holders.items():
        assert not full & set(routes), f"{name} is granted a full-scoped path: {sorted(full & set(routes))}"
    assert full & set(block["console"]), "control: the console holds the full-scoped paths"


def _write(tmp_path: Path, block) -> Path:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"services": {"vault": block} if block is not None else {}}), encoding="utf-8")
    return path


@pytest.mark.parametrize("edit, key", [
    (lambda b: b.pop("rooms"), "services.vault.rooms"),
    (lambda b: b.update(runner=["/healthz"]), "services.vault.runner"),
    (lambda b: b.update(agent=[]), "services.vault.agent"),
    (lambda b: b.update(agent=["/healthz", "/healthz"]), "services.vault.agent"),
    (lambda b: b.update(agent=["healthz"]), "services.vault.agent"),
])
def test_the_policy_and_the_hop_table_must_agree_naming_the_key(behind_the_hop_gate, tmp_path, edit, key):
    block = _block()
    edit(block)
    with pytest.raises(identity.IdentityError, match=key.replace(".", r"\.")):
        identity.load(policy_path=_write(tmp_path, block))
    identity.load(policy_path=_write(tmp_path, _block()))      # control: the shipped block loads


def test_a_policy_without_the_block_refuses_to_start_naming_it(behind_the_hop_gate, tmp_path):
    with pytest.raises(identity.IdentityError, match=r"services\.vault"):
        identity.load(policy_path=_write(tmp_path, None))


def test_the_vault_image_copies_the_policy_it_reads():
    """The vault runs `openassist.Dockerfile`, which has no volume for config/: the block it reads is the
    one baked in at /app/config, so that directory must be copied whole."""
    lines = (ROOT / "deploy" / "openassist.Dockerfile").read_text(encoding="utf-8").splitlines()
    assert "COPY config/ ./config/" in [line.strip() for line in lines]


def test_only_the_console_may_ask_what_the_vault_holds_and_its_row_names_that_grant(
        behind_the_hop_gate, monkeypatch, tmp_path):
    from core.security import vault

    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    for service in ("agent", "edge", "sentinel"):
        got = as_service(service).get("/v1/vault", headers=BEARER)
        assert got.status_code in (401, 403) and REFUSED in got.text, (service, got.status_code, got.text)
    assert vault.audit_trail() == (), "a refused caller reached the vault"
    # Control: the console, with the same bearer, is answered, and what it read is attributed to it.
    held = as_service("console").get("/v1/vault", headers=BEARER)
    assert held.status_code == 200, held.text
    vault.LocalEncryptedStore(who="seed", because="seed").put("providers", "custom", {"key": "k"})
    assert as_service("console").get("/v1/vault", headers=BEARER).status_code == 200
    rows = [r for r in vault.audit_trail() if r.get("by") == "full:GET /v1/vault"]
    assert rows and {(r["actor"], r["grant"]) for r in rows} == {
        ("console", "services.vault.console>bearer:full")}
