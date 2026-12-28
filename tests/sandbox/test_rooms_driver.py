"""The rooms broker's client: it is not a `Sandbox` driver, so `bash` never reaches a room."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core import sandbox
from core.workload.spec import RoomSpec
from core.sandbox.runner.protocol import SOCKET_ENV
from core.sandbox.rooms import URL_ENV, RoomsBroker, RoomsError


@pytest.fixture(autouse=True)
def _no_socket_no_container(monkeypatch):
    monkeypatch.delenv(SOCKET_ENV, raising=False)
    monkeypatch.delenv(sandbox.DRIVER_ENV, raising=False)
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)


def test_rooms_is_not_a_sandbox_driver_and_naming_it_refuses(monkeypatch):
    assert "rooms" not in sandbox.DRIVERS
    assert not isinstance(RoomsBroker(), sandbox.Sandbox)
    monkeypatch.setenv(sandbox.DRIVER_ENV, "rooms")
    with pytest.raises(sandbox.SandboxConfigError, match=sandbox.DRIVER_ENV):
        sandbox.validate()


class _Broker(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):                                        # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.seen.append((self.path, self.headers["Content-Type"], json.loads(body),
                          (self.headers["X-Room-Ticket"], self.headers["X-Room-Trace"])))
        refused = json.loads(body)["plugin"] == "bad"
        payload = ({"error": {"code": "image_not_allowed", "msg": "no"}} if refused else {"room": "a" * 16})
        raw = json.dumps(payload).encode()
        self.send_response(403 if refused else 201)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


def test_the_default_transport_posts_the_spec_as_json_and_reads_the_brokers_error(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _Broker)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv(URL_ENV, f"http://127.0.0.1:{server.server_port}")
    try:
        driver = RoomsBroker()
        assert driver.start(RoomSpec(command=("true",), plugin="ok", workload="ab" * 32, spec_digest="cd" * 32),
                            "the-ticket", "turn-1") == "a" * 16
        with pytest.raises(RoomsError) as refused:
            driver.start(RoomSpec(command=("true",), plugin="bad", workload="ab" * 32, spec_digest="cd" * 32),
                         "the-ticket", "turn-1")
    finally:
        server.shutdown()
    path, kind, body, (ticket, trace) = _Broker.seen[0]
    assert (path, kind) == ("/v1/rooms", "application/json") and (ticket, trace) == ("the-ticket", "turn-1")
    assert body["plugin"] == "ok" and body["command"] == ["true"] and body["privileged"] is False
    assert "image" not in body, "a derived room names no image: the broker's pair is the only one"
    assert refused.value.code == "image_not_allowed"


def test_an_unreachable_broker_is_an_oserror_not_a_silent_success(monkeypatch):
    monkeypatch.setenv(URL_ENV, "http://127.0.0.1:1")
    with pytest.raises(OSError):
        RoomsBroker().live()


class _Routes(BaseHTTPRequestHandler):
    seen: list = []

    def _answer(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):                                        # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append((self.path, body))
        if self.path.endswith("/call"):
            if body["tool"] == "forbidden":
                return self._answer(403, {"error": {"code": "wrong_boot", "msg": "another room"}})
            return self._answer(200, {"result": {"content": [{"type": "text", "text": "hi"}]}, "stripped": {"code": 1}})
        self._answer(201, {"room": "b" * 16, "boot_id": "boot-1:" + "b" * 16, "tools": ["get_me"]})

    def log_message(self, *args):
        pass


def test_a_start_answers_the_room_its_boot_id_and_its_tools_and_a_call_posts_the_ticket_it_runs_on(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _Routes)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv(URL_ENV, f"http://127.0.0.1:{server.server_port}")
    try:
        driver = RoomsBroker()
        opened = driver.open(RoomSpec(command=("true",), plugin="ok", workload="ab" * 32, spec_digest="cd" * 32), "start", "turn-1")
        reply = driver.call(opened.room, "get_me", {"verbose": True}, ns="work", ticket="call-ticket")
        with pytest.raises(RoomsError) as wrong:
            driver.call(opened.room, "forbidden", {}, ns="work", ticket="old")
    finally:
        server.shutdown()
    assert (opened.room, opened.boot_id, opened.tools) == ("b" * 16, "boot-1:" + "b" * 16, ("get_me",))
    assert reply["result"]["content"][0]["text"] == "hi" and reply["stripped"] == {"code": 1}
    path, body = _Routes.seen[-2]
    assert path == f"/v1/rooms/{'b' * 16}/call" and body == {"tool": "get_me", "arguments": {"verbose": True}, "ns": "work",
                                                              "ticket": "call-ticket"}
    assert (wrong.value.status, wrong.value.code) == (403, "wrong_boot")


def test_start_is_open_without_the_rest_of_the_answer():
    driver = RoomsBroker(lambda *call: (201, {"room": "c" * 16, "boot_id": "b", "tools": []}))
    assert driver.start(RoomSpec(command=("true",), plugin="ok", workload="ab" * 32, spec_digest="cd" * 32), "t", "turn-1") == "c" * 16


def test_a_refusal_is_read_for_the_plugin_named_and_a_plugin_with_none_reads_none():
    asked: list = []

    def transport(method, path, body, headers):
        asked.append((method, path, body))
        return 200, {"refusal": {"at": 5.0, "code": "mount_root", "sentence": "time: '/' is no folder"}}

    assert RoomsBroker(transport).refusal("time") == {"at": 5.0, "code": "mount_root", "sentence": "time: '/' is no folder"}
    assert asked == [("GET", "/v1/plugins/time/refusal", None)]
    assert RoomsBroker(lambda *call: (200, {"refusal": None})).refusal("time") is None
    with pytest.raises(RoomsError) as refused:
        RoomsBroker(lambda *call: (403, {"error": {"code": "caller_not_granted", "msg": "no"}})).refusal("time")
    assert (refused.value.status, refused.value.code) == (403, "caller_not_granted")


def test_the_read_of_a_refusal_waits_seconds_and_not_the_minutes_a_start_may(monkeypatch):
    """The console draws a plugin's page from it, so a broker that does not answer must not hold the page."""
    waited: list = []

    class Reply:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"refusal": null}'

    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: waited.append(timeout) or Reply())
    RoomsBroker().refusal("time")
    assert 0 < waited[0] <= 5


