"""The bridge as a process: who may ask, how many rooms it runs, and what it does with a descriptor it was not meant to get."""

from __future__ import annotations

import json
import socket
import time

import pytest

from core.rooms.bridge.adapters.client import Bridge, BridgeError
from core.util import hops
from tests.bridge.conftest import ME


def _connect() -> socket.socket:
    path, _uid = hops.route("bridge")
    sock = socket.socket(socket.AF_UNIX)
    sock.settimeout(10)
    sock.connect(path)
    return sock


def _ask(sock: socket.socket, message: object, fds: tuple[int, ...] = ()) -> dict:
    socket.send_fds(sock, [json.dumps(message).encode() + b"\n"], list(fds))
    return json.loads(sock.makefile("rb").readline())


def test_the_listed_caller_is_answered(bridge):
    Bridge().ping()


def test_a_caller_the_table_does_not_list_is_refused_before_a_byte_of_it_is_read(start_bridge):
    start_bridge(rooms_uid=ME + 1)
    with pytest.raises(BridgeError):
        Bridge().ping()
    sock = _connect()
    try:
        sock.sendall(b'{"op":"ping"}\n')
        assert sock.recv(100) == b"", "a refused peer was answered"
    except ConnectionError:
        pass


def test_a_room_past_the_limit_is_told_the_bridge_is_busy_and_one_closed_makes_room(start_bridge):
    running = start_bridge(max_rooms=2)
    _, first = running.attach("ok", room="room1")
    _, second = running.attach("ok", room="room2")        # held: a room whose client is gone is closed
    with pytest.raises(BridgeError) as busy:
        running.attach("ok", room="room3")
    assert busy.value.code == "busy"
    first.close()
    deadline = time.monotonic() + 20
    while True:
        try:
            _, fourth = running.attach("ok", room="room4")
            break
        except BridgeError as exc:
            assert exc.code == "busy" and time.monotonic() < deadline, "a closed room never made room"
            time.sleep(0.2)
    assert fourth.tools and second.tools


def test_a_bridge_with_every_room_taken_still_answers_its_health_check(start_bridge):
    running = start_bridge(max_rooms=1)
    _, held = running.attach("ok", room="room1")
    with pytest.raises(BridgeError) as busy:
        running.attach("ok", room="room2")
    assert busy.value.code == "busy"
    Bridge().ping()                                   # busy is an answer: the bridge is up
    assert held.tools


def test_an_open_without_exactly_one_descriptor_is_refused_and_the_descriptors_it_came_with_are_closed(bridge):
    opening = {"op": "open", "room": "room1", "deadline_s": 5}
    assert _ask(_connect(), opening)["error"] == "bad_request"
    pairs = [socket.socketpair() for _ in range(2)]
    reply = _ask(_connect(), opening, tuple(left.fileno() for left, _ in pairs))
    assert reply["error"] == "bad_request"
    for left, right in pairs:
        left.close()
        right.settimeout(10)
        assert right.recv(1) == b"", "the bridge kept a descriptor it refused"
        right.close()


@pytest.mark.parametrize("line", [b"not json\n", b"[]\n", b'{"op":"shell"}\n', b'{"op":"open"}\n',
                                  b'{"op":"ping","extra":1}\n', b'{"op":[]}\n', b'{"op":{}}\n', b'{"op":null}\n',
                                  pytest.param(b"[" * 200_000 + b"\n", id="a nest too deep")])
def test_a_first_line_that_is_not_a_known_request_is_refused(bridge, line):
    sock = _connect()
    sock.sendall(line)
    assert json.loads(sock.makefile("rb").readline())["error"] == "bad_request"
