"""The broker's API on its routes, and the `core.sandbox` driver that speaks it."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from core.rooms.adapters.http import create_app
from core.rooms.app.broker import Answer
from core.rooms.domain.grants import Grants
from core.sandbox.rooms import RoomsBroker, RoomsError
from core.workload.spec import parse
from tests.rooms.conftest import IMAGE, TICKET, TRACE, derived

SPEC = derived()
HEADERS = {"X-Room-Ticket": TICKET, "X-Room-Trace": TRACE}


@pytest.fixture
def client(broker, images):
    return TestClient(create_app(broker, images, Grants()), client=("agent", 50000))


def _bridge(client):
    """The driver's transport, pointed at the app instead of a socket."""
    def transport(method, path, body, headers):
        reply = client.request(method, path, json=body, headers=headers)
        return reply.status_code, reply.json()
    return transport


def test_health_says_the_listener_is_up_and_whether_the_engine_answers(client, fake_docker):
    assert client.get("/healthz").json() == {"ok": True, "engine": True, "runtimes": ["runc"]}
    fake_docker.up = False
    assert client.get("/healthz").json() == {"ok": True, "engine": False, "runtimes": []}


def test_the_probe_is_answered_while_every_thread_the_calls_may_use_is_held(broker, images, monkeypatch):
    """The watchdog asks `/healthz` through the broker's own listener."""
    held, release, inside = threading.Lock(), threading.Event(), [0]

    def slow_call(*_args):
        with held:
            inside[0] += 1
        release.wait(30)
        return Answer({}, {})

    monkeypatch.setattr(broker, "call", slow_call)
    body = {"tool": "t", "ticket": "x"}
    probe: list = []
    with TestClient(create_app(broker, images, Grants()), client=("agent", 50000)) as client:
        calls = [threading.Thread(target=client.post, args=(f"/v1/rooms/{n:016x}/call",), kwargs={"json": body}, daemon=True) for n in range(48)]
        try:
            for thread in calls:
                thread.start()
            for _ in range(200):
                if inside[0] >= 40:
                    break
                threading.Event().wait(0.05)
            assert inside[0] >= 40, "the calls did not fill the server's threads"
            asker = threading.Thread(target=lambda: probe.append(client.get("/healthz").json()), daemon=True)
            asker.start()
            asker.join(5)
            assert probe == [{"ok": True, "engine": True, "runtimes": ["runc"]}], "the probe waited behind the calls"
        finally:
            release.set()
            for thread in calls:
                thread.join(10)


def test_the_probe_threads_are_let_go_when_the_app_shuts_down(broker, images, monkeypatch):
    """Every app owns a pool for its probe; a pool nobody shuts down is joined at interpreter exit, so one hung engine ping holds the whole process (and each test's app adds a pool)."""
    shut: list[dict] = []

    class Pool(ThreadPoolExecutor):
        def shutdown(self, wait=True, *, cancel_futures=False):
            shut.append({"wait": wait, "cancel_futures": cancel_futures})
            super().shutdown(wait=wait, cancel_futures=cancel_futures)

    monkeypatch.setattr("core.rooms.adapters.http.ThreadPoolExecutor", Pool)
    with TestClient(create_app(broker, images, Grants()), client=("agent", 50000)) as client:
        assert client.get("/healthz").status_code == 200
        assert shut == []
    assert shut == [{"wait": False, "cancel_futures": True}]


def test_the_listing_carries_the_memory_a_room_holds_and_null_when_the_engine_cannot_say(client, fake_docker):
    assert client.post("/v1/rooms", json=SPEC, headers=HEADERS).status_code == 201
    (row,) = client.get("/v1/rooms").json()["rooms"]
    assert row["memory_bytes"] == 41_000_000
    fake_docker.stats_down = True
    (row,) = client.get("/v1/rooms").json()["rooms"]
    assert row["memory_bytes"] is None


def test_the_lean_listing_takes_no_memory_sample(client, broker, monkeypatch):
    """`?stats=0` (a chat's kept-room chip, polled): each room's memory is a docker stats call, so the lean list asks the engine for none."""
    assert client.post("/v1/rooms", json=SPEC, headers=HEADERS).status_code == 201
    sampled: list[str] = []
    real = broker.memory
    monkeypatch.setattr(broker, "memory", lambda room: sampled.append(room) or real(room))
    (row,) = client.get("/v1/rooms", params={"stats": 0}).json()["rooms"]
    (driven,) = RoomsBroker(_bridge(client)).live(stats=False)
    assert row["memory_bytes"] is None and driven["memory_bytes"] is None and sampled == []
    (row,) = client.get("/v1/rooms").json()["rooms"]
    assert row["memory_bytes"] == 41_000_000 and sampled == [row["room"]], "control: the full list samples each room"
    assert client.get("/v1/rooms", params={"stats": 2}).status_code == 400


def test_the_listing_names_the_hosts_a_room_may_reach_and_the_turn_that_bought_it(client, fake_docker):
    """The Overview draws a room's egress hosts and ties a live room to its turn: both are the audit row's own, never the caller's say."""
    assert client.post("/v1/rooms", json=derived(hosts=["api.example.org"]), headers=HEADERS).status_code == 201
    (row,) = client.get("/v1/rooms").json()["rooms"]
    assert row["hosts"] == ["api.example.org"] and row["trace"] == TRACE