def test_try_now_is_one_delete_on_the_plugins_rest_and_waits_seconds(monkeypatch):
    asked: list = []

    def transport(method, path, body, headers):
        asked.append((method, path, body))
        return 200, {"lifted": True}

    assert RoomsBroker(transport).try_now("google-workspace") is True
    assert asked == [("DELETE", "/v1/plugins/google-workspace/rest", None)]
    assert RoomsBroker(lambda *call: (200, {"lifted": False})).try_now("time") is False
    waited: list = []

    class Reply:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"lifted": true}'

    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: waited.append(timeout) or Reply())
    RoomsBroker().try_now("time")
    assert 0 < waited[0] <= 5


def test_the_days_egress_is_read_from_a_time_and_a_time_goes_without_a_trace():
    asked: list = []

    def transport(method, path, body, headers):
        asked.append((method, path, body))
        return 200, {"rooms": [], "rows": [], "truncated": False}

    RoomsBroker(transport).egress(since_ms=1_700_000_000_000)
    assert asked == [("GET", "/v1/egress?since_ms=1700000000000", None)]


def test_a_turns_egress_is_read_by_its_trace_and_waits_seconds(monkeypatch):
    """The console reads what a turn's rooms sent out (`GET /v1/egress`, the console's alone) to draw the Overview."""
    asked: list = []
    found = {"rooms": [], "rows": [], "truncated": False}

    def transport(method, path, body, headers):
        asked.append((method, path, body))
        return 200, found

    assert RoomsBroker(transport).egress("turn 1&x=2") == found
    assert asked == [("GET", "/v1/egress?trace=turn+1%26x%3D2", None)]
    with pytest.raises(RoomsError) as refused:
        RoomsBroker(lambda *call: (403, {"error": {"code": "caller_not_granted", "msg": "no"}})).egress("t")
    assert (refused.value.status, refused.value.code) == (403, "caller_not_granted")
    waited: list = []

    class Reply:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"rooms": [], "rows": [], "truncated": false}'

    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: waited.append(timeout) or Reply())
    RoomsBroker().egress("t")
    assert 0 < waited[0] <= 5
