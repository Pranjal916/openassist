"""The agent has a hop to the console and no bearer that opens it."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.plugins.adapters import policystore
from tests.doubles import fresh_db
from tests.plugins.widgets import install

API_BEARER = "the-owners-bearer-not-a-real-secret"
CELL_TOKEN = "the-shared-cell-bearer-not-a-real-secret"
TURN = "a-live-turn-capability-not-a-real-secret"
AGENT_HOLDS = {
    "nothing": {},
    "the shared cell token": {"Authorization": f"Bearer {CELL_TOKEN}"},
    "a live turn capability": {"Authorization": f"Bearer {TURN}"},
}
#: The mutating routes that take a turn capability (`core/api/v1/roomdoor.py`, the `courier` router).
COURIER = {("POST", "/api/v1/courier/ingest"), ("POST", "/api/v1/courier/task"), ("POST", "/api/v1/courier/report"),
           ("POST", "/api/v1/courier/memory"), ("POST", "/api/v1/courier/page")}
#: Producing a credential is the door's job, so these two cannot ask for one; `test_api_contract.ALLOWLIST` names them
#: and `test_account.py` pins that the agent's name is refused. Neither is called here (the second creates the account).
THE_DOOR = {("POST", "/api/v1/login"), ("POST", "/api/v1/setup")}
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def fill(path: str, params: dict[str, str]) -> str:
    for name, kind in params.items():
        path = path.replace("{" + name + "}", "1" if kind in ("integer", "number") else "x")
    return path


def mutating_routes(app) -> list[tuple[str, str, str]]:
    """Every (method, concrete path, path template) the console answers that is not a read, from the openapi schema."""
    found = []
    for template, methods in app.openapi()["paths"].items():
        for method, op in methods.items():
            if method.upper() in MUTATING and template.startswith(("/api/", "/v1/")):
                params = {p["name"]: (p.get("schema") or {}).get("type", "string")
                          for p in op.get("parameters", []) if p.get("in") == "path"}
                found.append((method.upper(), fill(template, params), template))
    return sorted(found)


@pytest.fixture
def console(tmp_path, monkeypatch):
    for key, value in {"OPENASSIST_DATA_DIR": tmp_path, "OPENASSIST_POLICY_DIR": tmp_path / "policy",
                       "OPENASSIST_DB": tmp_path / "openassist.db", "OPENASSIST_API_TOKEN": API_BEARER,
                       "OPENASSIST_CELL_TOKEN": CELL_TOKEN, "OPENASSIST_BRAINS_DIR": tmp_path / "brains",
                       "OPENASSIST_BRIDGE_TOKEN_FILE": tmp_path / "bridge_token",
                       "OPENASSIST_AUDIT_DIR": tmp_path / "audit"}.items():
        monkeypatch.setenv(key, str(value))
    (tmp_path / "audit").mkdir()
    monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == TURN, "t-1"))
    store = policystore.files()
    install(store)
    install(store, name="gadgets")
    fresh_db(tmp_path / "openassist.db").close()
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers["Authorization"] = ""
    return client, tmp_path / "policy"


def call(client: TestClient, method: str, path: str, headers: dict) -> int:
    request = getattr(client, method.lower())
    return (request(path, headers=headers) if method == "DELETE" else request(path, json={}, headers=headers)).status_code


def test_nothing_the_agent_holds_opens_a_route_that_writes_and_the_store_is_untouched_after_every_try(console):
    client, policy = console
    before = snapshot(policy)
    assert any(name.startswith("plugins/widgets/") for name in before), "the store must hold something to be left alone"
    opened = []
    for method, path, template in mutating_routes(client.app):
        if (method, template) in THE_DOOR:
            continue
        for who, headers in AGENT_HOLDS.items():
            status = call(client, method, path, headers)
            if status != 401 and not ((method, template) in COURIER and who == "a live turn capability"):
                opened.append(f"{method} {template} answered {status} to {who}")
    assert opened == [], "\n".join(opened)
    assert snapshot(policy) == before


def test_the_walk_covers_the_surface_it_claims_to(console):
    client, _ = console
    routes = {(method, template) for method, _path, template in mutating_routes(client.app)}
    assert len(routes) >= 40, f"only {len(routes)} mutating routes found: the walk is not reading the route table"
    assert COURIER <= routes and THE_DOOR <= routes
    names = " ".join(template for _m, template in routes)
    for sensitive in ("/approvals", "/vault", "/providers", "/settings"):
        assert sensitive in names, f"no mutating route under {sensitive}: the walk is missing a family of routes"


@pytest.mark.parametrize("route", ["/api/v1/courier/ingest", "/api/v1/courier/task", "/api/v1/courier/report", "/api/v1/courier/memory", "/api/v1/courier/page"])
def test_control_the_courier_does_open_to_a_turn_capability_and_to_nothing_else_the_agent_holds(console, route):
    client, _ = console
    answers = {who: call(client, "POST", route, headers) for who, headers in AGENT_HOLDS.items()}
    assert answers["a live turn capability"] != 401, "the stubbed capability opens nothing, so every 401 above means nothing"
    assert answers["nothing"] == answers["the shared cell token"] == 401


def test_control_the_owners_bearer_opens_what_the_agents_credentials_do_not(console):
    client, _ = console
    owner = {"Authorization": f"Bearer {API_BEARER}"}
    for who, headers in AGENT_HOLDS.items():
        assert client.get("/api/v1/runs", headers=headers).status_code == 401, who
    assert client.get("/api/v1/runs", headers=owner).status_code == 200


def test_nothing_the_agent_holds_reads_the_calls_parked_for_the_owner(console):
    """`GET /parked` describes what the sentinel kept for the owner's morning (the exact call, what the run read, what the night refused). The agent has a
    hop to the console and none of the owner's credentials: each of the three it holds is refused, and the owner's bearer opens the same route."""
    client, _ = console
    for who, headers in AGENT_HOLDS.items():
        assert client.get("/api/v1/parked", headers=headers).status_code == 401, who
    opened = client.get("/api/v1/parked", headers={"Authorization": f"Bearer {API_BEARER}"})
    assert opened.status_code == 200 and opened.json()["readable"] is True, "the control: the owner's bearer opens it"

