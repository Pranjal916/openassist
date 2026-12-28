"""A room's session on the SDK's `ClientSession`, over the stream the bridge is handed."""

from __future__ import annotations

import threading
import time
from typing import Any

import anyio
import pytest

from core.rooms.bridge.adapters import stream
from core.rooms.bridge.app import session as session_mod
from core.rooms.bridge.app.session import IDLE_BYTES, IDLE_LINE_BYTES, Ended, RoomSession
from core.plugins.domain import toolspin
from tests.bridge import probe
from tests.bridge.conftest import Engine

CAP = 64 * 1024
BIG = 5_000_000
OPEN_S = 30


@pytest.fixture
def engines():
    made: list[Engine] = []

    def make(mode: str) -> Engine:
        made.append(Engine(mode))
        return made[-1]

    yield make
    for engine in made:
        engine.close()


def drive(engine: Engine, scenario, cap: int = 1 << 20) -> Any:
    """`scenario(session)` on a session over the engine's stream. An `Ended` is returned by `ended`, not raised: a task group
    wraps what the body of its `async with` raises."""
    async def main() -> Any:
        async with stream.open_wire(engine.there, cap) as wire, RoomSession(wire) as session:
            return await scenario(session)

    return anyio.run(main)


async def ended(call) -> Ended:
    try:
        await call
    except Ended as exc:
        return exc
    raise AssertionError("the session did not end")


def test_a_real_server_is_initialised_listed_and_called_over_the_stream(engines):
    async def scenario(session):
        opened = await session.open(deadline_s=OPEN_S, max_bytes=1 << 20)
        answer = await session.call("echo", {"text": "hi"}, deadline_s=OPEN_S, max_bytes=1 << 20)
        return opened, answer

    opened, answer = drive(engines("ok"), scenario)
    assert {tool["name"] for tool in opened.tools} == {"echo", "big", "hang"}
    assert opened.pin == toolspin.pin_of_list(opened.tools)
    assert answer["content"][0]["text"] == "hi" and not answer.get("isError")


def test_what_the_server_says_it_is_for_comes_back_with_its_tools_and_a_server_that_says_nothing_says_none(engines):
    async def scenario(session):
        return await session.open(deadline_s=OPEN_S, max_bytes=1 << 20)

    assert drive(engines("ok"), scenario).instructions == probe.INSTRUCTIONS
    assert drive(engines("idle"), scenario).instructions == ""


def test_the_instructions_are_cut_where_a_catalogue_line_can_never_need_more_than_they_say(engines, monkeypatch):
    monkeypatch.setattr(session_mod, "INSTRUCTIONS_MAX", 12)

    async def scenario(session):
        return await session.open(deadline_s=OPEN_S, max_bytes=1 << 20)

    assert drive(engines("ok"), scenario).instructions == probe.INSTRUCTIONS[:12]


def test_a_flood_is_cut_at_the_cap_and_ends_the_session(engines):
    engine = engines("ok")

    async def scenario(session):
        await session.open(deadline_s=OPEN_S, max_bytes=CAP)
        return await ended(session.call("big", {"n": BIG}, deadline_s=OPEN_S, max_bytes=CAP))

    # `flood`, not `deadline`, is what says the cap cut it rather than the clock, and how much the engine got to send is what says
    # the cut came at the cap: no wall-clock bound, which a loaded machine breaks without the bridge being any slower to cut.
    assert drive(engine, scenario).code == "flood"
    assert engine.sent < BIG // 4, "the bridge went on reading after the cap"
    assert engine.closed_within(60), "a cut session left the room's stream open"


def test_a_flood_with_no_newline_in_it_is_cut_at_the_cap_too(engines):
    """The bytes a reader keeps until a newline comes are the ones a flood is made of."""
    engine = engines("raw")

    async def scenario(session):
        await session.open(deadline_s=OPEN_S, max_bytes=CAP)
        return await ended(session.call("go", {}, deadline_s=OPEN_S, max_bytes=CAP))

    assert drive(engine, scenario).code == "flood"
    assert engine.sent < 16 * CAP and engine.closed_within(60)


def test_nothing_over_the_cap_reaches_the_parser(engines, monkeypatch):
    seen: list[int] = []
    parse = stream.parse_line
    monkeypatch.setattr(stream, "parse_line", lambda line: (seen.append(len(line)), parse(line))[1])

    async def scenario(session):
        await session.open(deadline_s=OPEN_S, max_bytes=CAP)
        return await ended(session.call("big", {"n": BIG}, deadline_s=OPEN_S, max_bytes=CAP))

    assert drive(engines("ok"), scenario, CAP).code == "flood"
    assert seen and max(seen) <= CAP, f"a line of {max(seen)} bytes was parsed"