def test_a_room_is_started_read_listed_and_stopped_over_the_routes(client, fake_docker):
    started = client.post("/v1/rooms", json=SPEC, headers=HEADERS)
    assert started.status_code == 201
    room = started.json()["room"]
    got = client.get(f"/v1/rooms/{room}").json()
    assert (got["state"], got["image"], got["stopped"]) == ("running", IMAGE, None)
    assert [r["room"] for r in client.get("/v1/rooms").json()["rooms"]] == [room]

    stopped = client.delete(f"/v1/rooms/{room}")
    assert stopped.status_code == 200 and stopped.json() == {"room": room, "exit": 143}
    assert client.get("/v1/rooms").json() == {"rooms": []}
    assert client.get(f"/v1/rooms/{room}").json()["state"] == "stopped"
    assert client.delete(f"/v1/rooms/{room}").status_code == 404


@pytest.mark.parametrize(("body", "status", "code"), [
    ({**SPEC, "image": "alpine"}, 403, "image_named"),
    ({"image": IMAGE}, 400, "bad_spec"),
    ({**SPEC, "privileged": True}, 403, "privileged"),
    ({**SPEC, "mounts": [{"src": "/etc", "dst": "/e"}]}, 403, "mounts_named"),
    ({**SPEC, "network": "host"}, 403, "host_network"),
    ({**SPEC, "devices": []}, 400, "bad_spec"),
])
def test_a_refusal_is_a_403_with_the_policys_code_and_a_bad_spec_a_400(client, fake_docker, body, status, code):
    reply = client.post("/v1/rooms", json=body, headers=HEADERS)
    assert reply.status_code == status
    assert reply.json()["error"]["code"] == code and fake_docker.created == []


def test_an_engine_failure_is_a_502_an_unknown_room_a_404_and_a_malformed_request_a_400(client, fake_docker):
    fake_docker.refuse_start = True
    assert client.post("/v1/rooms", json=SPEC, headers=HEADERS).json()["error"]["code"] == "engine"
    assert client.get("/v1/rooms/" + "0" * 16).status_code == 404
    malformed = client.get("/v1/rooms/not-a-room-id")
    assert (malformed.status_code, malformed.json()["error"]["code"]) == (400, "bad_request")
    assert client.post("/v1/rooms", json=["not", "an", "object"], headers=HEADERS).json()["error"]["code"] == "bad_request"


def test_the_broker_serves_no_docs_and_no_route_beyond_its_five(client):
    for path in ("/docs", "/redoc", "/openapi.json", "/v1/exec", "/"):
        assert client.get(path).status_code == 404


def test_the_driver_starts_reads_lists_and_stops_a_room_through_the_broker(client):
    driver = RoomsBroker(_bridge(client))
    room = driver.start(parse(derived()), TICKET, TRACE)
    assert driver.state(room)["state"] == "running"
    assert [r["room"] for r in driver.live()] == [room]
    assert driver.stop(room) == 143
    assert driver.live() == []


def test_the_drivers_errors_are_the_brokers_code_and_status(client):
    driver = RoomsBroker(_bridge(client))
    with pytest.raises(RoomsError) as refused:
        driver.start(parse({**derived(), "image": "alpine:latest"}), TICKET, TRACE)
    assert (refused.value.status, refused.value.code) == (403, "image_named")
    with pytest.raises(RoomsError) as unticketed:
        driver.start(parse(derived()), "", "")
    assert (unticketed.value.status, unticketed.value.code) == (403, "ticket_required")
    with pytest.raises(RoomsError) as privileged:
        driver.start(parse(derived(privileged=True)), TICKET, TRACE)
    assert privileged.value.code == "privileged"
    with pytest.raises(RoomsError) as missing:
        driver.state("0" * 16)
    assert (missing.value.status, missing.value.code) == (404, "no_such_room")


def _says(*names):
    return lambda box: (0, b"".join(n.encode() + b"\0" for n in names), b"")


def test_the_folder_list_is_names_and_a_refused_directory_is_a_403_with_the_mount_rules_code(broker, images, fake_docker):
    console = TestClient(create_app(broker, images, Grants()), client=("console", 50000))
    fake_docker.run = _says("alice", "bob")
    assert console.get("/v1/folders").json() == {"path": "/home", "root": "/home", "folders": ["alice", "bob"], "truncated": False,
                                                   "pickable": False, "home": False}
    assert console.get("/v1/folders", params={"path": "/home/alice"}).json()["path"] == "/home/alice"

    refused = console.get("/v1/folders", params={"path": "/etc"})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "mount_system" and "/etc" in refused.json()["error"]["msg"]
    assert console.get("/v1/folders", params={"path": "x" * 5000}).status_code == 400, "a path longer than any is not a shape this route reads"

    fake_docker.up = False
    assert console.get("/v1/folders").status_code in (403, 502), "an engine that does not answer is an error, not an empty list"


def test_the_driver_reads_the_list_and_carries_a_refusal_as_its_own_error(client, fake_docker):
    fake_docker.run = _says("docs")
    driver = RoomsBroker(_bridge(TestClient(client.app, client=("console", 50000))))
    assert driver.folders()["folders"] == ["docs"]
    assert driver.folders("/home/me")["path"] == "/home/me"
    with pytest.raises(RoomsError) as caught:
        driver.folders("/proc/1/root")
    assert caught.value.status == 403 and caught.value.code == "mount_system"
