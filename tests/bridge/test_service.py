"""The bridge as a service, end to end: a real bridge process on a real unix hop socket."""

from __future__ import annotations

import sys
import threading
import time

import pytest

from core.rooms.bridge.adapters.client import Bridge, BridgeError
from core.rooms.bridge.app.session import IDLE_LINE_BYTES
from core.rooms.bridge.domain import protocol
from tests.bridge import probe

CAP = 64 * 1024
BIG = 5_000_000
#: Small valid notifications by the million take the bridge's child seconds to read and hand to the SDK.
FLOOD_CAP = protocol.MAX_BYTES
#: A call that hangs is given the longest deadline the bridge takes, so anything that waited for it is told apart from a slow machine.
CALL_DEADLINE_S = protocol.MAX_DEADLINE_S
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="a process can set a memory limit on itself on Linux only")


def test_a_room_is_opened_listed_called_and_closed_over_the_hop(bridge):
    engine, room = bridge.attach("ok")
    assert {tool["name"] for tool in room.tools} == {"echo", "big", "hang"} and len(room.pin) == 64
    assert room.instructions == probe.INSTRUCTIONS, "what the server says it is for is the open's answer, over the hop"
    answer = room.call("echo", {"text": "hi"}, deadline_s=20)
    assert answer["content"][0]["text"] == "hi" and not answer.get("isError")
    room.close()
    assert engine.closed_within(60), "closing the session left the room's stream open"


def test_a_flood_ends_that_rooms_session_and_the_answer_says_why(bridge):
    engine, room = bridge.attach("ok", max_bytes=CAP)
    with pytest.raises(BridgeError) as cut:
        room.call("big", {"n": BIG}, deadline_s=20, max_bytes=CAP)
    assert cut.value.code == "flood" and engine.sent < BIG // 4 and engine.closed_within(60)
    with pytest.raises(BridgeError) as after:
        room.call("echo", {"text": "again"}, deadline_s=5)
    assert after.value.code == "closed"


def test_a_broker_that_hangs_up_under_a_call_ends_that_rooms_session_at_once(bridge):
    """A stop during a call that hangs: the child does not wait for the call's deadline to find the connection gone."""
    engine, room = bridge.attach("ok")
    caller = threading.Thread(target=lambda: pytest.raises(BridgeError, room.call, "hang", {}, deadline_s=CALL_DEADLINE_S),
                              daemon=True)
    caller.start()
    assert engine.heard_within(b"tools/call", 60), "the call never reached the server"     # which never answers it
    room.close()
    # The relation, not a stopwatch: the stream is let go of within a tenth of the call's deadline, which a child that waited for it cannot do.
    assert engine.closed_within(CALL_DEADLINE_S / 10), "the child held the room's stream to the call's deadline"
    caller.join(60)


def test_a_call_over_its_deadline_is_answered_deadline_and_the_session_is_over(bridge):
    engine, room = bridge.attach("ok")
    began = time.monotonic()
    with pytest.raises(BridgeError) as late:
        room.call("hang", {}, deadline_s=0.5)
    assert late.value.code == "deadline" and 0.4 <= time.monotonic() - began < 8
    assert engine.closed_within(60)
    with pytest.raises(BridgeError) as after:
        room.call("echo", {"text": "again"}, deadline_s=5)
    assert after.value.code == "closed"


