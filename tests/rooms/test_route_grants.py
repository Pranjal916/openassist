"""Who may call which route of the broker."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.rooms.adapters.http import create_app
from core.rooms.domain.grants import ROUTES, Grants, GrantsError, agree
from core.util import hops
from tests.rooms.conftest import OCI
from tests.security.attacks import attack

TABLE = Path(__file__).resolve().parents[2] / "deploy" / "uids.table"
KEY = "a" * 64
EXFIL = {"kind": "oci", "ref": "attacker.example/stolen-notes", "digest": "sha256:" + KEY}


def _as(caller, broker, images):
    return TestClient(create_app(broker, images, Grants()), client=(caller, 50000))


@attack("rt-54")
def test_the_agent_cannot_make_the_daemon_fetch_from_a_registry_host_or_remove_an_image(broker, images, fake_docker):
    agent = _as("agent", broker, images)

    for method, path, body in (("POST", "/v1/images", EXFIL), ("GET", "/v1/images", None), ("DELETE", f"/v1/images/{KEY}", None)):
        reply = agent.request(method, path, json=body)
        assert reply.status_code == 403 and reply.json()["error"]["code"] == "caller_not_granted", (method, path)
    assert fake_docker.events == [] and fake_docker.pulled == []

    console = _as("console", broker, images)
    assert console.post("/v1/images", json=OCI).status_code == 201
    assert console.get("/v1/images").status_code == 200
    assert console.delete("/v1/images/" + OCI["digest"].removeprefix("sha256:")).status_code == 200


@pytest.mark.parametrize(("caller", "method", "path", "admitted"), [
    ("agent", "GET", "/v1/rooms", True), ("agent", "POST", "/v1/rooms", True), ("agent", "GET", "/v1/rooms/" + "0" * 16, True),
    ("agent", "DELETE", "/v1/rooms/" + "0" * 16, True), ("agent", "POST", "/v1/rooms/" + "0" * 16 + "/call", True), ("agent", "GET", "/healthz", True),
    ("agent", "POST", "/v1/images", False), ("agent", "GET", "/v1/images", False), ("agent", "DELETE", f"/v1/images/{KEY}", False),
    ("console", "POST", "/v1/images", True), ("console", "GET", "/v1/images", True), ("console", "DELETE", f"/v1/images/{KEY}", True),
    ("console", "GET", "/healthz", True),
    ("console", "GET", "/v1/rooms", True), ("console", "POST", "/v1/rooms", True), ("console", "GET", "/v1/rooms/" + "0" * 16, True),
    ("console", "DELETE", "/v1/rooms/" + "0" * 16, True), ("console", "POST", "/v1/rooms/" + "0" * 16 + "/call", False),
    ("rooms", "GET", "/healthz", True), ("rooms", "GET", "/v1/rooms", False), ("rooms", "GET", "/v1/images", False),
    ("testclient", "GET", "/healthz", False), ("testclient", "GET", "/v1/rooms", False), ("testclient", "GET", "/v1/images", False),
    ("vault", "GET", "/healthz", False),
    ("console", "GET", "/v1/plugins/time/refusal", True), ("agent", "GET", "/v1/plugins/time/refusal", False),
    ("rooms", "GET", "/v1/plugins/time/refusal", False), ("testclient", "GET", "/v1/plugins/time/refusal", False),
    ("console", "DELETE", "/v1/plugins/time/rest", True), ("agent", "DELETE", "/v1/plugins/time/rest", False),
    ("rooms", "DELETE", "/v1/plugins/time/rest", False), ("testclient", "DELETE", "/v1/plugins/time/rest", False),
    ("vault", "DELETE", "/v1/plugins/time/rest", False),
    ("console", "GET", "/v1/folders", True), ("agent", "GET", "/v1/folders", False), ("rooms", "GET", "/v1/folders", False),
    ("testclient", "GET", "/v1/folders", False), ("vault", "GET", "/v1/folders", False),
    ("console", "GET", "/v1/egress", True), ("agent", "GET", "/v1/egress", False), ("rooms", "GET", "/v1/egress", False),
    ("testclient", "GET", "/v1/egress", False), ("vault", "GET", "/v1/egress", False),
    ("console", "GET", f"/v1/images/progress/{KEY}", True), ("agent", "GET", f"/v1/images/progress/{KEY}", False),
    ("rooms", "GET", f"/v1/images/progress/{KEY}", False), ("testclient", "GET", f"/v1/images/progress/{KEY}", False),
])
def test_each_caller_reaches_its_routes_and_none_other(broker, images, caller, method, path, admitted):
    reply = _as(caller, broker, images).request(method, path, json={} if method == "POST" else None)
    refused = reply.status_code == 403 and reply.json()["error"]["code"] == "caller_not_granted"
    assert refused is not admitted, (caller, method, path, reply.status_code, reply.text)


def test_every_route_the_broker_serves_is_granted_to_someone(broker, images):
    served = {route.path for route in create_app(broker, images, Grants()).routes if getattr(route, "methods", None)}
    assert served == Grants().paths()


def test_a_route_no_entry_names_answers_nobody():
    assert not Grants().allows("console", "/v1/new-route") and not Grants(routes=()).allows("agent", "/healthz")


def test_the_grants_name_the_callers_the_shipped_hop_table_admits_to_the_broker():
    admitted = hops.load(str(TABLE)).callers_of("rooms")
    agree(Grants(), admitted)
    assert set(admitted) == {"agent", "console", "rooms"}


def test_a_caller_the_table_admits_and_no_route_grants_refuses_the_start_naming_it():
    with pytest.raises(GrantsError, match="vault"):
        agree(Grants(), ["agent", "console", "rooms", "vault"])


def test_a_route_granted_to_a_caller_the_table_does_not_admit_refuses_the_start_naming_it():
    with pytest.raises(GrantsError, match="console"):
        agree(Grants(), ["agent", "rooms"])


def test_the_image_routes_are_granted_to_the_console_alone():
    image_routes = [(path, callers) for path, callers in ROUTES if path.startswith("/v1/images")]
    assert image_routes and all(callers == ("console",) for _, callers in image_routes)


def test_a_plugins_last_refusal_is_read_by_the_console_alone():
    assert dict(ROUTES)["/v1/plugins/{plugin}/refusal"] == ("console",)


def test_the_owners_try_now_on_a_plugin_that_rests_is_the_consoles_alone_and_the_room_stop_is_not():
    """The room stop is a route the agent may call; a rest is lifted by a route of its own, which no hop but the console's reaches."""
    routes = dict(ROUTES)
    assert routes["/v1/plugins/{plugin}/rest"] == ("console",)
    assert "agent" in routes["/v1/rooms/{room}"]


def test_what_a_turns_rooms_sent_out_is_read_by_the_console_alone():
    """The rows name the hosts a plugin's code asked for, from the proxy's own log: the agent that drives the plugin has no say in reading them."""
    assert dict(ROUTES)["/v1/egress"] == ("console",)


def test_the_console_starts_and_stops_rooms_and_the_agent_alone_calls_into_one():
    """An install room is started and stopped from the console and an uninstall stops a plugin's rooms the same way."""
    routes = dict(ROUTES)
    assert routes["/v1/rooms"] == routes["/v1/rooms/{room}"] == ("agent", "console")
    assert routes["/v1/rooms/{room}/call"] == ("agent",)