def test_a_call_over_its_deadline_ends_the_session_and_lets_go_of_the_stream(engines):
    engine = engines("ok")

    async def scenario(session):
        await session.open(deadline_s=OPEN_S, max_bytes=1 << 20)
        began = time.monotonic()
        late = await ended(session.call("hang", {}, deadline_s=0.5, max_bytes=1 << 20))
        return late, time.monotonic() - began

    late, took = drive(engine, scenario)
    assert late.code == "deadline" and 0.4 <= took < 8
    assert engine.closed_within(60), "a call over its deadline left the room's stream open"


def test_a_server_that_goes_away_mid_call_ends_the_session_at_once(engines):
    engine = engines("ok")

    async def scenario(session):
        await session.open(deadline_s=OPEN_S, max_bytes=1 << 20)
        threading.Timer(0.5, engine.server.kill).start()
        began = time.monotonic()
        gone = await ended(session.call("hang", {}, deadline_s=60, max_bytes=1 << 20))
        return gone, time.monotonic() - began

    gone, took = drive(engine, scenario)
    assert gone.code == "closed" and took < 20


def test_a_server_that_refuses_a_call_does_not_end_the_session(engines):
    async def scenario(session):
        await session.open(deadline_s=OPEN_S, max_bytes=1 << 20)
        refused = await session.call("echo", {"wrong": 1}, deadline_s=OPEN_S, max_bytes=1 << 20)
        after = await session.call("echo", {"text": "after"}, deadline_s=OPEN_S, max_bytes=1 << 20)
        return refused, after

    refused, after = drive(engines("ok"), scenario)
    assert refused.get("isError") is True and after["content"][0]["text"] == "after"


def test_a_line_that_is_not_json_rpc_is_dropped_and_the_session_stands(engines):
    """The SDK's own stdio client drops it, and servers that print a banner on stdout depend on that."""
    async def scenario(session):
        await session.open(deadline_s=OPEN_S, max_bytes=1 << 20)
        return await session.call("go", {}, deadline_s=OPEN_S, max_bytes=1 << 20)

    assert drive(engines("banner"), scenario)["content"][0]["text"] == "ran"


def test_a_call_answered_with_a_line_that_is_not_json_rpc_ends_at_its_deadline(engines):
    async def scenario(session):
        await session.open(deadline_s=OPEN_S, max_bytes=1 << 20)
        return await ended(session.call("go", {}, deadline_s=1, max_bytes=1 << 20))

    assert drive(engines("garbage"), scenario).code == "deadline"


def test_what_a_server_says_between_calls_is_held_to_the_idle_allowance_and_not_the_last_calls(engines):
    """2 MiB of notifications nobody asked for is over a call's default allowance and under the idle one."""
    engine = engines("idle")

    async def scenario(session):
        await session.open(deadline_s=OPEN_S, max_bytes=1 << 20)
        deadline = time.monotonic() + 120
        while engine.sent <= 2 * 1024 * 1024:        # the engine has taken all of it from the server, and the bridge most
            assert time.monotonic() < deadline, "the server never finished saying it"
            await anyio.sleep(0.1)
        return await session.call("go", {}, deadline_s=OPEN_S, max_bytes=1 << 20)

    assert 2 << 20 < IDLE_BYTES
    assert drive(engine, scenario)["content"][0]["text"] == "ran"


def test_a_line_over_the_idle_ceiling_between_calls_is_dropped_unparsed(engines, monkeypatch):
    """Three megabytes of `{}` that no one asked for are hundreds once parsed. It is read, counted and dropped."""
    seen: list[int] = []
    parse = stream.parse_line
    monkeypatch.setattr(stream, "parse_line", lambda line: (seen.append(len(line)), parse(line))[1])
    engine = engines("idle-big")

    async def scenario(session):
        await session.open(deadline_s=OPEN_S, max_bytes=1 << 20)
        deadline = time.monotonic() + 60
        while engine.sent <= 3 << 20:
            assert time.monotonic() < deadline, "the server never finished saying it"
            await anyio.sleep(0.1)
        await anyio.sleep(0.5)
        return await session.call("go", {}, deadline_s=OPEN_S, max_bytes=1 << 20)

    assert 3 << 20 > IDLE_LINE_BYTES
    assert drive(engine, scenario)["content"][0]["text"] == "ran"
    assert seen and max(seen) <= IDLE_LINE_BYTES, f"a line of {max(seen)} bytes was parsed between calls"