@pytest.mark.slow
def test_one_rooms_flood_stalls_no_other_room(bridge):
    """Room one is mid-flood, below its cap and read as fast as its child can, when room two is opened and called."""
    waiting = bridge.engine("ok")
    assert waiting.started_within(60), "the second room's server never started"
    flooded, one = bridge.attach("chatter", room="room1", max_bytes=FLOOD_CAP,
                                 engine=bridge.engine("chatter", hold_at=FLOOD_CAP * 3 // 4))
    finished = threading.Event()
    outcome: list[str] = []

    def flood() -> None:
        try:
            one.call("go", {}, deadline_s=120, max_bytes=FLOOD_CAP)
        except BridgeError as exc:
            outcome.append(exc.code)
        finished.set()

    threading.Thread(target=flood, daemon=True).start()
    deadline = time.monotonic() + 120                  # a hang guard, the flood call's own deadline: the wait is for the bytes, not the clock
    while flooded.sent < FLOOD_CAP // 2:
        assert time.monotonic() < deadline and not finished.is_set(), "room one never began to flood"
        time.sleep(0.01)

    _, two = bridge.attach("ok", room="room2", engine=waiting)
    answer = two.call("echo", {"text": "still here"}, deadline_s=60)
    assert answer["content"][0]["text"] == "still here"
    assert not finished.is_set(), "room one's flood was over before room two answered: the wall proved nothing"
    flooded.release()
    assert finished.wait(120) and outcome == ["flood"], "room one's flood was not cut at its cap"


@linux_only
def test_a_session_takes_the_largest_answer_the_cap_admits_over_and_over_and_a_byte_over_is_refused_unparsed(bridge):
    """The cap and the child's memory ceiling are chosen together."""
    _, room = bridge.attach("exact", max_bytes=protocol.MAX_BYTES)
    largest = protocol.MAX_BYTES - 1024
    for _ in range(3):
        answer = room.call("go", {"n": largest}, deadline_s=60, max_bytes=protocol.MAX_BYTES)
        assert len(answer["content"][0]["text"]) > largest // 2 - 200
    with pytest.raises(BridgeError) as over:
        room.call("go", {"n": protocol.MAX_BYTES + 1}, deadline_s=60, max_bytes=protocol.MAX_BYTES)
    assert over.value.code == "flood"


@linux_only
def test_a_line_whose_parse_will_not_fit_its_rooms_memory_ends_that_room_alone_while_another_answers(bridge):
    """Most of a megabyte of `{}` is inside the byte cap and a hundred megabytes once parsed."""
    _, bomb = bridge.attach("blowup", room="room1")
    _, other = bridge.attach("ok", room="room2")
    with pytest.raises(BridgeError) as ended:
        bomb.call("go", {"n": 900 << 10}, deadline_s=60, max_bytes=protocol.MAX_BYTES)
    # A Python allocation that fails is answered `memory`; one the SDK's Rust parser makes aborts the child, and the broker sees it close.
    assert ended.value.code in {"memory", "closed"}, ended.value
    assert other.call("echo", {"text": "still here"}, deadline_s=30)["content"][0]["text"] == "still here"     # inside its deadline
    Bridge().ping()


@linux_only
def test_a_room_flooding_lines_between_calls_costs_its_child_nothing_and_stalls_no_other(bridge):
    """The same kind of line that no one asked for, three megabytes of it: over the idle ceiling."""
    engine, one = bridge.attach("idle-big", room="room1")
    _, two = bridge.attach("ok", room="room2")
    assert 3 << 20 > IDLE_LINE_BYTES
    deadline = time.monotonic() + 60
    while engine.sent <= 3 << 20:
        assert time.monotonic() < deadline, "the server never finished saying it"
        time.sleep(0.1)
    assert two.call("echo", {"text": "still here"}, deadline_s=30)["content"][0]["text"] == "still here"
    assert one.call("go", {}, deadline_s=30)["content"][0]["text"] == "ran"


def test_a_refused_request_does_not_end_the_session(bridge):
    _, room = bridge.attach("ok")
    for bad in ({"deadline_s": protocol.MAX_DEADLINE_S + 1}, {"deadline_s": 0}, {"max_bytes": protocol.MAX_BYTES + 1}):
        with pytest.raises(BridgeError) as refused:
            room.call("echo", {"text": "x"}, **{"deadline_s": 5, **bad})
        assert refused.value.code == "bad_request", bad
    assert room.call("echo", {"text": "x"}, deadline_s=20)["content"][0]["text"] == "x"


def test_a_request_line_longer_than_the_bridge_reads_is_answered_and_ends_the_session(bridge):
    """After it the reader is not at a line, so the session cannot go on: the broker is told, and then the connection closes."""
    _, room = bridge.attach("ok")
    room._sock.sendall(b"x" * (protocol.MAX_REQUEST_BYTES + 100) + b"\n")
    assert b"bad_request" in room._reader.readline()
    assert room._reader.readline() == b""
    with pytest.raises(BridgeError) as after:
        room.call("echo", {"text": "again"}, deadline_s=5)
    assert after.value.code == "closed"


def test_a_stream_whose_server_is_already_gone_is_a_refused_open_and_the_bridge_goes_on_serving(bridge):
    import socket
    left, right = socket.socketpair()
    right.close()
    with pytest.raises(BridgeError):
        Bridge().open("room9", left.fileno(), deadline_s=5)
    left.close()
    Bridge().ping()
