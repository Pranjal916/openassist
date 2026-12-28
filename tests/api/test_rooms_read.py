"""`GET /rooms`: which plugins have a room running, from the rooms broker's list and nothing else."""

from __future__ import annotations

import importlib
import urllib.error

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.sandbox.rooms import RoomsError
from tests.doubles import fresh_db

from core.sandbox.rooms import URL_ENV

rooms_route = importlib.import_module("core.api.v1.rooms")
TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOW = 1_787_000_000.0


class Broker:
    def __init__(self, rows=None, fail: Exception | None = None) -> None:
        self.rows, self.fail = rows or [], fail

    def live(self, *, stats=True):
        self.stats = stats
        if self.fail:
            raise self.fail
        return self.rows

    def stop(self, room):
        self.stopped = room
        return 0


def room(plugin="widgets", started=NOW - 90.4, **over):
    return {"room": "r" * 16, "plugin": plugin, "digest": "sha256:" + "0f" * 32, "image": "ghcr.io/example/widgets", "mounts": ["/Users/example/docs:/data:rw"],
            "network": "net", "started": started, "stopped": None, "exit": None, "secrets": ["widgets-token"], "runtime": "runc", "busy": False, **over}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv(URL_ENV, "http://rooms")
    monkeypatch.setattr(rooms_route.time, "time", lambda: NOW)
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update(AUTH)
    return client


def serve(monkeypatch, broker: Broker) -> None:
    monkeypatch.setattr(rooms_route, "RoomsBroker", lambda: broker)


def test_a_plugins_room_is_listed_with_how_long_it_has_run_and_whether_a_call_is_running_in_it(api, monkeypatch):
    serve(monkeypatch, Broker([room(), room("gadgets", NOW - 3600, busy=True, room="s" * 16)]))
    got = api.get("/api/v1/rooms")
    assert got.status_code == 200
    assert got.json() == [
        {"plugin": "widgets", "room": "r" * 16, "up_s": 90, "busy": False, "runtime": "runc", "memory_bytes": None, "chat": ""},
        {"plugin": "gadgets", "room": "s" * 16, "up_s": 3600, "busy": True, "runtime": "runc", "memory_bytes": None, "chat": ""}]


def test_a_room_carries_the_memory_its_container_holds_when_the_engine_said_and_null_when_it_did_not(api, monkeypatch):
    serve(monkeypatch, Broker([room(memory_bytes=43_000_000), room("none", memory_bytes=None, room="s" * 16), room("odd", memory_bytes=-5, room="t" * 16),
                               room("text", memory_bytes="41 MB", room="u" * 16), room("flag", memory_bytes=True, room="v" * 16), room("old", room="w" * 16)]))
    assert [r["memory_bytes"] for r in api.get("/api/v1/rooms").json()] == [43_000_000, None, None, None, None, None]


def test_the_answer_carries_no_mount_host_secret_or_image_of_the_brokers_row(api, monkeypatch):
    serve(monkeypatch, Broker([room()]))
    (row,) = api.get("/api/v1/rooms").json()
    assert set(row) == {"plugin", "room", "up_s", "busy", "runtime", "memory_bytes", "chat"}
    text = api.get("/api/v1/rooms").text
    for word in ("widgets-token", "/Users/example", "ghcr.io", "sha256:", "net"):
        assert word not in text.replace("runtime", "")


def test_a_room_that_is_no_plugins_is_not_listed(api, monkeypatch):
    serve(monkeypatch, Broker([room(plugin=""), room("widgets")]))
    assert [r["plugin"] for r in api.get("/api/v1/rooms").json()] == ["widgets"]


def test_a_stack_with_no_broker_named_has_no_room_running_and_asks_nobody(api, monkeypatch):
    """A host with no rooms, or a test rig: nothing can be asked, and nothing runs. The answer is the empty list, not a 503."""
    monkeypatch.delenv(URL_ENV)
    serve(monkeypatch, Broker(fail=OSError("must not be asked")))
    got = api.get("/api/v1/rooms")
    assert (got.status_code, got.json()) == (200, [])


def test_no_room_running_is_an_empty_list(api, monkeypatch):
    serve(monkeypatch, Broker([]))
    assert api.get("/api/v1/rooms").json() == []


def test_a_broker_that_refuses_the_connection_is_a_failed_read_and_never_no_room_running(api, monkeypatch):
    """A named broker nothing listens for has crashed or been stopped: the rail must say it could not read, not that no room runs."""
    for refused in (ConnectionRefusedError("refused"), urllib.error.URLError(ConnectionRefusedError("refused"))):
        serve(monkeypatch, Broker(fail=refused))
        got = api.get("/api/v1/rooms")
        assert got.status_code == 503 and got.json()["error"] == "rooms_unreachable"
        assert "refused the connection" in got.text


@pytest.mark.parametrize("fail", [RoomsError(502, "engine", "the broker refused"), OSError("no route"), TimeoutError("slow"), urllib.error.URLError(OSError("name not known"))])
def test_a_broker_that_cannot_be_asked_is_a_503_that_says_so_and_never_an_empty_list(api, monkeypatch, fail):
    serve(monkeypatch, Broker(fail=fail))
    got = api.get("/api/v1/rooms")
    assert got.status_code == 503 and got.json()["error"] == "rooms_unreachable"


@pytest.mark.parametrize("rows", [[{"plugin": "widgets"}], [{"plugin": "widgets", "room": "r", "started": "yesterday"}]])
def test_a_list_that_is_not_the_shape_of_rooms_is_a_503_and_not_a_guess(api, monkeypatch, rows):
    serve(monkeypatch, Broker(rows))
    got = api.get("/api/v1/rooms")
    assert got.status_code == 503 and got.json()["error"] == "rooms_unreadable"


@pytest.mark.anonymous
def test_it_is_the_owners_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    serve(monkeypatch, Broker([room()]))
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    assert TestClient(create_app(db)).get("/api/v1/rooms").status_code == 401
    assert TestClient(create_app(db), headers=AUTH).get("/api/v1/rooms").status_code == 200


def test_a_room_kept_for_a_chat_names_it_and_its_close_stops_that_room_alone(api, monkeypatch):
    """The chat's "Browser open · Close" (`BrowserDock.tsx`): only a room kept for a chat is closed from it; a turn's own room is the turn's."""
    broker = Broker([room("browser", chat="chat-1"), room("widgets", room="s" * 16)])
    serve(monkeypatch, broker)
    assert [r["chat"] for r in api.get("/api/v1/rooms").json()] == ["chat-1", ""]
    assert api.delete(f"/api/v1/rooms/{'s' * 16}").status_code == 409 and not hasattr(broker, "stopped")
    assert api.delete(f"/api/v1/rooms/{'t' * 16}").status_code == 404
    closed = api.delete(f"/api/v1/rooms/{'r' * 16}")
    assert (closed.status_code, closed.json(), broker.stopped) == (200, {"closed": "r" * 16}, "r" * 16)


def test_the_lean_list_asks_the_broker_for_no_memory_sample(api, monkeypatch):
    """`?stats=0` is what the chat's kept-room chip polls (`BrowserDock.tsx`): passed to the broker, which then samples no room; a close needs none either."""
    broker = Broker([room("browser", chat="chat-1")])
    serve(monkeypatch, broker)
    assert api.get("/api/v1/rooms", params={"stats": 0}).json()[0]["chat"] == "chat-1" and broker.stats is False
    assert api.get("/api/v1/rooms").status_code == 200 and broker.stats is True, "control: the full list asks for the sample"
    assert api.delete(f"/api/v1/rooms/{'r' * 16}").status_code == 200 and broker.stats is False
